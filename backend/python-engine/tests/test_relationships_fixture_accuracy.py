"""Ground-truth relationship regression tests against the checked-in fixture suite.

The fixture CSVs and manifest are deterministic, synthetic, and versioned.
These tests are intentionally read-only: they load source files and compare
inferred relationships with the declared relational model.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from app.relationships.inference import infer_relationships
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
    }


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
