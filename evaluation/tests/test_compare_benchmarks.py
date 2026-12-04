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
            "many_to_many_detection_median": 0.0,
            "relationship_analysis_median": 5.0,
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


def test_delta_percent_handles_missing_and_zero_baselines():
    assert delta_percent(0, 10) is None
    assert delta_percent(None, 10) is None
    assert delta_percent(10, 12) == 20.0

def test_comparison_supports_baseline_without_many_to_many_timing():
    before = _report(profile_ms=100.0, peak_bytes=1000, relationships=[])
    after = _report(profile_ms=100.0, peak_bytes=1000, relationships=[])
    before["timings_ms"].pop("many_to_many_detection_median")
    before["timings_ms"].pop("relationship_analysis_median")
    after["timings_ms"]["many_to_many_detection_median"] = 12.0
    after["timings_ms"]["relationship_analysis_median"] = 17.0

    result = compare(before, after)

    assert result["timings_ms"]["many_to_many_detection_median"]["baseline"] == 0.0
    assert result["timings_ms"]["many_to_many_detection_median"]["candidate"] == 12.0
    assert result["timings_ms"]["relationship_analysis_median"]["baseline"] == 5.0
    assert result["timings_ms"]["relationship_analysis_median"]["candidate"] == 17.0
