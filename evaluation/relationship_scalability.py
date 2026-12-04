#!/usr/bin/env python3
"""Deterministic small/medium/large/wide relationship inference benchmarks."""

from __future__ import annotations

import argparse
import gc
import json
import logging
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "python-engine"))

from app.relationships.inference import infer_many_to_many_relationships, infer_relationships  # noqa: E402
from datasage_profiler.engine import DataProfiler  # noqa: E402


_profiler_logger = logging.getLogger("datasage-profiler")
_profiler_logger.setLevel(logging.INFO)
if not _profiler_logger.handlers:
    _profiler_logger.addHandler(logging.StreamHandler())
_profiler_logger.propagate = False


CASES = (
    {"name": "small", "rows": 1_000, "decoy_columns": 2},
    {"name": "medium", "rows": 5_000, "decoy_columns": 5},
    {"name": "large", "rows": 20_000, "decoy_columns": 8},
    {"name": "wide", "rows": 1_000, "decoy_columns": 40},
)


def build_tables(rows: int, decoy_columns: int) -> dict[str, pd.DataFrame]:
    region_cardinality = max(20, int(rows**0.5))
    region_values = [f"R{index % region_cardinality:05d}" for index in range(rows)]
    period_values = [f"P{index // region_cardinality:05d}" for index in range(rows)]

    parent: dict[str, list[str]] = {
        "region_id": region_values,
        "period_id": period_values,
    }
    child: dict[str, list[str]] = {
        "sale_id": [f"SALE-{index:08d}" for index in range(rows)],
        "region_id": list(region_values),
        "period_id": list(period_values),
    }

    # One percent of rows are complete orphans; one percent have a partial-null
    # composite tuple. Values remain strings to preserve identifier semantics.
    for index in range(rows):
        if index % 100 == 0:
            child["region_id"][index] = "ORPHAN-REGION"
            child["period_id"][index] = "ORPHAN-PERIOD"
        elif index % 100 == 1:
            child["region_id"][index] = "NULL"

    for column_index in range(decoy_columns):
        name = f"decoy_{column_index:03d}"
        parent[name] = [f"P{column_index:03d}-{index:08d}" for index in range(rows)]
        child[name] = [f"C{column_index:03d}-{index:08d}" for index in range(rows)]

    return {
        "region_periods": pd.DataFrame(parent),
        "sales": pd.DataFrame(child),
    }


def benchmark_case(case: dict[str, int | str]) -> dict[str, object]:
    rows = int(case["rows"])
    decoy_columns = int(case["decoy_columns"])
    tables = build_tables(rows, decoy_columns)

    with tempfile.TemporaryDirectory(prefix="datalens-relationship-bench-") as directory:
        dataset_dir = Path(directory)
        for table_name, frame in tables.items():
            frame.to_csv(dataset_dir / f"{table_name}.csv", index=False)

        gc.collect()
        tracemalloc.start()
        start = time.perf_counter()
        loaded = {
            path.stem: pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False)
            for path in sorted(dataset_dir.glob("*.csv"))
        }
        load_ms = (time.perf_counter() - start) * 1000

        profile_start = time.perf_counter()
        profiles = DataProfiler().profile(loaded)
        profile_ms = (time.perf_counter() - profile_start) * 1000

        inference_start = time.perf_counter()
        inferred = infer_relationships(loaded, profiles.tables)
        bridges = infer_many_to_many_relationships(loaded, inferred)
        inference_ms = (time.perf_counter() - inference_start) * 1000
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    expected_parent = ("region_id", "period_id")
    expected_child = ("region_id", "period_id")
    matches = [
        item for item in inferred
        if item.evidence.get("relationship_type") == "composite_foreign_key"
        and item.parent_table == "region_periods"
        and item.child_table == "sales"
        and tuple(item.parent_columns) == expected_parent
        and tuple(item.child_columns) == expected_child
    ]
    if len(matches) != 1:
        raise AssertionError(
            f"{case['name']}: expected exactly one ordered composite relationship; "
            f"found {len(matches)} among {len(inferred)} inferred relationships"
        )

    relationship = matches[0]
    expected_orphans = (rows + 99) // 100
    expected_partial_nulls = rows // 100
    if relationship.orphan_count != expected_orphans:
        raise AssertionError(
            f"{case['name']}: expected {expected_orphans} orphan rows, "
            f"found {relationship.orphan_count}"
        )
    partial_nulls = int(relationship.evidence.get("child_partial_null_tuple_rows", 0))
    if partial_nulls != expected_partial_nulls:
        raise AssertionError(
            f"{case['name']}: expected {expected_partial_nulls} partial-null rows, "
            f"found {partial_nulls}"
        )

    return {
        "name": case["name"],
        "parent_rows": rows,
        "child_rows": rows,
        "parent_columns": 2 + decoy_columns,
        "child_columns": 3 + decoy_columns,
        "decoy_columns_per_table": decoy_columns,
        "csv_load_ms": round(load_ms, 3),
        "profiling_ms": round(profile_ms, 3),
        "relationship_inference_ms": round(inference_ms, 3),
        "total_ms": round(load_ms + profile_ms + inference_ms, 3),
        "python_traced_peak_memory_bytes": int(peak_bytes),
        "inferred_relationship_count": len(inferred),
        "many_to_many_candidate_count": len(bridges),
        "composite_relationship_detected": True,
        "orphan_rows": relationship.orphan_count,
        "partial_null_child_tuples": partial_nulls,
        "confidence_is_heuristic": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = {
        "benchmark": "DataLens relationship inference scalability",
        "methodology": "Deterministic generated CSVs; one measured pass per case; timings include CSV load, profiling and inference; Python tracemalloc excludes some native allocations.",
        "cases": [benchmark_case(case) for case in CASES],
    }
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
