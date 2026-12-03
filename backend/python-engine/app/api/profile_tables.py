"""
The real profiling endpoint, built on the vendored Phase 1 profiler, the
Phase 0 adapter, and (as of Phase 2 Slice B) relationship inference.

Deliberately a NEW route (/internal/profile/tables), not a replacement of
the existing /internal/profile stub in profile_stub.py. That stub's exact
request/response shape is what backend-node's profilerClient.ts and its
passing test suite currently depend on; changing it in place would be a
Node-facing change smuggled into a step that is explicitly Python-only.

This endpoint remains fully stateless: it has no database connection and
makes no PostgreSQL writes. It loads the CSV content it's given exactly
once, runs Phase 1 profiling and Phase 2 relationship inference against
that single in-memory load, and returns structured JSON — persistence is
entirely Node's responsibility (Phase 2 Slice C).
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from time import perf_counter
from typing import Literal, Optional

import pandas as pd
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import _vendor_path  # noqa: F401  (must run before importing datasage_profiler)
from datasage_profiler.engine import DataProfiler

from app.adapters.phase1_adapter import aggregate_profile_result
from app.relationships.inference import analyze_primary_key_candidates, infer_many_to_many_relationships, infer_relationships
from app.logging_config import logger

router = APIRouter()


class TablePayload(BaseModel):
    tableName: str
    csvContent: str


class ProfileTablesRequest(BaseModel):
    tables: list[TablePayload]
    profileMode: Literal["fast", "full"] = "full"
    sampleSizePerTable: int = Field(default=5_000, ge=1_000, le=50_000)


class FindingPayload(BaseModel):
    issue_type: str
    dimension: str
    table: str
    row_uid: str
    column: Optional[str]
    severity: str
    evidence: dict


class AggregatedIssuePayload(BaseModel):
    tableName: str
    columnName: Optional[str]
    issueType: str
    dimension: str
    severity: str
    title: str
    description: str
    affectedRows: int
    totalRows: int
    affectedPercentage: float
    examples: list[str]
    evidence: dict
    fingerprint: str
    estimated: bool = False


class ColumnProfileSummary(BaseModel):
    """Mirrors Phase 1's ColumnProfile fields exactly (datasage_profiler.models)
    — this is Phase 1's own already-computed output, not new derivation,
    other than uniquenessRatio which is a simple ratio of two of its fields."""

    columnName: str
    inferredType: str
    nullCount: int
    nullPercentage: float
    distinctCount: int
    uniquenessRatio: Optional[float]  # None when non_null_count is 0 — avoids a divide-by-zero
    nonNullCount: int
    emptyStringCount: int = 0
    whitespaceOnlyCount: int = 0


class TableProfileSummary(BaseModel):
    tableName: str
    rowCount: int
    profiledRowCount: int
    columnCount: int
    columns: list[ColumnProfileSummary]


class PrimaryKeyCandidatePayload(BaseModel):
    table_name: str
    column_name: str
    candidate_status: str
    is_primary_key_candidate: bool
    is_reference_key_candidate: bool
    is_small_lookup_candidate: bool
    review_notes: list[str]
    confidence: float
    confidence_semantics: str
    inferred_type: str
    row_count: int
    non_missing_count: int
    distinct_count: int
    uniqueness_ratio: float
    null_count: int
    empty_string_count: int
    whitespace_only_count: int
    missing_count: int
    missing_percentage: float
    duplicate_key_values_count: int
    duplicate_rows_count: int
    rejection_reasons: list[str]
    statistics_source: str
    type_inference_source: str
    profile_mode: Literal["fast", "full"]


class RelationshipPayload(BaseModel):
    """Field names and semantics match Prisma's InferredRelationship model
    (backend-node/prisma/schema.prisma) directly, so Node's eventual
    persistence step (Slice C) is a straight field-for-field mapping, not
    a translation. `status` is always "inferred" here — Python only ever
    proposes a relationship; a human or a later Node-side action is what
    would ever move it to "confirmed"/"rejected", never this endpoint."""

    parent_table: str
    parent_column: str
    child_table: str
    child_column: str
    parent_columns: list[str] = Field(default_factory=list)
    child_columns: list[str] = Field(default_factory=list)
    confidence: float
    confidence_band: str
    status: str
    value_overlap: float
    orphan_count: int
    orphan_percentage: float
    orphan_examples: list[str]
    evidence: dict


class ProfileTablesResponse(BaseModel):
    status: str
    profileMode: Literal["fast", "full"]
    sampleSizePerTable: Optional[int]
    tableCount: int
    findingCount: int
    tables: list[TableProfileSummary]
    findings: list[FindingPayload]
    aggregatedIssues: list[AggregatedIssuePayload]
    relationships: list[RelationshipPayload]
    manyToManyRelationships: list[dict] = Field(default_factory=list)
    primaryKeyCandidates: list[PrimaryKeyCandidatePayload] = Field(default_factory=list)


class ProfileRelationshipsRequest(BaseModel):
    """Rebuild relationship candidates from saved CSVs without rerunning issue detectors."""
    tables: list[TablePayload]
    sampleSizePerTable: int = Field(default=5_000, ge=1_000, le=50_000)


class ProfileRelationshipsResponse(BaseModel):
    status: Literal["relationships_inferred"]
    tableCount: int
    relationships: list[RelationshipPayload]
    manyToManyRelationships: list[dict] = Field(default_factory=list)
    primaryKeyCandidates: list[PrimaryKeyCandidatePayload] = Field(default_factory=list)


def _remove_truly_empty_csv_records(csv_content: str) -> str:
    """Remove only physically empty records, matching Node's skip_empty_lines.

    A lightweight quote-aware line scan preserves whitespace-only records and
    blank lines inside quoted multiline fields. Pandas then performs the actual
    CSV parsing with its fast C engine.
    """
    source = io.StringIO(csv_content, newline="")
    filtered = io.StringIO()
    in_quotes = False
    field_start = True

    for line in source:
        if not in_quotes and line.rstrip(chr(13) + chr(10)) == "":
            continue
        filtered.write(line)

        index = 1 if line.startswith(chr(0xFEFF)) else 0
        while index < len(line):
            char = line[index]
            if in_quotes:
                if char == '"':
                    if index + 1 < len(line) and line[index + 1] == '"':
                        index += 2
                        continue
                    in_quotes = False
            elif char == ",":
                field_start = True
            elif char == '"' and field_start:
                in_quotes = True
                field_start = False
            elif char in (chr(13), chr(10)):
                field_start = True
            else:
                field_start = False
            index += 1

    return filtered.getvalue()


def _load_csv_string(csv_content: str) -> pd.DataFrame:
    """Read every CSV value as text while preserving blank-value categories.

    Node's csv-parse skips only truly empty records. Pandas' default blank-line
    skipping also drops whitespace-only records, so remove only true empty
    records with a quote-aware scan and delegate the heavy parse to Pandas'
    C engine. Quoted empty fields and whitespace-only values remain distinct.
    """
    normalized_csv = _remove_truly_empty_csv_records(csv_content)
    header = next(csv.reader(io.StringIO(normalized_csv, newline="")), [])
    if header:
        header[0] = header[0].lstrip("\ufeff")
    header_positions: dict[str, list[int]] = defaultdict(list)
    for position, name in enumerate(header):
        header_positions[name].append(position)

    frame = pd.read_csv(
        io.StringIO(normalized_csv),
        dtype=str,
        keep_default_na=False,
        na_filter=False,
        skip_blank_lines=False,
        engine="c",
    )
    # Pandas safely mangles duplicate headers (for example, id -> id.1).
    # Retain the original header positions as metadata so the profiler can
    # report the source defect without creating duplicate DataFrame labels.
    frame.attrs["original_headers"] = header
    frame.attrs["duplicate_headers"] = [
        {"name": name, "positions": positions}
        for name, positions in header_positions.items()
        if name and len(positions) > 1
    ]
    frame.attrs["empty_header_positions"] = [
        position for position, name in enumerate(header) if not name.strip()
    ]
    return frame


@router.post("/internal/profile/tables", response_model=ProfileTablesResponse)
def post_profile_tables(payload: ProfileTablesRequest) -> ProfileTablesResponse:
    # A synchronous FastAPI handler is dispatched to its worker threadpool,
    # keeping CPU-heavy pandas/profiling work off the ASGI event loop.
    started = perf_counter()
    input_chars = sum(len(t.csvContent) for t in payload.tables)
    loaded_tables: dict[str, pd.DataFrame] = {
        t.tableName: _load_csv_string(t.csvContent) for t in payload.tables
    }
    source_row_counts = {name: len(frame) for name, frame in loaded_tables.items()}
    loaded_at = perf_counter()
    logger.info(
        "profile input loaded tables=%d rows=%d chars=%d mode=%s elapsed_ms=%.1f",
        len(loaded_tables),
        sum(source_row_counts.values()),
        input_chars,
        payload.profileMode,
        (loaded_at - started) * 1000,
    )

    if payload.profileMode == "fast":
        # Deterministic sampling retains original DataFrame index labels.
        # The detectors use those labels as source CSV row positions, so do
        # not reset_index() after sampling.
        tables: dict[str, pd.DataFrame] = {
            name: (
                frame.sample(n=payload.sampleSizePerTable, random_state=42).sort_index()
                if len(frame) > payload.sampleSizePerTable
                else frame
            )
            for name, frame in loaded_tables.items()
        }
        # Keep loaded_tables alive for relationship inference. Sampling
        # parent and child tables independently can hide valid foreign keys;
        # containment is checked against complete source columns while the
        # Phase 1 quality detectors remain sampled.
        estimated = True
    else:
        tables = loaded_tables
        estimated = False

    profiled_row_counts = {name: len(frame) for name, frame in tables.items()}
    sampled_at = perf_counter()
    logger.info(
        "profile analysis rows=%d/%d sample_limit=%s elapsed_ms=%.1f",
        sum(profiled_row_counts.values()),
        sum(source_row_counts.values()),
        payload.sampleSizePerTable if estimated else "full",
        (sampled_at - loaded_at) * 1000,
    )

    result = DataProfiler().profile(tables)
    profiled_at = perf_counter()
    aggregated_issues, finding_count = aggregate_profile_result(
        result,
        tables,
        source_row_counts=source_row_counts,
        estimated=estimated,
    )
    adapted_at = perf_counter()
    # Use sampled candidate statistics, but validate key containment against
    # every source row so independent samples cannot create false negatives.
    relationships = infer_relationships(loaded_tables, result.tables)
    many_to_many_relationships = infer_many_to_many_relationships(loaded_tables, relationships)
    primary_key_candidates = analyze_primary_key_candidates(loaded_tables, result.tables, payload.profileMode)
    related_at = perf_counter()
    logger.info(
        "profile computation complete mode=%s tables=%d findings=%d relationships=%d many_to_many=%d primary_key_candidates=%d load_ms=%.1f profile_ms=%.1f adapter_ms=%.1f relationships_ms=%.1f total_ms=%.1f",
        payload.profileMode,
        len(tables),
        finding_count,
        len(relationships),
        len(many_to_many_relationships),
        len(primary_key_candidates),
        (loaded_at - started) * 1000,
        (profiled_at - loaded_at) * 1000,
        (adapted_at - profiled_at) * 1000,
        (related_at - adapted_at) * 1000,
        (related_at - started) * 1000,
    )

    table_summaries = [
        TableProfileSummary(
            tableName=dp.table,
            rowCount=source_row_counts[dp.table],
            profiledRowCount=dp.row_count,
            columnCount=dp.column_count,
            columns=[
                ColumnProfileSummary(
                    columnName=cp.name,
                    inferredType=cp.inferred_type,
                    nullCount=cp.null_count,
                    nullPercentage=cp.null_percentage,
                    nonNullCount=cp.non_null_count,
                    distinctCount=cp.unique_count,
                    uniquenessRatio=(
                        cp.unique_count / cp.non_null_count if cp.non_null_count > 0 else None
                    ),
                    emptyStringCount=cp.empty_string_count,
                    whitespaceOnlyCount=cp.whitespace_only_count,
                )
                for cp in dp.columns
            ],
        )
        for dp in result.tables
    ]

    return ProfileTablesResponse(
        status="profiled",
        profileMode=payload.profileMode,
        sampleSizePerTable=payload.sampleSizePerTable if estimated else None,
        tableCount=len(tables),
        findingCount=finding_count,
        tables=table_summaries,
        # Keep the legacy field as an empty array for backward-compatible
        # response shape; compact issue summaries carry the exact counts.
        findings=[],
        aggregatedIssues=[
            AggregatedIssuePayload(**issue) for issue in aggregated_issues
        ],
        relationships=[
            RelationshipPayload(
                parent_table=r.parent_table,
                parent_column=r.parent_column,
                child_table=r.child_table,
                child_column=r.child_column,
                parent_columns=list(r.parent_columns or (r.parent_column,)),
                child_columns=list(r.child_columns or (r.child_column,)),
                confidence=r.confidence,
                confidence_band=r.confidence_band,
                status="inferred",
                value_overlap=r.value_overlap,
                orphan_count=r.orphan_count,
                orphan_percentage=r.orphan_percentage,
                orphan_examples=r.orphan_examples,
                evidence={
                    **r.evidence,
                    "analysisMode": payload.profileMode,
                    "candidateStatsSampled": (
                        estimated
                        and profiled_row_counts[r.child_table] < source_row_counts[r.child_table]
                    ),
                    "orphanMetricsExact": True,
                    "profiledChildRows": profiled_row_counts[r.child_table],
                    "sourceChildRows": source_row_counts[r.child_table],
                },
            )
            for r in relationships
        ],
        manyToManyRelationships=many_to_many_relationships,
        primaryKeyCandidates=[
            PrimaryKeyCandidatePayload(**candidate)
            for candidate in primary_key_candidates
        ],
    )



@router.post("/internal/profile/relationships", response_model=ProfileRelationshipsResponse)
def post_profile_relationships(payload: ProfileRelationshipsRequest) -> ProfileRelationshipsResponse:
    """Rebuild links from saved CSVs without rerunning row-level issue detectors."""
    started = perf_counter()
    source_tables: dict[str, pd.DataFrame] = {
        table.tableName: _load_csv_string(table.csvContent) for table in payload.tables
    }
    profiled_tables: dict[str, pd.DataFrame] = {
        name: (
            frame.sample(n=payload.sampleSizePerTable, random_state=42).sort_index()
            if len(frame) > payload.sampleSizePerTable
            else frame
        )
        for name, frame in source_tables.items()
    }
    result = DataProfiler().profile(profiled_tables)
    relationships = infer_relationships(source_tables, result.tables)
    many_to_many_relationships = infer_many_to_many_relationships(source_tables, relationships)
    primary_key_candidates = analyze_primary_key_candidates(source_tables, result.tables)
    elapsed_ms = (perf_counter() - started) * 1000
    logger.info(
        "relationship rebuild complete tables=%d source_rows=%d profiled_rows=%d relationships=%d elapsed_ms=%.1f",
        len(source_tables),
        sum(len(frame) for frame in source_tables.values()),
        sum(len(frame) for frame in profiled_tables.values()),
        len(relationships),
        elapsed_ms,
    )
    return ProfileRelationshipsResponse(
        status="relationships_inferred",
        tableCount=len(source_tables),
        relationships=[
            RelationshipPayload(
                parent_table=r.parent_table,
                parent_column=r.parent_column,
                child_table=r.child_table,
                child_column=r.child_column,
                parent_columns=list(r.parent_columns or (r.parent_column,)),
                child_columns=list(r.child_columns or (r.child_column,)),
                confidence=r.confidence,
                confidence_band=r.confidence_band,
                status="inferred",
                value_overlap=r.value_overlap,
                orphan_count=r.orphan_count,
                orphan_percentage=r.orphan_percentage,
                orphan_examples=r.orphan_examples,
                evidence={
                    **r.evidence,
                    "analysisMode": "relationship_rebuild",
                    "candidateStatsSampled": any(
                        len(profiled_tables[name]) < len(source_tables[name])
                        for name in source_tables
                    ),
                    "orphanMetricsExact": True,
                    "profiledChildRows": len(profiled_tables[r.child_table]),
                    "sourceChildRows": len(source_tables[r.child_table]),
                },
            )
            for r in relationships
        ],
        manyToManyRelationships=many_to_many_relationships,
        primaryKeyCandidates=[
            PrimaryKeyCandidatePayload(**candidate)
            for candidate in primary_key_candidates
        ],
    )
