#!/usr/bin/env python3
"""Repeatable benchmark for DataLens CSV profiling and relationship inference.

Examples:
    python evaluation/relationship_benchmark.py
    python evaluation/relationship_benchmark.py --dataset-dir fixtures/data/v2_dirty --repeat 7
    python evaluation/relationship_benchmark.py --dataset-dir /path/to/multi-table-csvs --repeat 5 --output benchmark.json

The benchmark reports measured timings for the current machine and dataset.
It does not claim relationship accuracy for an arbitrary unlabelled dataset;
use the checked-in ground-truth regression tests for correctness validation.
"""

from __future__ import annotations

import argparse
import cProfile
import io
import json
import platform
import pstats
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

import pandas as pd


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PYTHON_ENGINE_ROOT = REPOSITORY_ROOT / "backend" / "python-engine"
sys.path.insert(0, str(PYTHON_ENGINE_ROOT))

from app.relationships.inference import infer_many_to_many_relationships, infer_relationships  # noqa: E402
from datasage_profiler.engine import DataProfiler  # noqa: E402


def load_tables(dataset_dir: Path) -> tuple[dict[str, pd.DataFrame], float]:
    """Load every CSV in a dataset directory without coercing ID values."""
    if not dataset_dir.is_dir():
        raise NotADirectoryError(f"Dataset directory does not exist: {dataset_dir}")

    started = time.perf_counter()
    tables: dict[str, pd.DataFrame] = {}
    for csv_path in sorted(dataset_dir.glob("*.csv")):
        tables[csv_path.stem] = pd.read_csv(
            csv_path,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
        )
    elapsed_ms = (time.perf_counter() - started) * 1000

    if not tables:
        raise ValueError(f"No .csv files found in dataset directory: {dataset_dir}")
    return tables, elapsed_ms


def run_once(tables: dict[str, pd.DataFrame]) -> dict[str, Any]:
    profile_started = time.perf_counter()
    profiles = DataProfiler().profile(tables)
    profile_ms = (time.perf_counter() - profile_started) * 1000

    relationship_started = time.perf_counter()
    relationships = infer_relationships(tables, profiles.tables)
    relationship_inference_ms = (time.perf_counter() - relationship_started) * 1000

    many_to_many_started = time.perf_counter()
    many_to_many = infer_many_to_many_relationships(tables, relationships)
    many_to_many_detection_ms = (time.perf_counter() - many_to_many_started) * 1000
    relationship_ms = relationship_inference_ms + many_to_many_detection_ms

    relationship_rows = []
    for item in relationships:
        relationship_rows.append(
            {
                "parent": f"{item.parent_table}.{item.parent_column}",
                "child": f"{item.child_table}.{item.child_column}",
                "confidence": item.confidence,
                "confidence_band": item.confidence_band,
                "distinct_value_containment": item.value_overlap,
                "orphan_rows": item.orphan_count,
                "orphan_percentage": item.orphan_percentage,
                "orphan_distinct_values": item.evidence.get(
                    "unmatched_distinct_child_values", 0
                ),
            }
        )

    return {
        "profile_ms": round(profile_ms, 3),
        "relationship_inference_ms": round(relationship_inference_ms, 3),
        "many_to_many_detection_ms": round(many_to_many_detection_ms, 3),
        "relationship_analysis_ms": round(relationship_ms, 3),
        "profile_and_inference_ms": round(profile_ms + relationship_ms, 3),
        "relationship_count": len(relationships),
        "relationships": relationship_rows,
        "many_to_many_count": len(many_to_many),
        "many_to_many_relationships": many_to_many,
    }


def median(values: list[float]) -> float:
    return round(statistics.median(values), 3)


def build_report(
    dataset_dir: Path,
    tables: dict[str, pd.DataFrame],
    load_ms: float,
    repeat: int,
    warmup: int,
) -> dict[str, Any]:
    for _ in range(warmup):
        run_once(tables)

    runs = [run_once(tables) for _ in range(repeat)]
    profile_times = [run["profile_ms"] for run in runs]
    inference_times = [run["relationship_inference_ms"] for run in runs]
    many_to_many_times = [run["many_to_many_detection_ms"] for run in runs]
    analysis_times = [run["relationship_analysis_ms"] for run in runs]
    combined_times = [run["profile_and_inference_ms"] for run in runs]

    rows_by_table = {name: len(frame) for name, frame in tables.items()}
    columns_by_table = {name: len(frame.columns) for name, frame in tables.items()}

    tracemalloc.start()
    run_once(tables)
    current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "benchmark": "DataLens profiling and relationship inference",
        "dataset_directory": str(dataset_dir.resolve()),
        "environment": {
            "python": platform.python_version(),
            "pandas": pd.__version__,
            "platform": platform.platform(),
        },
        "dataset": {
            "table_count": len(tables),
            "total_rows": sum(rows_by_table.values()),
            "total_columns": sum(columns_by_table.values()),
            "rows_by_table": rows_by_table,
            "columns_by_table": columns_by_table,
        },
        "configuration": {
            "repeat": repeat,
            "warmup_runs_excluded": warmup,
        },
        "memory": {
            "python_traced_current_bytes": current_bytes,
            "python_traced_peak_bytes": peak_bytes,
            "measurement_scope": (
                "Python-traced allocations only; this is not process RSS and may not "
                "include all native NumPy/Pandas buffers."
            ),
        },
        "timings_ms": {
            "csv_load_once": round(load_ms, 3),
            "profiling_median": median(profile_times),
            "profiling_samples": profile_times,
            "relationship_inference_median": median(inference_times),
            "relationship_inference_samples": inference_times,
            "many_to_many_detection_median": median(many_to_many_times),
            "many_to_many_detection_samples": many_to_many_times,
            "relationship_analysis_median": median(analysis_times),
            "relationship_analysis_samples": analysis_times,
            "profile_plus_inference_median": median(combined_times),
            "profile_plus_inference_samples": combined_times,
        },
        "results": {
            "relationship_count": runs[-1]["relationship_count"],
            "relationships": runs[-1]["relationships"],
            "deterministic_relationship_output": all(
                run["relationships"] == runs[0]["relationships"] for run in runs[1:]
            ),
            "many_to_many_count": runs[-1]["many_to_many_count"],
            "many_to_many_relationships": runs[-1]["many_to_many_relationships"],
            "deterministic_many_to_many_output": all(
                run["many_to_many_relationships"] == runs[0]["many_to_many_relationships"]
                for run in runs[1:]
            ),
        },
        "accuracy_note": (
            "Timing only for arbitrary datasets. Relationship precision/recall "
            "requires labelled ground truth; checked-in fixture accuracy is "
            "validated by tests/test_relationships_fixture_accuracy.py."
        ),
    }


def profile_relationship_inference(tables: dict[str, pd.DataFrame]) -> None:
    """Print the top cumulative-time functions for one unmeasured inference run."""
    profiles = DataProfiler().profile(tables)
    profiler = cProfile.Profile()
    profiler.enable()
    infer_relationships(tables, profiles.tables)
    profiler.disable()

    stream = io.StringIO()
    pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats("cumulative").print_stats(25)
    print("Relationship inference cProfile (top 25 cumulative functions):")
    print(stream.getvalue())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=REPOSITORY_ROOT / "fixtures" / "data" / "v1_clean",
        help="Directory containing one CSV per table (default: checked-in clean fixture)",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=5,
        help="Measured runs to execute after warm-up (default: 5)",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=1,
        help="Unreported warm-up runs (default: 1)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the JSON report",
    )
    parser.add_argument(
        "--profile-inference",
        action="store_true",
        help="Print cProfile top functions for one separate, unmeasured inference run",
    )
    args = parser.parse_args()

    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.warmup < 0:
        parser.error("--warmup cannot be negative")

    tables, load_ms = load_tables(args.dataset_dir)
    report = build_report(args.dataset_dir, tables, load_ms, args.repeat, args.warmup)
    if args.profile_inference:
        profile_relationship_inference(tables)
    rendered = json.dumps(report, indent=2)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
        print(f"Benchmark report written to {args.output}")

    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
