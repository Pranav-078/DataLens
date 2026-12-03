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


def expected_relationships(
    manifest: dict[str, Any], tables: dict[str, pd.DataFrame]
) -> set[tuple[str, str, str, str]]:
    expected = set()
    for item in manifest["foreign_keys"]:
        parent_table = item["to_table"]
        parent_column = item["to_column"]
        values = tables[parent_table][parent_column].astype(str)
        non_missing = values[~values.isin({"", "NULL"})]
        # A relationship cannot be expected from a parent column that is
        # itself invalid as a key in this particular fixture version.
        if (
            len(non_missing) >= 20
            and len(non_missing) == len(values)
            and non_missing.nunique(dropna=False) == len(non_missing)
        ):
            expected.add((
                parent_table, parent_column,
                item["from_table"], item["from_column"],
            ))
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
    args = parser.parse_args()

    tables = load_tables(args.dataset_dir)
    manifest = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    expected = expected_relationships(manifest, tables)
    profiles = DataProfiler().profile(tables)
    inferred = infer_relationships(tables, profiles.tables)
    actual = {
        (item.parent_table, item.parent_column, item.child_table, item.child_column)
        for item in inferred
    }
    many_to_many = infer_many_to_many_relationships(tables, inferred)
    report = evaluate_relationship_sets(expected, actual)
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
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
