#!/usr/bin/env python3
"""Measure peak Python-traced memory for one DataLens source tree."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
import tracemalloc
from pathlib import Path

import pandas as pd


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--dataset-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    dataset_dir = args.dataset_dir.resolve()
    sys.path.insert(0, str(repo_root / "backend" / "python-engine"))

    from app.api.profile_tables import _load_csv_string
    from app.relationships.inference import infer_relationships
    try:
        from app.relationships.inference import infer_many_to_many_relationships
    except ImportError:
        infer_many_to_many_relationships = None
    from datasage_profiler.engine import DataProfiler

    tracemalloc.start()
    load_started = time.perf_counter()
    tables = {
        path.stem: _load_csv_string(path.read_text(encoding="utf-8"))
        for path in sorted(dataset_dir.glob("*.csv"))
    }
    load_ms = (time.perf_counter() - load_started) * 1000
    if not tables:
        raise ValueError(f"No CSV files found in {dataset_dir}")

    profile_started = time.perf_counter()
    profiles = DataProfiler().profile(tables)
    profile_ms = (time.perf_counter() - profile_started) * 1000

    inference_started = time.perf_counter()
    relationships = infer_relationships(tables, profiles.tables)
    many_to_many = (
        infer_many_to_many_relationships(tables, relationships)
        if infer_many_to_many_relationships is not None
        else []
    )
    inference_ms = (time.perf_counter() - inference_started) * 1000

    current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    report = {
        "source_tree": str(repo_root),
        "dataset_directory": str(dataset_dir),
        "environment": {
            "python": platform.python_version(),
            "pandas": pd.__version__,
            "platform": platform.platform(),
        },
        "dataset": {
            "table_count": len(tables),
            "total_rows": sum(len(frame) for frame in tables.values()),
            "total_columns": sum(len(frame.columns) for frame in tables.values()),
        },
        "timings_ms": {
            "csv_load": round(load_ms, 3),
            "profiling": round(profile_ms, 3),
            "relationship_inference": round(inference_ms, 3),
        },
        "memory": {
            "python_traced_current_bytes": current_bytes,
            "python_traced_peak_bytes": peak_bytes,
            "measurement_scope": (
                "Python-traced allocations across CSV loading, profiling and relationship inference; "
                "not process RSS and may exclude native Pandas/NumPy buffers."
            ),
        },
        "relationship_count": len(relationships),
        "many_to_many_count": len(many_to_many),
        "many_to_many_relationships": many_to_many,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
