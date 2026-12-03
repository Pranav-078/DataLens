"""Tests for the repeatable relationship performance benchmark."""

from __future__ import annotations

import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from evaluation.relationship_benchmark import build_report, load_tables  # noqa: E402


def test_benchmark_runs_on_the_clean_fixture_and_reports_stable_relationships():
    dataset_dir = REPOSITORY_ROOT / "fixtures" / "data" / "v1_clean"
    tables, load_ms = load_tables(dataset_dir)

    report = build_report(
        dataset_dir=dataset_dir,
        tables=tables,
        load_ms=load_ms,
        repeat=1,
        warmup=0,
    )

    assert report["dataset"]["table_count"] == 7
    assert report["dataset"]["total_rows"] > 0
    assert report["dataset"]["total_columns"] > 0
    assert report["results"]["relationship_count"] == 7
    assert report["results"]["deterministic_relationship_output"] is True
    assert report["timings_ms"]["profiling_median"] >= 0
    assert report["timings_ms"]["relationship_inference_median"] >= 0
