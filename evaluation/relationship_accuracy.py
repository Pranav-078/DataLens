#!/usr/bin/env python3
"""Evaluate relationship inference against a labelled CSV dataset.

Example:
    python evaluation/relationship_accuracy.py
    python evaluation/relationship_accuracy.py --dataset-dir fixtures/data/v2_dirty
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "python-engine"))

from app.relationships.inference import infer_many_to_many_relationships, infer_relationships  # noqa: E402
from app.relationships.metrics import evaluate_relationship_sets  # noqa: E402
from datasage_profiler.engine import DataProfiler  # noqa: E402


def load_tables(directory: Path) -> dict[str, pd.DataFrame]:
    if not directory.is_dir():
        raise NotADirectoryError(f"Dataset directory does not exist: {directory}")
    tables = {
        path.stem: pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
        for path in sorted(directory.glob("*.csv"))
    }
    if not tables:
        raise ValueError(f"No CSV files found in {directory}")
    return tables


def _is_valid_parent_key(series: pd.Series) -> bool:
    values = series.astype("string")
    normalized = values.str.strip().str.casefold()
    missing_tokens = {"", "null", "na", "n/a", "nan", "none"}
    non_missing = values.loc[~(values.isna() | normalized.isin(missing_tokens))]
    return (
        len(non_missing) >= 20
        and len(non_missing) == len(values)
        and non_missing.nunique(dropna=False) == len(non_missing)
    )


def expected_relationships(
    manifest: dict[str, Any], tables: dict[str, pd.DataFrame]
) -> set[tuple[str, str, str, str]]:
    expected = set()
    for item in manifest["foreign_keys"]:
        parent_table = item["to_table"]
        parent_column = item["to_column"]
        child_table = item["from_table"]
        child_column = item["from_column"]
        if parent_table not in tables or child_table not in tables:
            continue
        if parent_column not in tables[parent_table] or child_column not in tables[child_table]:
            continue
        # Only count a labelled FK as expected when its parent key remains
        # valid in this fixture version. A duplicate or missing parent key is
        # a real defect, not a valid unique parent candidate.
        if _is_valid_parent_key(tables[parent_table][parent_column]):
            expected.add((parent_table, parent_column, child_table, child_column))
    return expected


def _is_valid_composite_parent_key(
    frame: pd.DataFrame, columns: list[str]
) -> bool:
    if len(columns) not in (2, 3) or len(set(columns)) != len(columns):
        return False
    if len(frame) < 20 or any(column not in frame.columns for column in columns):
        return False
    values = frame[columns].astype("string")
    normalized = values.apply(lambda series: series.str.strip().str.casefold())
    missing_tokens = {"", "null", "na", "n/a", "nan", "none"}
    valid = values.notna() & ~normalized.isin(missing_tokens)
    if not bool(valid.all().all()):
        return False
    tuples = zip(*(values[column].tolist() for column in columns))
    return len(set(tuples)) == len(frame)


def expected_composite_relationships(
    manifest: dict[str, Any], tables: dict[str, pd.DataFrame]
) -> set[tuple[str, ...]]:
    expected: set[tuple[str, ...]] = set()
    for item in manifest.get("composite_foreign_keys", []):
        parent_table = item["to_table"]
        child_table = item["from_table"]
        parent_columns = item["to_columns"]
        child_columns = item["from_columns"]
        if parent_table not in tables or child_table not in tables:
            continue
        if len(parent_columns) != len(child_columns):
            continue
        if any(column not in tables[child_table].columns for column in child_columns):
            continue
        if not _is_valid_composite_parent_key(tables[parent_table], parent_columns):
            continue
        expected.add((
            parent_table,
            json.dumps(parent_columns, separators=(",", ":")),
            child_table,
            json.dumps(child_columns, separators=(",", ":")),
        ))
    return expected


def _composite_relationship_key(item: Any) -> tuple[str, ...]:
    return (
        item.parent_table,
        json.dumps(list(item.parent_columns), separators=(",", ":")),
        item.child_table,
        json.dumps(list(item.child_columns), separators=(",", ":")),
    )


def _many_to_many_key(item: dict[str, Any]) -> tuple[str, ...]:
    endpoints = sorted([
        (item["left_parent_table"], item["left_parent_column"], item["left_bridge_column"]),
        (item["right_parent_table"], item["right_parent_column"], item["right_bridge_column"]),
    ])
    return (
        endpoints[0][0], endpoints[0][1],
        endpoints[1][0], endpoints[1][1],
        item["bridge_table"], endpoints[0][2], endpoints[1][2],
    )


def expected_many_to_many_relationships(
    manifest: dict[str, Any],
    tables: dict[str, pd.DataFrame],
    expected_edges: set[tuple[str, str, str, str]],
) -> set[tuple[str, ...]]:
    expected = set()
    for item in manifest.get("many_to_many_bridges", []):
        left_edge = (
            item["left_parent_table"], item["left_parent_column"],
            item["bridge_table"], item["left_bridge_column"],
        )
        right_edge = (
            item["right_parent_table"], item["right_parent_column"],
            item["bridge_table"], item["right_bridge_column"],
        )
        if left_edge not in expected_edges or right_edge not in expected_edges:
            continue
        if item["bridge_table"] not in tables:
            continue
        bridge = tables[item["bridge_table"]]
        if item["left_bridge_column"] not in bridge or item["right_bridge_column"] not in bridge:
            continue
        expected.add(_many_to_many_key(item))
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=ROOT / "fixtures" / "data" / "v1_clean",
        help="Directory containing one CSV per table (default: labelled clean fixture)",
    )
    parser.add_argument(
        "--ground-truth",
        type=Path,
        default=ROOT / "fixtures" / "ground_truth" / "ground_truth.json",
        help="Ground-truth JSON manifest",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the complete JSON metrics report",
    )
    args = parser.parse_args()

    tables = load_tables(args.dataset_dir)
    manifest = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    expected = expected_relationships(manifest, tables)
    profiles = DataProfiler().profile(tables)
    inferred = infer_relationships(tables, profiles.tables)
    actual = {
        (item.parent_table, item.parent_column, item.child_table, item.child_column)
        for item in inferred
        if item.evidence.get("relationship_type") != "composite_foreign_key"
    }
    expected_composite = expected_composite_relationships(manifest, tables)
    actual_composite = {
        _composite_relationship_key(item)
        for item in inferred
        if item.evidence.get("relationship_type") == "composite_foreign_key"
    }
    composite_relationships = [
        {
            "parent_table": item.parent_table,
            "parent_columns": list(item.parent_columns),
            "child_table": item.child_table,
            "child_columns": list(item.child_columns),
            "confidence": item.confidence,
            "verification_level": item.evidence.get("verification_level"),
            "orphan_count": item.orphan_count,
            "orphan_percentage": item.orphan_percentage,
            "evidence": item.evidence,
        }
        for item in inferred
        if item.evidence.get("relationship_type") == "composite_foreign_key"
    ]
    many_to_many = infer_many_to_many_relationships(tables, inferred)
    expected_many_to_many = expected_many_to_many_relationships(manifest, tables, expected)
    actual_many_to_many = {_many_to_many_key(item) for item in many_to_many}
    # The negative-class denominator is explicit: every directed pair of
    # columns across two different tables is one candidate in this fixture.
    # This is a structural evaluation universe, not every semantically
    # plausible relationship in an arbitrary real dataset.
    candidate_universe = {
        (parent_table, parent_column, child_table, child_column)
        for parent_table, parent_frame in tables.items()
        for child_table, child_frame in tables.items()
        if parent_table != child_table
        for parent_column in parent_frame.columns
        for child_column in child_frame.columns
    }
    report = evaluate_relationship_sets(expected, actual, candidate_universe)
    report["foreign_key_negative_class_denominator"] = (
        "all directed cross-table column pairs in the supplied dataset"
    )
    report["composite_foreign_key_metrics"] = evaluate_relationship_sets(
        expected_composite, actual_composite
    )
    report["composite_foreign_key_negative_class_denominator"] = (
        "not calculated: the ordered 2-3 column mapping universe is combinatorial "
        "and no exhaustive negative-class universe is currently declared"
    )
    report["composite_foreign_key_relationships"] = composite_relationships
    report["composite_foreign_key_count"] = len(composite_relationships)
    report["many_to_many_metrics"] = evaluate_relationship_sets(
        expected_many_to_many, actual_many_to_many
    )
    report["many_to_many_relationships"] = many_to_many
    report["many_to_many_count"] = len(many_to_many)
    report.update({
        "dataset_directory": str(args.dataset_dir.resolve()),
        "ground_truth_manifest": str(args.ground_truth.resolve()),
        "dataset_is_synthetic_fixture": str(args.dataset_dir.resolve()).startswith(
            str((ROOT / "fixtures").resolve())
        ),
        "note": (
            "Metrics are exact set comparisons against the supplied labels. "
            "Checked-in fixtures are synthetic and do not establish production accuracy."
        ),
    })
    rendered_report = json.dumps(report, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered_report + "\n", encoding="utf-8")
    print(rendered_report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
