"""
Deterministic, reproducible relationship inference and orphan detection
across the tables of one dataset version.

This module is intentionally independent of Phase 1's detector logic — it
only READS Phase 1's already-computed per-column statistics
(datasage_profiler.models.ColumnProfile, produced by DataProfiler.profile())
and the raw DataFrames themselves. Nothing in vendor/datasage_profiler is
imported for modification; `from app import _vendor_path` plus a read-only
import of its models/config is the same pattern app/adapters/phase1_adapter.py
already uses.

No LLM is used anywhere in this module. Every number here is either read
directly from Phase 1's output or computed with plain pandas/stdlib
operations, which is what "deterministic" means in this design: the same
input tables always produce byte-identical output.

────────────────────────────────────────────────────────────────────────
ALGORITHM (deterministic relationship inference; confidence weights are
locked by the regression tests below)
────────────────────────────────────────────────────────────────────────

Stage 0 — parent candidates: a column qualifies as a PARENT (the "one"
  side of a relationship) only if it is a genuinely unique, sufficiently
  populated, low-null identifier:
      uniqueness_ratio  >= MIN_PARENT_UNIQUENESS (currently exactly 1.0)
      null_percentage   <= MAX_PARENT_NULL_PCT
      distinct_count    >= MIN_PARENT_DISTINCT_COUNT
      inferred_type     in {"integer", "string"}   (never float/date/boolean)

Stage 1 — hard gates per (parent, child) candidate pair:
      no self-relationships (parent_table != child_table)
      types must be compatible (see type_exactness)
      child.null_percentage <= MAX_CHILD_NULL_PCT
      containment (see Stage 2) >= MIN_CONTAINMENT
  There is deliberately NO child-to-parent cardinality-ratio gate: a child
  with many distinct invalid values must remain eligible for orphan
  reporting instead of being silently discarded.

Stage 2 — containment: cached hash-based membership over distinct child
  values. Each source column's frequencies are computed once per request;
  each pair then checks the child's distinct values against the parent
  key set. Distinct-value containment drives relationship evidence and
  confidence, while row-weighted orphan counts/percentages preserve the
  actual number of affected records.

Stage 3 — name similarity: normalized-token comparison, falling back to
  difflib.SequenceMatcher (Python stdlib — no new dependency) rather than
  a third-party fuzzy-matching library.

Stage 4 — confidence: a fixed weighted sum of four signals (see
  CONFIDENCE_WEIGHT_* below), banded into high/medium/low, with a floor
  below which a candidate is dropped entirely.

Stage 5 — disambiguation: if the same child column clears the bar against
  more than one parent, only the highest-confidence parent is kept (ties
  broken deterministically by parent table/column name) — the runner-up(s)
  are recorded in evidence, not silently dropped from the record entirely.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations, product
from typing import AbstractSet, Any, Optional
import logging
import re
from time import perf_counter

import numpy as np
import pandas as pd

from app import _vendor_path  # noqa: F401  (must run before importing datasage_profiler)
from datasage_profiler.config import ProfilerConfig
from datasage_profiler.models import ColumnProfile, DatasetProfile
from datasage_profiler.utils import is_null_value

# ──────────────────────────────────────────────────────────────────────
# Named thresholds — Phase 2 design constants. Deliberately NOT scattered
# as magic numbers through the code below; every gate references one of
# these. None of these are claimed to be universally "correct" — they are
# this project's documented starting point, tunable in one place if
# labelled real-world data ever shows they need adjusting.
# ──────────────────────────────────────────────────────────────────────

# Stage 0 — what makes a column a plausible parent/primary key.
MIN_PARENT_UNIQUENESS = 1.0
# _missing_percentage returns percentage points (0–100), not a 0–1 ratio.
MAX_PARENT_NULL_PCT = 10.0
MIN_PARENT_DISTINCT_COUNT = 20
MIN_SMALL_LOOKUP_DISTINCT_COUNT = 3
MIN_RELATIONSHIP_NAME_SIMILARITY = 0.30
_IDENTIFIER_SUFFIXES = ("identifier", "reference", "number", "uuid", "code", "key", "ref", "id", "no")
_NAME_SYNONYM_GROUPS = (
    frozenset({"customer", "client"}),
    frozenset({"product", "item"}),
    frozenset({"user", "member"}),
    frozenset({"order", "purchase"}),
    frozenset({"supplier", "vendor"}),
    frozenset({"employee", "staff"}),
    frozenset({"department", "dept"}),
    frozenset({"region", "territory"}),
    frozenset({"address", "location"}),
)
MIN_SMALL_LOOKUP_CHILD_ROWS = 20
MAX_SMALL_LOOKUP_CONFIDENCE = 0.64
# Date values are safe key candidates only when both sides infer as dates
# and their original normalized string representations match exactly.
PARENT_CANDIDATE_TYPES = frozenset({"integer", "string", "date"})
# High-cardinality categorical strings may be valid identifier candidates in
# key diagnostics, but relationship inference remains restricted to integer
# and string types to avoid broadening automatic joins.
PRIMARY_KEY_DIAGNOSTIC_TYPES = PARENT_CANDIDATE_TYPES | frozenset({"categorical"})

# Stage 1 — hard gates applied before any relationship can be scored.
MAX_CHILD_NULL_PCT = 60.0
MIN_CONTAINMENT = 0.50
MIN_BRIDGE_PAIR_COVERAGE = 0.90
MIN_BRIDGE_CONTAINMENT = 0.90
MIN_BRIDGE_PAIR_ROWS = 20
# Composite FK search is bounded to prevent combinatorial blow-up.
MAX_COMPOSITE_KEY_COLUMNS = 3
MAX_COMPOSITE_CHILD_OPTIONS_PER_COLUMN = 8
MAX_COMPOSITE_MAPPINGS_PER_TABLE_PAIR = 500
MIN_COMPOSITE_KEY_ROWS = 20
MIN_COMPOSITE_CONTAINMENT = 0.90


# Stage 4 — confidence weights. These four MUST sum to 1.0; see
# test_relationships_inference.py's test asserting exactly that, so a
# future edit here can't silently change the scale of the output.
CONFIDENCE_WEIGHT_CONTAINMENT = 0.55
CONFIDENCE_WEIGHT_NAME_SIMILARITY = 0.20
CONFIDENCE_WEIGHT_TYPE_EXACTNESS = 0.15
CONFIDENCE_WEIGHT_NULL_RATE = 0.10

# Confidence is dropped below this floor; bands apply only above it.
MIN_CONFIDENCE_TO_REPORT = 0.50
CONFIDENCE_BAND_HIGH_MIN = 0.85
CONFIDENCE_BAND_MEDIUM_MIN = 0.65

# Orphan examples are capped so a relationship row never carries anything
# close to the full source column — see the module docstring and
# docs/phase2.md's "what is NOT stored" section.
MAX_ORPHAN_EXAMPLES = 5

_MISSING_TOKENS = ProfilerConfig().missing_tokens
_MISSING_TOKENS_CASEFOLD = frozenset(token.strip().casefold() for token in _MISSING_TOKENS)
_LOGGER = logging.getLogger("datasage-profiler")


@dataclass(frozen=True)
class RelationshipCandidate:
    parent_table: str
    parent_column: str
    child_table: str
    child_column: str
    confidence: float
    confidence_band: str  # "high" | "medium" | "low"
    value_overlap: float  # containment ratio, 0.0-1.0
    orphan_count: int
    orphan_percentage: float
    orphan_examples: list[str]
    evidence: dict[str, Any] = field(default_factory=dict)
    # Ordered column mappings. Empty tuples mean a legacy single-column edge.
    parent_columns: tuple[str, ...] = ()
    child_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ContainmentResult:
    # Distinct-value containment is used for relationship evidence/confidence.
    # Orphan counts and rates remain row-weighted for data-quality reporting.
    containment: float
    child_checked_count: int
    matched_distinct_count: int
    orphan_distinct_count: int
    orphan_count: int
    orphan_percentage: float
    orphan_examples: list[str]


@lru_cache(maxsize=4096)
def _normalize_token(column_name: str) -> str:
    """"Customer_ID" -> "customer"; "customerId" -> "customerid" (no
    camelCase splitting attempted — kept simple and documented as such)."""
    token = re.sub(r"[^a-z0-9]+", "_", column_name.lower()).strip("_")
    stripped = re.sub(r"_?id$", "", token)
    return stripped or token  # never return an empty string


@lru_cache(maxsize=4096)
def _identifier_name_core(value: str) -> str:
    normalized = _normalize_token(value)
    for suffix in _IDENTIFIER_SUFFIXES:
        if normalized.endswith(suffix) and len(normalized) > len(suffix) + 2:
            return normalized[: -len(suffix)]
    return normalized


@lru_cache(maxsize=8192)
def name_similarity(parent_table: str, parent_column: str, child_table: str, child_column: str) -> float:
    """Return a deterministic name-semantic score without treating generic
    suffixes such as id/code/ref as meaningful overlap.
    """
    parent_norm = _normalize_token(parent_column)
    child_norm = _normalize_token(child_column)
    if parent_norm == child_norm:
        return 1.0

    parent_core = _identifier_name_core(parent_column)
    child_core = _identifier_name_core(child_column)
    if parent_core and parent_core == child_core:
        return 0.9

    parent_table_core = _identifier_name_core(parent_table.rstrip("sS"))
    if parent_table_core and (
        child_core == parent_table_core or parent_table_core in child_core
    ):
        return 0.9

    if parent_core and child_core and any(
        parent_core in group and child_core in group
        for group in _NAME_SYNONYM_GROUPS
    ):
        return 0.85

    if parent_core and child_core and len(parent_core) >= 4 and (
        parent_core in child_core or child_core in parent_core
    ):
        return 0.7

    return SequenceMatcher(None, parent_core or parent_norm, child_core or child_norm).ratio()


@lru_cache(maxsize=8192)
def name_similarity_at_least(
    parent_table: str,
    parent_column: str,
    child_table: str,
    child_column: str,
    minimum_score: float,
) -> Optional[float]:
    """Return the exact name score only when it can meet a hard threshold.

    SequenceMatcher.quick_ratio() is an upper bound on ratio(). Using it as
    an early rejection avoids the more expensive matching-block calculation
    for obviously unrelated names without changing any accepted score.
    """
    parent_norm = _normalize_token(parent_column)
    child_norm = _normalize_token(child_column)
    if parent_norm == child_norm:
        return 1.0 if 1.0 >= minimum_score else None

    parent_core = _identifier_name_core(parent_column)
    child_core = _identifier_name_core(child_column)
    if parent_core and parent_core == child_core:
        return 0.9 if 0.9 >= minimum_score else None

    parent_table_core = _identifier_name_core(parent_table.rstrip("sS"))
    if parent_table_core and (
        child_core == parent_table_core or parent_table_core in child_core
    ):
        return 0.9 if 0.9 >= minimum_score else None

    if parent_core and child_core and any(
        parent_core in group and child_core in group
        for group in _NAME_SYNONYM_GROUPS
    ):
        return 0.85 if 0.85 >= minimum_score else None

    if parent_core and child_core and len(parent_core) >= 4 and (
        parent_core in child_core or child_core in parent_core
    ):
        return 0.7 if 0.7 >= minimum_score else None

    left = parent_core or parent_norm
    right = child_core or child_norm
    matcher = SequenceMatcher(None, left, right)
    if matcher.quick_ratio() < minimum_score:
        return None
    score = matcher.ratio()
    return score if score >= minimum_score else None


def type_exactness(parent_type: str, child_type: str) -> float:
    """1.0 for an exact inferred-type match, 0.6 for the specific
    int<->string case (a digit-string child column referencing an integer
    parent key, or vice versa — common when one CSV quotes IDs and
    another doesn't), 0.0 otherwise. 0.0 is also what makes two columns
    "type incompatible" for Stage 1's hard gate (see _types_compatible)."""
    if parent_type == child_type:
        return 1.0
    if {parent_type, child_type} == {"integer", "string"}:
        return 0.6
    return 0.0


def _types_compatible(parent_type: str, child_type: str) -> bool:
    return type_exactness(parent_type, child_type) > 0.0


def _confidence_band(confidence: float) -> str:
    if confidence >= CONFIDENCE_BAND_HIGH_MIN:
        return "high"
    if confidence >= CONFIDENCE_BAND_MEDIUM_MIN:
        return "medium"
    return "low"


def _missing_percentage(profile: ColumnProfile) -> float:
    total_count = (
        profile.non_null_count
        + profile.null_count
        + profile.empty_string_count
        + profile.whitespace_only_count
    )
    if total_count == 0:
        return 100.0
    missing_count = profile.null_count + profile.empty_string_count + profile.whitespace_only_count
    return 100.0 * missing_count / total_count


def _is_parent_candidate(profile: ColumnProfile) -> bool:
    if profile.non_null_count == 0:
        return False
    if profile.inferred_type not in PARENT_CANDIDATE_TYPES:
        return False
    # Empty and whitespace-only identifiers are missing keys too, even though
    # the main profiler reports them separately from true null tokens.
    if _missing_percentage(profile) > MAX_PARENT_NULL_PCT:
        return False
    uniqueness_ratio = profile.unique_count / profile.non_null_count
    # A candidate labelled as a unique parent key must be genuinely unique;
    # any duplicate identifier disqualifies a column as a valid parent key.
    if uniqueness_ratio < MIN_PARENT_UNIQUENESS:
        return False
    if profile.unique_count < MIN_PARENT_DISTINCT_COUNT:
        return False
    return True


def _is_small_parent_candidate(profile: ColumnProfile) -> bool:
    """Admit small lookup keys only as low-confidence, manually reviewed candidates."""
    if profile.non_null_count == 0 or profile.inferred_type not in PARENT_CANDIDATE_TYPES:
        return False
    if _missing_percentage(profile) > MAX_PARENT_NULL_PCT:
        return False
    if profile.unique_count != profile.non_null_count:
        return False
    return MIN_SMALL_LOOKUP_DISTINCT_COUNT <= profile.unique_count < MIN_PARENT_DISTINCT_COUNT


def _table_name_variants(table_name: str) -> set[str]:
    """Return normalized singular/plural forms used for FK-name hints."""
    token = re.sub(r"[^a-z0-9]+", "_", table_name.lower()).strip("_")
    variants = {token}
    if token.endswith("ies") and len(token) > 3:
        variants.add(token[:-3] + "y")
    elif token.endswith("s") and len(token) > 1 and not token.endswith("ss"):
        variants.add(token[:-1])
    return variants


def _looks_like_foreign_key_column(
    table_name: str,
    column_name: str,
    all_table_names: set[str],
) -> bool:
    """Avoid promoting a unique FK column into a reversed parent key.

    For example, tickets.customer_id may be unique in a particular export,
    but its normalized name identifies customers as the referenced table.
    It must not become a competing parent for customers.customer_id or
    orders.customer_id merely because its observed values are unique.
    """
    column_token = _normalize_token(column_name)
    if not column_token:
        return False
    for other_table in all_table_names - {table_name}:
        if column_token in _table_name_variants(other_table):
            return True
    return False


def _count_non_missing_values(series: pd.Series) -> Counter[str]:
    """Count exact non-missing values with vectorized Pandas operations.

    Values remain textual and are not normalized before membership checks:
    identifiers such as "001" and "1" must remain distinct. Only missing
    tokens are stripped/case-folded for classification.
    """
    values = series.astype("string")
    normalized = values.str.strip().str.casefold()
    missing_mask = values.isna() | normalized.isin(_MISSING_TOKENS_CASEFOLD)
    counts = values.loc[~missing_mask].value_counts(dropna=False, sort=False)
    return Counter({str(value): int(count) for value, count in counts.items()})


def _normalize_identifier(value: str, method: str) -> str:
    if method == "exact_string":
        return value
    if method == "trim_whitespace":
        return value.strip()
    if method == "trim_whitespace_casefold":
        return value.strip().casefold()
    raise ValueError(f"Unsupported relationship normalization method: {method}")


def _compute_containment_cached(
    parent_values: AbstractSet[str] | Counter[str],
    child_counts: Counter[str],
    normalization_method: str = "exact_string",
    normalized_parent_values: AbstractSet[str] | Counter[str] | None = None,
) -> _ContainmentResult:
    """Compute distinct-value containment using a collision-safe normalizer.

    Runtime is proportional to the child's distinct values, not its row
    count. Orphan counts remain row-weighted and orphan examples retain the
    original, unmodified child values for investigation.
    """
    child_checked_count = sum(child_counts.values())
    if child_checked_count == 0:
        return _ContainmentResult(
            containment=0.0,
            child_checked_count=0,
            matched_distinct_count=0,
            orphan_distinct_count=0,
            orphan_count=0,
            orphan_percentage=0.0,
            orphan_examples=[],
        )

    child_distinct_count = len(child_counts)
    if normalized_parent_values is None:
        normalized_parent_values = (
            parent_values
            if normalization_method == "exact_string"
            else {_normalize_identifier(value, normalization_method) for value in parent_values}
        )
    orphan_values = [
        value for value in child_counts
        if _normalize_identifier(value, normalization_method) not in normalized_parent_values
    ]
    matched_distinct_count = child_distinct_count - len(orphan_values)
    orphan_count = sum(child_counts[value] for value in orphan_values)
    # This is deliberately a distinct-value ratio, not a row-weighted ratio.
    # Repeated references must not make a weak value-domain match look stronger.
    containment = matched_distinct_count / child_distinct_count
    orphan_percentage = round(100.0 * orphan_count / child_checked_count, 3)
    orphan_examples = sorted(orphan_values)[:MAX_ORPHAN_EXAMPLES]

    return _ContainmentResult(
        containment=round(containment, 6),
        child_checked_count=child_checked_count,
        matched_distinct_count=matched_distinct_count,
        orphan_distinct_count=len(orphan_values),
        orphan_count=orphan_count,
        orphan_percentage=orphan_percentage,
        orphan_examples=orphan_examples,
    )




def _source_column_data(
    sampled_profile: ColumnProfile,
    source_series: pd.Series,
    source_counts: Counter[str] | None = None,
) -> tuple[Counter[str], ColumnProfile, bool, bool]:
    """Build exact frequencies and null statistics in one source-column scan.

    Reusing the normalized Series and masks avoids separately materializing
    pandas string columns for relationship containment and key diagnostics.
    Type inference remains the profiler's responsibility.
    """
    row_count = len(source_series)
    source_values = source_series.astype("string")
    normalized_values = source_values.str.strip()
    folded_values = normalized_values.str.casefold()
    null_tokens = frozenset(token.casefold() for token in _MISSING_TOKENS if token != "")
    null_mask = source_values.isna() | folded_values.isin(null_tokens)
    empty_mask = source_values.eq("")
    whitespace_mask = source_values.ne("") & normalized_values.eq("")
    non_missing_mask = ~(null_mask | empty_mask | whitespace_mask)

    if source_counts is None:
        # pandas value_counts performs the grouping in native code and avoids
        # materializing a Python list of every non-missing source value.
        counts = source_values.loc[non_missing_mask].value_counts(
            dropna=False, sort=False
        )
        source_counts = Counter({
            str(value): int(count) for value, count in counts.items()
        })

    non_null_count = sum(source_counts.values())
    null_count = int(null_mask.sum())
    empty_string_count = int(empty_mask.sum())
    whitespace_only_count = int(whitespace_mask.sum())
    null_percentage = (100.0 * null_count / row_count) if row_count else 100.0
    profile = ColumnProfile(
        name=sampled_profile.name,
        inferred_type=sampled_profile.inferred_type,
        non_null_count=non_null_count,
        unique_count=len(source_counts),
        null_count=null_count,
        null_percentage=null_percentage,
        empty_string_count=empty_string_count,
        whitespace_only_count=whitespace_only_count,
    )
    has_outer_whitespace = bool((source_values.ne(normalized_values) & non_missing_mask).any())
    has_case_variation = bool((normalized_values.ne(folded_values) & non_missing_mask).any())
    return source_counts, profile, has_outer_whitespace, has_case_variation


def _source_column_profile(
    sampled_profile: ColumnProfile,
    source_series: pd.Series,
    source_counts: Counter[str],
) -> ColumnProfile:
    """Backward-compatible profile-only wrapper around the shared source scan."""
    return _source_column_data(sampled_profile, source_series, source_counts)[1]


def _compute_containment(parent_series: pd.Series, child_series: pd.Series) -> _ContainmentResult:
    """Backward-compatible Series interface used by the profiler unit tests.

    Production relationship inference uses the cached variant below so
    each column is scanned at most once per request.
    """
    parent_counts = _count_non_missing_values(parent_series)
    child_counts = _count_non_missing_values(child_series)
    return _compute_containment_cached(frozenset(parent_counts), child_counts)


def _column_profiles_by_table(table_profiles: list[DatasetProfile]) -> dict[str, dict[str, ColumnProfile]]:
    return {dp.table: {cp.name: cp for cp in dp.columns} for dp in table_profiles}


def _non_missing_mask(series: pd.Series) -> pd.Series:
    values = series.astype("string")
    normalized = values.str.strip().str.casefold()
    return values.notna() & ~normalized.isin(_MISSING_TOKENS_CASEFOLD)


def _normalize_series_values(series: pd.Series, method: str) -> pd.Series:
    values = series.astype("string")
    if method in {"trim_whitespace", "trim_whitespace_casefold"}:
        values = values.str.strip()
    if method == "trim_whitespace_casefold":
        values = values.str.casefold()
    return values


def infer_many_to_many_relationships(
    tables: dict[str, pd.DataFrame],
    relationships: list[RelationshipCandidate],
) -> list[dict[str, Any]]:
    """Identify many-to-many links through exact, sufficiently complete bridge tables.

    A many-to-many link is reported only when two independently inferred
    one-to-many edges share a bridge table, both bridge columns repeat values,
    at least 90% of bridge rows contain both keys, and every complete key pair
    is unique. This avoids inferring M:N from value similarity alone.
    """
    by_bridge: dict[str, list[RelationshipCandidate]] = {}
    for relationship in relationships:
        if relationship.evidence.get("relationship_shape") != "one_to_many":
            continue
        # Weak small-lookup suggestions require user confirmation and must
        # not be chained into a validated many-to-many bridge.
        if relationship.evidence.get("verification_level") == "weak_inferred":
            continue
        by_bridge.setdefault(relationship.child_table, []).append(relationship)

    groups: list[dict[str, Any]] = []
    for bridge_table, edges in sorted(by_bridge.items()):
        frame = tables.get(bridge_table)
        if frame is None or len(edges) < 2 or len(frame) == 0:
            continue

        bridge_column_cache: dict[tuple[str, str], tuple[list[Any], list[bool]]] = {}

        def get_bridge_column_values(
            column_name: str,
            normalization_method: str,
        ) -> tuple[list[Any], list[bool]]:
            cache_key = (column_name, normalization_method)
            cached = bridge_column_cache.get(cache_key)
            if cached is not None:
                return cached

            raw_values = frame[column_name].astype("string")
            normalized_values = raw_values
            if normalization_method in {"trim_whitespace", "trim_whitespace_casefold"}:
                normalized_values = normalized_values.str.strip()
            if normalization_method == "trim_whitespace_casefold":
                normalized_values = normalized_values.str.casefold()
            non_missing = _non_missing_mask(raw_values).to_numpy(dtype=bool).tolist()
            cached = (normalized_values.tolist(), non_missing)
            bridge_column_cache[cache_key] = cached
            return cached

        for left, right in combinations(
            sorted(edges, key=lambda edge: (edge.parent_table, edge.parent_column, edge.child_column)),
            2,
        ):
            if left.parent_table == right.parent_table:
                continue
            if left.value_overlap < MIN_BRIDGE_CONTAINMENT or right.value_overlap < MIN_BRIDGE_CONTAINMENT:
                continue
            if left.child_column == right.child_column:
                continue
            if left.child_column not in frame.columns or right.child_column not in frame.columns:
                continue

            left_values, left_present = get_bridge_column_values(
                left.child_column,
                str(left.evidence.get("normalization_method", "exact_string")),
            )
            right_values, right_present = get_bridge_column_values(
                right.child_column,
                str(right.evidence.get("normalization_method", "exact_string")),
            )

            pair_count = 0
            duplicate_pair_count = 0
            distinct_pairs: set[tuple[str, str]] = set()
            left_counts: Counter[str] = Counter()
            right_counts: Counter[str] = Counter()
            left_to_right: dict[str, set[str]] = {}
            right_to_left: dict[str, set[str]] = {}
            for left_value, right_value, left_is_present, right_is_present in zip(
                left_values, right_values, left_present, right_present
            ):
                if not left_is_present or not right_is_present:
                    continue
                left_key = str(left_value)
                right_key = str(right_value)
                pair_count += 1
                pair = (left_key, right_key)
                if pair in distinct_pairs:
                    duplicate_pair_count += 1
                else:
                    distinct_pairs.add(pair)
                left_counts[left_key] += 1
                right_counts[right_key] += 1
                left_to_right.setdefault(left_key, set()).add(right_key)
                right_to_left.setdefault(right_key, set()).add(left_key)

            pair_coverage = pair_count / len(frame)
            if pair_count < MIN_BRIDGE_PAIR_ROWS or pair_coverage < MIN_BRIDGE_PAIR_COVERAGE:
                continue
            distinct_pair_count = len(distinct_pairs)
            if duplicate_pair_count or distinct_pair_count != pair_count:
                continue
            if len(left_counts) < 2 or len(right_counts) < 2:
                continue
            # Repeated rows alone do not prove M:N. Both sides must map to
            # multiple distinct values on the opposite side; this prevents
            # a normal product -> variants 1:N link from being mislabeled.
            max_distinct_right_per_left = max(len(values) for values in left_to_right.values())
            max_distinct_left_per_right = max(len(values) for values in right_to_left.values())
            if max_distinct_right_per_left <= 1 or max_distinct_left_per_right <= 1:
                continue

            ordered_parents = sorted([
                (left.parent_table, left.parent_column, left.child_column),
                (right.parent_table, right.parent_column, right.child_column),
            ])
            group_id = bridge_table + "|" + "|".join(
                ".".join((table, column, bridge_column))
                for table, column, bridge_column in ordered_parents
            )
            group = {
                "id": group_id,
                "relationship_type": "many_to_many",
                "left_parent_table": left.parent_table,
                "left_parent_column": left.parent_column,
                "right_parent_table": right.parent_table,
                "right_parent_column": right.parent_column,
                "bridge_table": bridge_table,
                "left_bridge_column": left.child_column,
                "right_bridge_column": right.child_column,
                "left_bridge_normalization": left.evidence.get("normalization_method", "exact_string"),
                "right_bridge_normalization": right.evidence.get("normalization_method", "exact_string"),
                "bridge_row_count": int(len(frame)),
                "complete_pair_rows": pair_count,
                "distinct_pair_count": distinct_pair_count,
                "pair_uniqueness_percentage": 100.0,
                "pair_coverage_percentage": round(pair_coverage * 100.0, 3),
                "composite_key_candidate": pair_count == len(frame) and distinct_pair_count == pair_count,
                "composite_key_columns": [left.child_column, right.child_column],
                "composite_key_row_count": pair_count,
                "composite_key_distinct_pair_count": distinct_pair_count,
                "composite_key_duplicate_pair_count": pair_count - distinct_pair_count,
                "composite_key_null_pair_count": len(frame) - pair_count,
                "left_parent_value_count": int(len(left_counts)),
                "right_parent_value_count": int(len(right_counts)),
                "max_rows_per_left_parent": int(max(left_counts.values())),
                "max_rows_per_right_parent": int(max(right_counts.values())),
                "max_distinct_right_per_left": int(max_distinct_right_per_left),
                "max_distinct_left_per_right": int(max_distinct_left_per_right),
                "evidence_semantics": (
                    "Derived from two independently inferred one-to-many edges, "
                    "complete bridge keys, repeated references on both sides, "
                    "and unique composite bridge pairs."
                ),
            }
            left.evidence.setdefault("many_to_many_groups", []).append(group)
            right.evidence.setdefault("many_to_many_groups", []).append(group)
            groups.append(group)

    return sorted(groups, key=lambda group: group["id"])


def analyze_primary_key_candidates(
    tables: dict[str, pd.DataFrame],
    table_profiles: list[DatasetProfile],
    profile_mode: str = "full",
) -> list[dict[str, Any]]:
    """Return exact full-source key diagnostics for every table column.

    A strict primary-key candidate must be supported by the profiler's
    identifier types, have at least MIN_PARENT_DISTINCT_COUNT distinct
    non-missing values, be unique and contain no null/empty/whitespace values.
    A unique key with up to the relationship engine's 10% missing threshold is
    reported separately as a reference-key candidate, never as a primary key.
    """
    profiles_by_table = _column_profiles_by_table(table_profiles)
    candidates: list[dict[str, Any]] = []

    for table_name, frame in tables.items():
        table_profiles_for_columns = profiles_by_table.get(table_name, {})
        row_count = len(frame)
        for column_name in frame.columns:
            sampled_profile = table_profiles_for_columns.get(column_name)
            if sampled_profile is None:
                continue
            value_counts, source_profile, _, _ = _source_column_data(
                sampled_profile, frame[column_name]
            )
            duplicate_key_values = sum(1 for count in value_counts.values() if count > 1)
            duplicate_rows = sum(max(0, count - 1) for count in value_counts.values())
            missing_count = (
                source_profile.null_count
                + source_profile.empty_string_count
                + source_profile.whitespace_only_count
            )
            missing_percentage = _missing_percentage(source_profile)
            non_missing_count = source_profile.non_null_count
            uniqueness_ratio = (
                source_profile.unique_count / non_missing_count
                if non_missing_count else 0.0
            )
            supported_type = source_profile.inferred_type in PRIMARY_KEY_DIAGNOSTIC_TYPES
            enough_distinct_values = source_profile.unique_count >= MIN_PARENT_DISTINCT_COUNT
            is_unique = non_missing_count > 0 and source_profile.unique_count == non_missing_count
            no_missing_values = missing_count == 0
            eligible_reference_key = (
                supported_type
                and enough_distinct_values
                and is_unique
                and missing_percentage <= MAX_PARENT_NULL_PCT
            )
            eligible_small_lookup_key = (
                supported_type
                and MIN_SMALL_LOOKUP_DISTINCT_COUNT <= source_profile.unique_count < MIN_PARENT_DISTINCT_COUNT
                and is_unique
                and missing_percentage <= MAX_PARENT_NULL_PCT
            )
            is_primary_key_candidate = eligible_reference_key and no_missing_values

            rejection_reasons: list[str] = []
            if not supported_type:
                rejection_reasons.append("unsupported_identifier_data_type")
            if non_missing_count == 0:
                rejection_reasons.append("no_non_missing_values")
            if not enough_distinct_values and not eligible_small_lookup_key:
                rejection_reasons.append("fewer_than_minimum_20_distinct_values")
            if duplicate_key_values:
                rejection_reasons.append("duplicate_non_null_key_values")
            if missing_percentage > MAX_PARENT_NULL_PCT:
                rejection_reasons.append("missing_key_rate_exceeds_10_percent")
            elif missing_count and eligible_reference_key:
                rejection_reasons.append("nullable_unique_reference_key_not_a_strict_primary_key")

            evidence_sufficiency = min(
                1.0, source_profile.unique_count / MIN_PARENT_DISTINCT_COUNT
            )
            type_score = 1.0 if supported_type else 0.0
            confidence = round(
                0.50 * uniqueness_ratio
                + 0.25 * max(0.0, 1.0 - missing_percentage / 100.0)
                + 0.15 * type_score
                + 0.10 * evidence_sufficiency,
                6,
            )
            review_notes = (
                ["small_lookup_requires_exact_high_confidence_child_match"]
                if eligible_small_lookup_key else []
            )
            if eligible_small_lookup_key and missing_count:
                review_notes.append("nullable_lookup_key_is_not_a_strict_primary_key")
            status = (
                "primary_key_candidate" if is_primary_key_candidate
                else "reference_key_candidate" if eligible_reference_key
                else "small_lookup_key_candidate" if eligible_small_lookup_key
                else "insufficient_evidence" if not enough_distinct_values or non_missing_count == 0
                else "rejected"
            )
            candidates.append({
                "table_name": table_name,
                "column_name": str(column_name),
                "candidate_status": status,
                "is_primary_key_candidate": is_primary_key_candidate,
                "is_reference_key_candidate": eligible_reference_key,
                "is_small_lookup_candidate": eligible_small_lookup_key,
                "review_notes": review_notes,
                "confidence": confidence,
                "confidence_semantics": "heuristic_score_not_probability",
                "inferred_type": source_profile.inferred_type,
                "row_count": row_count,
                "non_missing_count": non_missing_count,
                "distinct_count": source_profile.unique_count,
                "uniqueness_ratio": round(uniqueness_ratio, 6),
                "null_count": source_profile.null_count,
                "empty_string_count": source_profile.empty_string_count,
                "whitespace_only_count": source_profile.whitespace_only_count,
                "missing_count": missing_count,
                "missing_percentage": round(missing_percentage, 6),
                "duplicate_key_values_count": duplicate_key_values,
                "duplicate_rows_count": duplicate_rows,
                "rejection_reasons": rejection_reasons,
                "statistics_source": "full_source",
                "type_inference_source": "sampled_profile" if profile_mode == "fast" else "full_source",
                "profile_mode": profile_mode,
            })

    return sorted(
        candidates,
        key=lambda item: (
            item["candidate_status"] not in {"primary_key_candidate", "reference_key_candidate"},
            -item["confidence"],
            item["table_name"],
            item["column_name"],
        ),
    )



def _infer_composite_relationships(
    tables: dict[str, pd.DataFrame],
    profiles_by_table: dict[str, dict[str, ColumnProfile]],
) -> list[RelationshipCandidate]:
    """Infer bounded, ordered composite foreign-key mappings.

    Parent tuples must be complete and unique across the full source table.
    Child tuples with any missing component are excluded from containment and
    reported separately; they are never silently treated as matching tuples.
    Matching is exact after string representation (preserving leading zeros).

    Candidate columns are normalized once and cached as NumPy arrays. Tuple
    construction and complete-row selection then avoid repeated Pandas
    DataFrame/Series allocation inside the bounded mapping search.
    """
    candidates_by_child_mapping: dict[
        tuple[str, tuple[str, ...]], dict[tuple[str, tuple[str, ...]], RelationshipCandidate]
    ] = {}

    # Lazy caching avoids copying unrelated columns in very wide tables.
    column_data_cache: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}

    def source_column_data(
        table_name: str, column_name: str
    ) -> tuple[np.ndarray, np.ndarray]:
        key = (table_name, column_name)
        cached = column_data_cache.get(key)
        if cached is None:
            series = tables[table_name][column_name].astype("string")
            normalized = series.str.strip().str.casefold()
            missing = series.notna() & ~normalized.isin(_MISSING_TOKENS_CASEFOLD)
            cached = (
                series.to_numpy(dtype=object, na_value=None),
                missing.to_numpy(dtype=bool),
            )
            column_data_cache[key] = cached
        return cached

    # Parent tuple sets are independent of the child table and can be reused.
    parent_tuple_cache: dict[
        tuple[str, tuple[str, ...]], tuple[int, frozenset[tuple[str, ...]]] | None
    ] = {}

    for parent_table in sorted(profiles_by_table):
        parent_frame = tables.get(parent_table)
        if parent_frame is None or len(parent_frame) < MIN_COMPOSITE_KEY_ROWS:
            continue
        parent_profiles = profiles_by_table[parent_table]
        parent_columns: list[str] = []
        parent_data_by_column: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        parent_value_sets: dict[str, set[str]] = {}
        for column_name in parent_frame.columns:
            profile = parent_profiles.get(column_name)
            if profile is None or profile.inferred_type not in PRIMARY_KEY_DIAGNOSTIC_TYPES:
                continue
            values, mask = source_column_data(parent_table, column_name)
            parent_data_by_column[column_name] = (values, mask)
            non_missing_values = values[mask]
            if len(non_missing_values) < MIN_COMPOSITE_KEY_ROWS:
                continue
            non_missing_value_set = set(non_missing_values.tolist())
            # Components that are already complete single-column keys do not
            # need a composite alternative.
            if len(non_missing_value_set) == len(parent_frame):
                continue
            parent_value_sets[column_name] = non_missing_value_set
            parent_columns.append(column_name)

        if len(parent_columns) < 2:
            continue

        for child_table in sorted(profiles_by_table):
            if child_table == parent_table:
                continue
            child_frame = tables.get(child_table)
            if child_frame is None or len(child_frame) < MIN_COMPOSITE_KEY_ROWS:
                continue
            child_profiles = profiles_by_table[child_table]

            options_by_parent_column: dict[str, list[tuple[str, float, float, np.ndarray, np.ndarray]]] = {}
            child_value_sets: dict[str, set[str]] = {}
            for parent_column in parent_columns:
                parent_type = parent_profiles[parent_column].inferred_type
                options: list[tuple[str, float, float, np.ndarray, np.ndarray]] = []
                for child_column, child_profile in sorted(child_profiles.items()):
                    if child_column not in child_frame.columns:
                        continue
                    if not _types_compatible(parent_type, child_profile.inferred_type):
                        continue
                    name_score = name_similarity_at_least(
                        parent_table, parent_column, child_table, child_column,
                        MIN_RELATIONSHIP_NAME_SIMILARITY,
                    )
                    if name_score is None:
                        continue
                    # Keep the normalized source arrays with the option so
                    # the inner mapping loop avoids repeated cache lookups.
                    child_values, child_mask = source_column_data(child_table, child_column)
                    if child_column not in child_value_sets:
                        child_value_sets[child_column] = set(child_values[child_mask].tolist())
                    # A composite tuple can only match when every mapped component
                    # shares at least one non-missing value. This exact zero-overlap
                    # prefilter is safe; it does not impose a lossy per-column ratio.
                    if parent_value_sets[parent_column].isdisjoint(child_value_sets[child_column]):
                        continue
                    options.append((
                        child_column,
                        name_score,
                        type_exactness(parent_type, child_profile.inferred_type),
                        child_values,
                        child_mask,
                    ))
                options.sort(key=lambda item: (-item[1], -item[2], item[0]))
                if options:
                    options_by_parent_column[parent_column] = options[
                        :MAX_COMPOSITE_CHILD_OPTIONS_PER_COLUMN
                    ]

            eligible_parent_columns = [
                column for column in parent_columns if column in options_by_parent_column
            ]
            if len(eligible_parent_columns) < 2:
                continue

            mappings_checked = 0
            stop_search = False
            for key_size in range(2, min(MAX_COMPOSITE_KEY_COLUMNS, len(eligible_parent_columns)) + 1):
                for parent_key_columns in combinations(eligible_parent_columns, key_size):
                    parent_cache_key = (parent_table, tuple(parent_key_columns))
                    if parent_cache_key not in parent_tuple_cache:
                        parent_components = [
                            parent_data_by_column[column]
                            for column in parent_key_columns
                        ]
                        # Every parent component must be complete on every row.
                        if not all(mask.all() for _, mask in parent_components):
                            parent_tuple_cache[parent_cache_key] = None
                        else:
                            parent_tuples = zip(*(values for values, _ in parent_components))
                            parent_tuple_set = frozenset(parent_tuples)
                            if len(parent_tuple_set) != len(parent_frame):
                                parent_tuple_cache[parent_cache_key] = None
                            else:
                                parent_tuple_cache[parent_cache_key] = (
                                    len(parent_frame), parent_tuple_set
                                )
                    parent_tuple_data = parent_tuple_cache[parent_cache_key]
                    if parent_tuple_data is None:
                        continue
                    parent_tuple_count, parent_tuple_set = parent_tuple_data

                    option_lists = [options_by_parent_column[column] for column in parent_key_columns]
                    for mapping in product(*option_lists):
                        if len({item[0] for item in mapping}) != key_size:
                            continue
                        if mappings_checked >= MAX_COMPOSITE_MAPPINGS_PER_TABLE_PAIR:
                            stop_search = True
                            break
                        mappings_checked += 1

                        child_key_columns = tuple(item[0] for item in mapping)
                        child_components = [
                            (item[3], item[4]) for item in mapping
                        ]
                        child_complete_mask = np.logical_and.reduce(
                            [mask for _, mask in child_components]
                        )
                        complete_indices = np.flatnonzero(child_complete_mask)
                        complete_child_count = int(complete_indices.size)
                        if complete_child_count < MIN_COMPOSITE_KEY_ROWS:
                            continue

                        child_tuples = list(zip(*(
                            values[complete_indices] for values, _ in child_components
                        )))
                        child_tuple_set = set(child_tuples)
                        if not child_tuple_set:
                            continue
                        matched_distinct = child_tuple_set & parent_tuple_set
                        containment = len(matched_distinct) / len(child_tuple_set)
                        if containment < MIN_COMPOSITE_CONTAINMENT:
                            continue

                        orphan_tuples = sorted({
                            value for value in child_tuple_set if value not in parent_tuple_set
                        })
                        orphan_rows = sum(
                            1 for value in child_tuples if value not in parent_tuple_set
                        )
                        orphan_examples = [
                            " | ".join(value) for value in orphan_tuples[:MAX_ORPHAN_EXAMPLES]
                        ]
                        partial_null_rows = len(child_frame) - complete_child_count
                        name_score = sum(item[1] for item in mapping) / key_size
                        type_score = sum(item[2] for item in mapping) / key_size
                        completeness_score = complete_child_count / len(child_frame)
                        confidence = round(
                            CONFIDENCE_WEIGHT_CONTAINMENT * containment
                            + CONFIDENCE_WEIGHT_NAME_SIMILARITY * name_score
                            + CONFIDENCE_WEIGHT_TYPE_EXACTNESS * type_score
                            + CONFIDENCE_WEIGHT_NULL_RATE * completeness_score,
                            6,
                        )
                        if confidence < MIN_CONFIDENCE_TO_REPORT:
                            continue

                        orphan_percentage = round(
                            100.0 * orphan_rows / complete_child_count, 3
                        )
                        evidence = {
                            "relationship_type": "composite_foreign_key",
                            "relationship_shape": "composite_foreign_key",
                            "verification_level": "strong_inferred" if confidence >= CONFIDENCE_BAND_HIGH_MIN else "moderate_inferred",
                            "confidence_semantics": "heuristic_score_not_probability",
                            "parent_columns": list(parent_key_columns),
                            "child_columns": list(child_key_columns),
                            "key_column_count": key_size,
                            "parent_tuple_count": parent_tuple_count,
                            "parent_distinct_tuple_count": len(parent_tuple_set),
                            "parent_tuple_is_unique": True,
                            "parent_partial_null_rows": 0,
                            "child_row_count": len(child_frame),
                            "child_complete_tuple_rows": complete_child_count,
                            "child_partial_null_tuple_rows": partial_null_rows,
                            "child_distinct_tuple_count": len(child_tuple_set),
                            "matched_distinct_child_tuples": len(matched_distinct),
                            "unmatched_distinct_child_tuples": len(child_tuple_set) - len(matched_distinct),
                            "unmatched_child_rows": orphan_rows,
                            "orphan_count": orphan_rows,
                            "orphan_percentage": orphan_percentage,
                            "tuple_containment": round(containment, 6),
                            "name_similarity": round(name_score, 6),
                            "type_exactness": round(type_score, 6),
                            "child_tuple_completeness": round(completeness_score, 6),
                            "search_limit_per_table_pair": MAX_COMPOSITE_MAPPINGS_PER_TABLE_PAIR,
                            "search_mappings_evaluated": mappings_checked,
                            "matching_semantics": "exact_string_tuple; leading zeros preserved",
                            "uncertainty_reasons": (
                                ["some_child_rows_have_missing_composite_key_components"]
                                if partial_null_rows else []
                            ),
                        }
                        candidate = RelationshipCandidate(
                            parent_table=parent_table,
                            parent_column=parent_key_columns[0],
                            child_table=child_table,
                            child_column=child_key_columns[0],
                            confidence=confidence,
                            confidence_band=_confidence_band(confidence),
                            value_overlap=round(containment, 6),
                            orphan_count=orphan_rows,
                            orphan_percentage=orphan_percentage,
                            orphan_examples=orphan_examples,
                            evidence=evidence,
                            parent_columns=tuple(parent_key_columns),
                            child_columns=tuple(child_key_columns),
                        )
                        child_mapping_key = (child_table, tuple(child_key_columns))
                        parent_mapping_key = (parent_table, tuple(parent_key_columns))
                        candidates = candidates_by_child_mapping.setdefault(
                            child_mapping_key, {}
                        )
                        existing = candidates.get(parent_mapping_key)
                        if existing is None or candidate.confidence > existing.confidence:
                            candidates[parent_mapping_key] = candidate
                    if stop_search:
                        break
                if stop_search:
                    break

    results: list[RelationshipCandidate] = []
    for child_mapping_key in sorted(candidates_by_child_mapping):
        candidates = list(candidates_by_child_mapping[child_mapping_key].values())
        candidates.sort(key=lambda candidate: (
            -candidate.confidence,
            candidate.parent_table,
            candidate.parent_columns,
        ))
        ambiguous = len(candidates) > 1
        competing_parents = [
            {
                "parent_table": candidate.parent_table,
                "parent_column": candidate.parent_columns[0],
                "parent_columns": list(candidate.parent_columns),
                "confidence": candidate.confidence,
            }
            for candidate in candidates
        ]
        for candidate in candidates:
            candidate.evidence["ambiguous_parent_mapping"] = ambiguous
            candidate.evidence["competing_parent_mappings"] = (
                competing_parents if ambiguous else []
            )
            candidate.evidence["other_candidate_parents"] = [
                parent for parent in competing_parents
                if (
                    parent["parent_table"] != candidate.parent_table
                    or tuple(parent["parent_columns"]) != candidate.parent_columns
                )
            ]
            if ambiguous:
                candidate.evidence["verification_level"] = "ambiguous_inferred"
                reasons = list(candidate.evidence.get("uncertainty_reasons", []))
                reasons.append("multiple_parent_composite_mappings_match_same_child_columns")
                candidate.evidence["uncertainty_reasons"] = reasons
            results.append(candidate)

    # If both directions independently satisfy the same composite-key
    # checks, the data alone cannot establish parent/child direction. Keep
    # both candidates visible but mark them ambiguous for human review.
    by_mapping = {
        (
            candidate.parent_table,
            candidate.parent_columns,
            candidate.child_table,
            candidate.child_columns,
        ): candidate
        for candidate in results
    }
    reciprocal_reason = "reciprocal_composite_relationship_candidates"
    for candidate in results:
        reverse_key = (
            candidate.child_table,
            candidate.child_columns,
            candidate.parent_table,
            candidate.parent_columns,
        )
        if reverse_key not in by_mapping:
            continue
        candidate.evidence["reciprocal_candidate"] = True
        candidate.evidence["verification_level"] = "ambiguous_inferred"
        reasons = list(candidate.evidence.get("uncertainty_reasons", []))
        if reciprocal_reason not in reasons:
            reasons.append(reciprocal_reason)
        candidate.evidence["uncertainty_reasons"] = reasons

    return sorted(
        results,
        key=lambda candidate: (
            candidate.child_table,
            candidate.child_columns,
            candidate.parent_table,
            candidate.parent_columns,
        ),
    )


def infer_relationships(
    tables: dict[str, "pd.DataFrame"],
    table_profiles: list[DatasetProfile],
) -> list[RelationshipCandidate]:
    """
    The single public entry point. Takes the same `tables` mapping already
    loaded for Phase 1 profiling plus Phase 1's own already-computed
    per-column profiles (no re-scanning of data Phase 1 already
    characterized), and returns one RelationshipCandidate per accepted
    (parent, child) pair — at most one parent per distinct child column,
    per Stage 5's disambiguation policy.

    Isolates unexpected errors at the parent-candidate and candidate-pair
    boundaries. A malformed column/pair is logged with its table/column
    context and skipped so it cannot take down the full inference pass;
    aggregate skip counters are included in the completion log.
    """
    inference_started = perf_counter()
    profiles_by_table = _column_profiles_by_table(table_profiles)
    _LOGGER.info(
        "relationship inference started tables=%d columns=%d",
        len(profiles_by_table),
        sum(len(columns) for columns in profiles_by_table.values()),
    )

    # Cache full-source value frequencies once. In fast profiling mode the
    # supplied ColumnProfile objects describe a sample, while relationship
    # containment is intentionally evaluated against complete CSV columns.
    # Parent-key eligibility must use that same complete source or a rare
    # duplicate/null can be missed by the sample and create a false parent.
    source_data_cache: dict[tuple[str, str], tuple[Counter[str], ColumnProfile, bool, bool]] = {}

    def source_data_for(
        table_name: str,
        column_name: str,
    ) -> tuple[Counter[str], ColumnProfile, bool, bool]:
        key = (table_name, column_name)
        if key not in source_data_cache:
            source_data_cache[key] = _source_column_data(
                profiles_by_table[table_name][column_name],
                tables[table_name][column_name],
            )
        return source_data_cache[key]

    def counts_for(table_name: str, column_name: str) -> Counter[str]:
        return source_data_for(table_name, column_name)[0]

    def source_profile_for(table_name: str, column_name: str) -> ColumnProfile:
        return source_data_for(table_name, column_name)[1]

    def normalization_flags_for(table_name: str, column_name: str) -> tuple[bool, bool]:
        source_data = source_data_for(table_name, column_name)
        return source_data[2], source_data[3]

    normalized_parent_cache: dict[tuple[str, str, str], AbstractSet[str]] = {}
    normalized_child_cache: dict[tuple[str, str, str], tuple[int, int]] = {}

    parent_candidates: list[tuple[str, str, ColumnProfile]] = []
    parent_candidate_errors = 0
    candidate_pair_errors = 0
    all_table_names = set(profiles_by_table)
    potential_children_by_parent: dict[
        tuple[str, str], list[tuple[str, str, ColumnProfile, float]]
    ] = {}
    for table_name, columns in profiles_by_table.items():
        for column_name, sampled_profile in columns.items():
            try:
                # Avoid full-source scans for unsupported types, columns
                # already proven non-unique by the sample, and FK-shaped
                # columns that are unlikely to be parent keys.
                if sampled_profile.inferred_type not in PARENT_CANDIDATE_TYPES:
                    continue
                if (
                    sampled_profile.non_null_count > 0
                    and sampled_profile.unique_count < sampled_profile.non_null_count
                ):
                    continue
                if _looks_like_foreign_key_column(
                    table_name, column_name, all_table_names
                ):
                    continue

                potential_children: list[tuple[str, str, ColumnProfile, float]] = []
                for child_table, child_columns in profiles_by_table.items():
                    if child_table == table_name:
                        continue
                    for child_column, child_profile in child_columns.items():
                        if not _types_compatible(
                            sampled_profile.inferred_type, child_profile.inferred_type
                        ):
                            continue
                        name_score = name_similarity(
                            table_name, column_name, child_table, child_column
                        )
                        if name_score >= MIN_RELATIONSHIP_NAME_SIMILARITY:
                            potential_children.append(
                                (child_table, child_column, child_profile, name_score)
                            )
                if not potential_children:
                    continue

                source_profile = source_profile_for(table_name, column_name)
                if (
                    _is_parent_candidate(source_profile)
                    or _is_small_parent_candidate(source_profile)
                ):
                    parent_candidates.append((table_name, column_name, source_profile))
                    potential_children_by_parent[(table_name, column_name)] = potential_children
            except Exception:
                parent_candidate_errors += 1
                # Keep one malformed column from aborting the full request,
                # but never suppress the diagnostic evidence for the skip.
                _LOGGER.exception(
                    "relationship parent candidate skipped table=%s column=%s",
                    table_name,
                    column_name,
                )
                continue

    # Counter membership is O(1), so reuse it directly as the parent-value
    # set instead of allocating a second frozenset containing the same keys.
    cache_started = perf_counter()
    parent_value_counts: dict[tuple[str, str], Counter[str]] = {}
    for parent_table, parent_column, _ in parent_candidates:
        key = (parent_table, parent_column)
        parent_value_counts[key] = counts_for(parent_table, parent_column)
    _LOGGER.info(
        "relationship parent cache ready parents=%d cached_columns=%d elapsed_ms=%.1f",
        len(parent_candidates),
        len(source_data_cache),
        (perf_counter() - cache_started) * 1000,
    )

    # Best candidate seen so far per (child_table, child_column), so Stage 5's
    # disambiguation can run in a single pass without a second full loop.
    best_by_child: dict[tuple[str, str], RelationshipCandidate] = {}
    runners_up: dict[tuple[str, str], list[dict[str, Any]]] = {}
    evaluated_pairs = 0
    disjoint_value_pairs = 0
    for parent_table, parent_column, parent_profile in parent_candidates:
        parent_pair_started = perf_counter()
        pairs_before = evaluated_pairs
        parent_trim_whitespace, parent_case_variation = normalization_flags_for(
            parent_table, parent_column
        )
        for child_table, child_column, child_profile, name_score in potential_children_by_parent[
            (parent_table, parent_column)
        ]:
                try:
                    child_counts = counts_for(child_table, child_column)
                    source_child_profile = source_profile_for(child_table, child_column)
                    # Do not reject a candidate merely because orphan values
                    # increase child cardinality beyond the parent domain.
                    # That would hide precisely the referential-integrity defect
                    # this engine is intended to measure.
                    if _missing_percentage(source_child_profile) > MAX_CHILD_NULL_PCT:
                        continue
                    child_trim_whitespace, child_case_variation = normalization_flags_for(
                        child_table, child_column
                    )
                    if not (
                        parent_trim_whitespace
                        or child_trim_whitespace
                        or parent_case_variation
                        or child_case_variation
                    ) and parent_value_counts[(parent_table, parent_column)].keys().isdisjoint(child_counts.keys()):
                        # Exact zero overlap cannot yield a relationship when no
                        # normalization is permitted. Skip expensive scoring safely.
                        disjoint_value_pairs += 1
                        continue

                    evaluated_pairs += 1
                    candidate = _evaluate_pair(
                        parent_table, parent_column, parent_profile,
                        child_table, child_column, source_child_profile,
                        parent_value_counts[(parent_table, parent_column)],
                        child_counts,
                        normalized_parent_cache,
                        normalized_child_cache,
                        allow_trim_normalization=(
                            parent_trim_whitespace or child_trim_whitespace
                        ),
                        allow_casefold_normalization=(
                            parent_case_variation or child_case_variation
                        ),
                        name_similarity_score=name_score,
                    )
                except Exception:
                    candidate_pair_errors += 1
                    # Candidate isolation is intentional; the exception is
                    # logged with its table/column context for diagnosis.
                    _LOGGER.exception(
                        "relationship candidate pair skipped parent=%s.%s child=%s.%s",
                        parent_table,
                        parent_column,
                        child_table,
                        child_column,
                    )
                    continue

                if candidate is None:
                    continue

                key = (child_table, child_column)
                existing = best_by_child.get(key)
                if existing is None or _is_better_candidate(candidate, existing):
                    if existing is not None:
                        runners_up.setdefault(key, []).append(_runner_up_summary(existing))
                    best_by_child[key] = candidate
                else:
                    runners_up.setdefault(key, []).append(_runner_up_summary(candidate))
        _LOGGER.info(
            "relationship parent evaluated table=%s column=%s pairs=%d elapsed_ms=%.1f",
            parent_table,
            parent_column,
            evaluated_pairs - pairs_before,
            (perf_counter() - parent_pair_started) * 1000,
        )

    results: list[RelationshipCandidate] = []
    for key, candidate in best_by_child.items():
        extra_parents = runners_up.get(key, [])
        if extra_parents:
            ordered_alternatives = sorted(
                extra_parents, key=lambda p: (-p["confidence"], p["parent_table"], p["parent_column"])
            )
            candidate.evidence["other_candidate_parents"] = ordered_alternatives
            confidence_margin = round(
                candidate.confidence - ordered_alternatives[0]["confidence"], 6
            )
            candidate.evidence["confidence_margin_to_next_candidate"] = confidence_margin
            candidate.evidence["ambiguous_parent_candidates"] = confidence_margin < 0.05
            if confidence_margin < 0.05:
                candidate.evidence["verification_level"] = "ambiguous_inferred"
                candidate.evidence.setdefault("uncertainty_reasons", []).append(
                    "multiple_parent_candidates_have_similar_confidence"
                )
        else:
            candidate.evidence["confidence_margin_to_next_candidate"] = None
            candidate.evidence["ambiguous_parent_candidates"] = False
        results.append(candidate)

    # Composite relationships are separate structured mappings. They reuse
    # this relationship subsystem and are bounded by named search limits.
    composite_relationships = _infer_composite_relationships(tables, profiles_by_table)
    results.extend(composite_relationships)

    # Deterministic output order, independent of dict iteration order.
    results.sort(key=lambda r: (
        r.child_table,
        r.child_columns or (r.child_column,),
        r.parent_table,
        r.parent_columns or (r.parent_column,),
    ))
    _LOGGER.info(
        "relationship inference complete parents=%d candidate_pairs=%d disjoint_value_pairs=%d cached_columns=%d relationships=%d parent_candidate_errors=%d candidate_pair_errors=%d elapsed_ms=%.1f",
        len(parent_candidates),
        evaluated_pairs,
        disjoint_value_pairs,
        len(source_data_cache),
        len(results),
        parent_candidate_errors,
        candidate_pair_errors,
        (perf_counter() - inference_started) * 1000,
    )
    return results


def _is_better_candidate(a: RelationshipCandidate, b: RelationshipCandidate) -> bool:
    """Deterministic tie-break: higher confidence wins; exact ties broken
    by parent table/column name so the result never depends on dict/loop
    iteration order."""
    if a.confidence != b.confidence:
        return a.confidence > b.confidence
    return (a.parent_table, a.parent_column) < (b.parent_table, b.parent_column)


def _runner_up_summary(candidate: RelationshipCandidate) -> dict[str, Any]:
    return {
        "parent_table": candidate.parent_table,
        "parent_column": candidate.parent_column,
        "confidence": candidate.confidence,
    }


def _evaluate_pair(
    parent_table: str,
    parent_column: str,
    parent_profile: ColumnProfile,
    child_table: str,
    child_column: str,
    child_profile: ColumnProfile,
    parent_values: AbstractSet[str] | Counter[str],
    child_counts: Counter[str],
    normalized_parent_cache: dict[tuple[str, str, str], AbstractSet[str]] | None = None,
    normalized_child_cache: dict[tuple[str, str, str], tuple[int, int]] | None = None,
    allow_trim_normalization: bool = True,
    allow_casefold_normalization: bool = True,
    name_similarity_score: float | None = None,
) -> Optional[RelationshipCandidate]:
    name_sim = (
        name_similarity_score
        if name_similarity_score is not None
        else name_similarity(parent_table, parent_column, child_table, child_column)
    )
    type_score = type_exactness(parent_profile.inferred_type, child_profile.inferred_type)
    child_missing_percentage = _missing_percentage(child_profile)
    null_rate_score = 1.0 - (child_missing_percentage / 100.0)
    # Exact matching reuses the Counter's O(1) key membership instead of
    # allocating a new set for every parent/child pair.
    raw_containment = _compute_containment_cached(
        parent_values, child_counts, "exact_string", parent_values
    )
    is_small_lookup_candidate = parent_profile.unique_count < MIN_PARENT_DISTINCT_COUNT
    if is_small_lookup_candidate and (
        child_profile.non_null_count < MIN_SMALL_LOOKUP_CHILD_ROWS
        or type_score < 1.0
        or name_sim < 0.9
        or raw_containment.containment < 1.0
    ):
        return None

    # Formatting normalization is deliberately conservative. Parent keys
    # must remain unique after the selected transformation; otherwise values
    # such as "A" and " a " would collapse and create a false key. Cache each
    # normalized parent column across its child candidates.
    normalization_penalties = {
        "exact_string": 0.0,
        "trim_whitespace": 0.03,
        "trim_whitespace_casefold": 0.08,
    }
    best: tuple[float, float, str, _ContainmentResult] | None = None
    normalization_methods = ["exact_string"]
    if raw_containment.containment < 1.0 and not is_small_lookup_candidate:
        if allow_trim_normalization:
            normalization_methods.append("trim_whitespace")
        if (
            allow_casefold_normalization
            and parent_profile.inferred_type == "string"
            and child_profile.inferred_type == "string"
        ):
            normalization_methods.append("trim_whitespace_casefold")

    for method in normalization_methods:
        penalty = normalization_penalties[method]
        if method == "exact_string":
            normalized_parent = parent_values
        else:
            parent_cache_key = (parent_table, parent_column, method)
            if normalized_parent_cache is not None and parent_cache_key in normalized_parent_cache:
                normalized_parent = normalized_parent_cache[parent_cache_key]
            else:
                normalized_parent = frozenset(
                    _normalize_identifier(value, method) for value in parent_values
                )
                if normalized_parent_cache is not None:
                    normalized_parent_cache[parent_cache_key] = normalized_parent
        if len(normalized_parent) != len(parent_values):
            continue

        containment_result = (
            raw_containment if method == "exact_string"
            else _compute_containment_cached(
                parent_values, child_counts, method, normalized_parent
            )
        )
        if containment_result.containment < MIN_CONTAINMENT:
            continue

        confidence = round(
            CONFIDENCE_WEIGHT_CONTAINMENT * containment_result.containment
            + CONFIDENCE_WEIGHT_NAME_SIMILARITY * name_sim
            + CONFIDENCE_WEIGHT_TYPE_EXACTNESS * type_score
            + CONFIDENCE_WEIGHT_NULL_RATE * null_rate_score
            - penalty,
            6,
        )
        if is_small_lookup_candidate:
            confidence = min(confidence, MAX_SMALL_LOOKUP_CONFIDENCE)
        if confidence < MIN_CONFIDENCE_TO_REPORT:
            continue
        if (
            best is None
            or containment_result.containment > best[0]
            or (
                containment_result.containment == best[0]
                and confidence > best[1]
            )
        ):
            best = (
                containment_result.containment,
                confidence,
                method,
                containment_result,
            )

    if best is None:
        return None

    _, confidence, normalization_method, containment_result = best
    normalization_penalty = normalization_penalties[normalization_method]
    child_cache_key = (child_table, child_column, normalization_method)
    if normalized_child_cache is not None and child_cache_key in normalized_child_cache:
        normalized_child_distinct_count, child_normalization_collisions = normalized_child_cache[child_cache_key]
    else:
        normalized_child_distinct_count = len({
            _normalize_identifier(value, normalization_method) for value in child_counts
        })
        child_normalization_collisions = len(child_counts) - normalized_child_distinct_count
        if normalized_child_cache is not None:
            normalized_child_cache[child_cache_key] = (
                normalized_child_distinct_count, child_normalization_collisions
            )
    child_uniqueness = (
        normalized_child_distinct_count / child_profile.non_null_count
        if child_profile.non_null_count else 0.0
    )
    relationship_shape = (
        "one_to_one"
        if child_profile.non_null_count > 0
        and normalized_child_distinct_count == child_profile.non_null_count
        else "one_to_many"
    )

    matched_row_count = max(0, containment_result.child_checked_count - containment_result.orphan_count)
    uncertainty_reasons: list[str] = []
    if is_small_lookup_candidate:
        uncertainty_reasons.append("small_lookup_key_requires_manual_confirmation")
    if containment_result.orphan_count:
        uncertainty_reasons.append("some_non_null_child_rows_do_not_match_the_parent_key")
    if type_score < 1.0:
        uncertainty_reasons.append("parent_and_child_data_types_are_compatible_but_not_identical")
    if name_sim < 0.5:
        uncertainty_reasons.append("column_names_provide_weak_semantic_support")
    if _missing_percentage(parent_profile) > 0:
        uncertainty_reasons.append("parent_key_contains_missing_values")
    if child_missing_percentage > 0:
        uncertainty_reasons.append("child_column_contains_missing_values")
    if normalization_method != "exact_string":
        uncertainty_reasons.append("non_exact_value_normalization_was_required")
    if normalization_method == "trim_whitespace_casefold":
        uncertainty_reasons.append("case_insensitive_matching_was_used")
    if child_normalization_collisions:
        uncertainty_reasons.append("multiple_child_value_formats_map_to_the_same_normalized_key")

    parent_duplicate_values = sum(1 for count in parent_values.values() if count > 1)
    parent_duplicate_rows = sum(max(0, count - 1) for count in parent_values.values())
    evidence = {
        "parent_uniqueness": round(parent_profile.unique_count / parent_profile.non_null_count, 6),
        "parent_distinct_count": parent_profile.unique_count,
        "parent_non_null_count": parent_profile.non_null_count,
        "parent_unique_count": parent_profile.unique_count,
        "parent_duplicate_key_values_count": parent_duplicate_values,
        "parent_duplicate_rows_count": parent_duplicate_rows,
        "parent_key_is_unique": parent_profile.unique_count == parent_profile.non_null_count,
        "parent_key_is_unique_after_normalization": True,
        "parent_null_percentage": parent_profile.null_percentage,
        "parent_missing_percentage": _missing_percentage(parent_profile),
        "parent_null_count": parent_profile.null_count,
        "parent_empty_string_count": parent_profile.empty_string_count,
        "parent_whitespace_only_count": parent_profile.whitespace_only_count,
        "child_distinct_count": child_profile.unique_count,
        "child_normalized_distinct_count": normalized_child_distinct_count,
        "child_normalization_collision_count": child_normalization_collisions,
        "child_uniqueness": round(child_uniqueness, 6),
        "child_null_percentage": child_profile.null_percentage,
        "child_missing_percentage": child_missing_percentage,
        "child_null_count": child_profile.null_count,
        "child_empty_string_count": child_profile.empty_string_count,
        "child_whitespace_only_count": child_profile.whitespace_only_count,
        "child_missing_count": child_profile.null_count + child_profile.empty_string_count + child_profile.whitespace_only_count,
        "child_row_count": (
            child_profile.non_null_count + child_profile.null_count
            + child_profile.empty_string_count + child_profile.whitespace_only_count
        ),
        "child_checked_count": containment_result.child_checked_count,
        "matched_child_values": containment_result.matched_distinct_count,
        "matched_distinct_count": containment_result.matched_distinct_count,
        "unmatched_distinct_child_values": containment_result.orphan_distinct_count,
        "unmatched_distinct_count": containment_result.orphan_distinct_count,
        "matched_row_count": matched_row_count,
        "unmatched_child_rows": containment_result.orphan_count,
        "unmatched_row_count": containment_result.orphan_count,
        "referential_integrity_ratio": (
            round(matched_row_count / containment_result.child_checked_count, 6)
            if containment_result.child_checked_count else None
        ),
        "child_non_null_count": containment_result.child_checked_count,
        "parent_row_count": (
            parent_profile.non_null_count + parent_profile.null_count
            + parent_profile.empty_string_count + parent_profile.whitespace_only_count
        ),
        "parent_duplicate_key_count": parent_duplicate_values,
        "relationship_shape": relationship_shape,
        "cardinality_evidence": {
            "parent_distinct_count": parent_profile.unique_count,
            "child_distinct_count": child_profile.unique_count,
            "child_normalized_distinct_count": normalized_child_distinct_count,
            "child_duplicate_rows": max(0, containment_result.child_checked_count - normalized_child_distinct_count),
            "shape": relationship_shape,
        },
        "normalization_method": normalization_method,
        "normalization_collision_count": child_normalization_collisions,
        "parent_normalization_collision_count": 0,
        "normalization_penalty": normalization_penalty,
        "raw_value_overlap": raw_containment.containment,
        "normalized_value_overlap": containment_result.containment,
        "verification_level": (
            "weak_inferred" if is_small_lookup_candidate
            else "strong_inferred" if confidence >= 0.85
            else "moderate_inferred" if confidence >= 0.65
            else "weak_inferred"
        ),
        "small_lookup_candidate": is_small_lookup_candidate,
        "uncertainty_reasons": uncertainty_reasons,
        "statistics_source": "full_source",
        "confidence_semantics": "heuristic_score_not_probability",
        "parent_type": parent_profile.inferred_type,
        "child_type": child_profile.inferred_type,
        "score_terms": {
            "containment": containment_result.containment,
            "containment_weighted": round(CONFIDENCE_WEIGHT_CONTAINMENT * containment_result.containment, 6),
            "name_similarity": round(name_sim, 6),
            "name_similarity_weighted": round(CONFIDENCE_WEIGHT_NAME_SIMILARITY * name_sim, 6),
            "type_exactness": type_score,
            "type_exactness_weighted": round(CONFIDENCE_WEIGHT_TYPE_EXACTNESS * type_score, 6),
            "null_rate_score": round(null_rate_score, 6),
            "null_rate_weighted": round(CONFIDENCE_WEIGHT_NULL_RATE * null_rate_score, 6),
            "normalization_penalty": normalization_penalty,
        },
        "weights_used": {
            "containment": CONFIDENCE_WEIGHT_CONTAINMENT,
            "name_similarity": CONFIDENCE_WEIGHT_NAME_SIMILARITY,
            "type_exactness": CONFIDENCE_WEIGHT_TYPE_EXACTNESS,
            "null_rate": CONFIDENCE_WEIGHT_NULL_RATE,
            "normalization_penalty": normalization_penalty,
        },
    }

    return RelationshipCandidate(
        parent_table=parent_table,
        parent_column=parent_column,
        child_table=child_table,
        child_column=child_column,
        confidence=confidence,
        confidence_band=_confidence_band(confidence),
        value_overlap=containment_result.containment,
        orphan_count=containment_result.orphan_count,
        orphan_percentage=containment_result.orphan_percentage,
        orphan_examples=containment_result.orphan_examples,
        evidence=evidence,
    )
