from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY_ROOT))

from evaluation.compare_benchmarks import compare, delta_percent


def _report(*, profile_ms: float, peak_bytes: int, relationships: list[dict]):
    return {
        "benchmark": "DataLens profiling and relationship inference",
        "dataset": {"table_count": 1, "total_rows": 100, "total_columns": 2},
        "environment": {"python": "3.12", "pandas": "2.x", "platform": "test"},
        "timings_ms": {
            "csv_load_once": 10.0,
            "profiling_median": profile_ms,
            "relationship_inference_median": 5.0,
            "profile_plus_inference_median": profile_ms + 5.0,
        },
        "memory": {"python_traced_peak_bytes": peak_bytes},
        "results": {
            "relationship_count": len(relationships),
            "relationships": relationships,
            "deterministic_relationship_output": True,
        },
    }


def test_benchmark_comparison_reports_measured_timing_and_memory_deltas():
    before = _report(profile_ms=100.0, peak_bytes=1000, relationships=[{"parent": "a.id", "child": "b.a_id"}])
    after = _report(profile_ms=80.0, peak_bytes=900, relationships=[{"parent": "a.id", "child": "b.a_id"}])

    result = compare(before, after)

    assert result["timings_ms"]["profiling_median"]["change_percent"] == -20.0
    assert result["python_traced_peak_memory"]["change_percent"] == -10.0
    assert result["relationship_output"]["exactly_equal"] is True


def test_benchmark_comparison_does_not_hide_relationship_output_changes():
    before = _report(profile_ms=100.0, peak_bytes=1000, relationships=[{"parent": "a.id", "child": "b.a_id"}])
    after = _report(profile_ms=80.0, peak_bytes=900, relationships=[])

    result = compare(before, after)

    assert result["relationship_output"]["exactly_equal"] is False
    assert result["relationship_output"]["baseline_count"] == 1
    assert result["relationship_output"]["candidate_count"] == 0


def test_benchmark_comparison_accepts_separate_memory_reports():
    before = _report(profile_ms=100.0, peak_bytes=0, relationships=[])
    after = _report(profile_ms=90.0, peak_bytes=0, relationships=[])
    before_memory = {"memory": {"python_traced_peak_bytes": 2000}}
    after_memory = {"memory": {"python_traced_peak_bytes": 1500}}

    result = compare(before, after, before_memory, after_memory)

    assert result["python_traced_peak_memory"]["baseline_bytes"] == 2000
    assert result["python_traced_peak_memory"]["candidate_bytes"] == 1500
    assert result["python_traced_peak_memory"]["change_percent"] == -25.0


def test_delta_percent_handles_missing_and_zero_baselines():
    assert delta_percent(0, 10) is None
    assert delta_percent(None, 10) is None
    assert delta_percent(10, 12) == 20.0
