"""Ground-truth relationship regression tests against the checked-in fixture suite.

The fixture CSVs and manifest are deterministic, synthetic, and versioned.
These tests are intentionally read-only: they load source files and compare
inferred relationships with the declared relational model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from app.relationships.inference import infer_many_to_many_relationships, infer_relationships
from app.relationships.metrics import evaluate_relationship_sets
from datasage_profiler.engine import DataProfiler


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_ROOT = REPOSITORY_ROOT / "fixtures"
GROUND_TRUTH_PATH = FIXTURES_ROOT / "ground_truth" / "ground_truth.json"


def _load_fixture_version(version: str) -> dict[str, pd.DataFrame]:
    version_dir = FIXTURES_ROOT / "data" / version
    if not version_dir.is_dir():
        raise AssertionError(f"Required checked-in fixture version is missing: {version_dir}")

    tables: dict[str, pd.DataFrame] = {}
    for csv_path in sorted(version_dir.glob("*.csv")):
        tables[csv_path.stem] = pd.read_csv(
            csv_path,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
        )
    if not tables:
        raise AssertionError(f"No fixture CSV files found in {version_dir}")
    return tables


def _expected_relationships() -> set[tuple[str, str, str, str]]:
    manifest = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    return {
        (
            relation["to_table"],
            relation["to_column"],
            relation["from_table"],
            relation["from_column"],
        )
        for relation in manifest["foreign_keys"]
    }


def _actual_relationships(tables: dict[str, pd.DataFrame]) -> set[tuple[str, str, str, str]]:
    profiles = DataProfiler().profile(tables)
    inferred = infer_relationships(tables, profiles.tables)
    return {
        (item.parent_table, item.parent_column, item.child_table, item.child_column)
        for item in inferred
        if item.evidence.get("relationship_type") != "composite_foreign_key"
    }


def _expected_composite_relationships() -> set[tuple[str, tuple[str, ...], str, tuple[str, ...]]]:
    manifest = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    return {
        (
            item["to_table"], tuple(item["to_columns"]),
            item["from_table"], tuple(item["from_columns"]),
        )
        for item in manifest.get("composite_foreign_keys", [])
    }


def _actual_composite_relationships(
    tables: dict[str, pd.DataFrame],
) -> tuple[set[tuple[str, tuple[str, ...], str, tuple[str, ...]]], list]:
    profiles = DataProfiler().profile(tables)
    inferred = infer_relationships(tables, profiles.tables)
    candidates = [
        item for item in inferred
        if item.evidence.get("relationship_type") == "composite_foreign_key"
    ]
    actual = {
        (
            item.parent_table, tuple(item.parent_columns),
            item.child_table, tuple(item.child_columns),
        )
        for item in candidates
    }
    return actual, candidates


def _expected_relationships_with_valid_parent_keys(
    version: str,
) -> set[tuple[str, str, str, str]]:
    """Dirty fixtures intentionally invalidate some parent PKs.

    Do not expect the engine to label a duplicate/null parent key as a valid
    FK target. The expected set is derived from the fixture manifest and the
    actual parent-column values, not hard-coded per fixture version.
    """
    tables = _load_fixture_version(version)
    expected = _expected_relationships()
    valid: set[tuple[str, str, str, str]] = set()

    for parent_table, parent_column, child_table, child_column in expected:
        values = tables[parent_table][parent_column].astype(str)
        non_missing = values[~values.isin({"", "NULL"})]
        if (
            len(non_missing) >= 20
            and len(non_missing) == len(values)
            and non_missing.nunique(dropna=False) == len(non_missing)
        ):
            valid.add((parent_table, parent_column, child_table, child_column))
    return valid


def _many_to_many_key(item: dict) -> tuple[str, ...]:
    endpoints = sorted([
        (item["left_parent_table"], item["left_parent_column"], item["left_bridge_column"]),
        (item["right_parent_table"], item["right_parent_column"], item["right_bridge_column"]),
    ])
    return (
        endpoints[0][0], endpoints[0][1],
        endpoints[1][0], endpoints[1][1],
        item["bridge_table"], endpoints[0][2], endpoints[1][2],
    )


def _expected_many_to_many(version: str) -> set[tuple[str, ...]]:
    tables = _load_fixture_version(version)
    manifest = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    valid_edges = _expected_relationships_with_valid_parent_keys(version)
    expected = set()
    for item in manifest.get("many_to_many_bridges", []):
        left = (
            item["left_parent_table"], item["left_parent_column"],
            item["bridge_table"], item["left_bridge_column"],
        )
        right = (
            item["right_parent_table"], item["right_parent_column"],
            item["bridge_table"], item["right_bridge_column"],
        )
        if left in valid_edges and right in valid_edges and item["bridge_table"] in tables:
            expected.add(_many_to_many_key(item))
    return expected


def _actual_many_to_many(tables: dict[str, pd.DataFrame]) -> set[tuple[str, ...]]:
    profiles = DataProfiler().profile(tables)
    inferred = infer_relationships(tables, profiles.tables)
    groups = infer_many_to_many_relationships(tables, inferred)
    return {_many_to_many_key(group) for group in groups}


def test_clean_fixture_detects_all_declared_foreign_keys_without_extras():
    tables = _load_fixture_version("v1_clean")
    expected = _expected_relationships()
    actual = _actual_relationships(tables)

    assert actual == expected, (
        f"Relationship precision/recall mismatch. "
        f"Missing={sorted(expected - actual)}; unexpected={sorted(actual - expected)}"
    )


def test_schema_drift_fixture_preserves_all_declared_foreign_keys():
    tables = _load_fixture_version("v3_schema_drift")
    expected = _expected_relationships()
    actual = _actual_relationships(tables)

    assert actual == expected, (
        f"Schema-drift relationship mismatch. "
        f"Missing={sorted(expected - actual)}; unexpected={sorted(actual - expected)}"
    )


def test_dirty_fixture_only_reports_relationships_with_valid_parent_keys():
    tables = _load_fixture_version("v2_dirty")
    expected = _expected_relationships_with_valid_parent_keys("v2_dirty")
    actual = _actual_relationships(tables)

    assert actual == expected, (
        f"Dirty-fixture relationship mismatch. "
        f"Missing={sorted(expected - actual)}; unexpected={sorted(actual - expected)}"
    )


def test_fixture_ground_truth_has_seven_distinct_foreign_keys():
    expected = _expected_relationships()
    assert len(expected) == 7

def test_clean_fixture_detects_declared_many_to_many_bridges_without_extras():
    tables = _load_fixture_version("v1_clean")
    expected = _expected_many_to_many("v1_clean")
    actual = _actual_many_to_many(tables)

    assert len(expected) == 2
    assert actual == expected, (
        f"Many-to-many precision/recall mismatch. "
        f"Missing={sorted(expected - actual)}; unexpected={sorted(actual - expected)}"
    )


def test_dirty_fixture_preserves_many_to_many_bridges_with_valid_parent_keys():
    tables = _load_fixture_version("v2_dirty")
    expected = _expected_many_to_many("v2_dirty")
    actual = _actual_many_to_many(tables)

    assert actual == expected


def test_schema_drift_fixture_preserves_many_to_many_bridges():
    tables = _load_fixture_version("v3_schema_drift")
    expected = _expected_many_to_many("v3_schema_drift")
    actual = _actual_many_to_many(tables)

    assert actual == expected


def test_fixture_ground_truth_declares_two_many_to_many_bridges():
    manifest = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    assert len(manifest["many_to_many_bridges"]) == 2

def test_composite_fixture_detects_exact_ordered_foreign_key_and_preserves_orphan_evidence():
    tables = _load_fixture_version("v4_composite")
    expected = _expected_composite_relationships()
    actual, candidates = _actual_composite_relationships(tables)

    assert actual == expected, (
        f"Composite relationship precision/recall mismatch. "
        f"Missing={sorted(expected - actual)}; unexpected={sorted(actual - expected)}"
    )
    metrics = evaluate_relationship_sets(expected, actual)
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["f1"] == 1.0
    assert metrics["false_positives"] == 0
    assert metrics["false_negatives"] == 0
    assert metrics["false_positive_rate"] is None
    assert len(candidates) == 1
    relationship = candidates[0]
    assert relationship.evidence["parent_tuple_is_unique"] is True
    assert relationship.evidence["child_partial_null_tuple_rows"] == 1
    assert relationship.evidence["unmatched_child_rows"] == 1
    assert relationship.orphan_examples == ["1 | P0"]
    assert relationship.evidence["tuple_containment"] > 0.9

