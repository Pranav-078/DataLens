#!/usr/bin/env python3
"""Compare identical DataLens benchmark reports from main and a feature branch."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


RELATIONSHIP_INFERENCE_MAX_RATIO = 9.0
RELATIONSHIP_INFERENCE_MAX_ABSOLUTE_INCREASE_MS = 125.0
PYTHON_TRACED_MEMORY_MAX_INCREASE_BYTES = 5_000_000


TIMING_KEYS = (
    "csv_load_once",
    "profiling_median",
    "relationship_inference_median",
    "many_to_many_detection_median",
    "relationship_analysis_median",
    "profile_plus_inference_median",
)


def load(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if report.get("benchmark") != "DataLens profiling and relationship inference":
        raise ValueError(f"Unexpected benchmark report: {path}")
    return report


def load_memory(path: Path) -> dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if "python_traced_peak_bytes" not in report.get("memory", {}):
        raise ValueError(f"Unexpected memory benchmark report: {path}")
    return report


def delta_percent(before: float | int | None, after: float | int | None) -> float | None:
    if before is None or after is None or before == 0:
        return None
    return round((float(after) - float(before)) / float(before) * 100, 2)


def compare(
    before: dict[str, Any],
    after: dict[str, Any],
    before_memory: dict[str, Any] | None = None,
    after_memory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if before["dataset"] != after["dataset"]:
        raise ValueError("Baseline and candidate reports do not describe identical datasets.")
    before_timings = before["timings_ms"]
    after_timings = after["timings_ms"]
    def timing_value(report_timings: dict[str, Any], key: str) -> float:
        if key == "many_to_many_detection_median":
            return float(report_timings.get(key, 0.0))
        if key == "relationship_analysis_median":
            return float(report_timings.get(key, report_timings["relationship_inference_median"]))
        return float(report_timings[key])

    timings = {
        key: {
            "baseline": timing_value(before_timings, key),
            "candidate": timing_value(after_timings, key),
            "change_percent": delta_percent(
                timing_value(before_timings, key), timing_value(after_timings, key)
            ),
            "interpretation": "lower_is_better",
        }
        for key in TIMING_KEYS
    }

    before_peak = (
        before_memory.get("memory", {}).get("python_traced_peak_bytes")
        if before_memory is not None
        else before.get("memory", {}).get("python_traced_peak_bytes")
    )
    after_peak = (
        after_memory.get("memory", {}).get("python_traced_peak_bytes")
        if after_memory is not None
        else after.get("memory", {}).get("python_traced_peak_bytes")
    )
    inference_before = timing_value(before_timings, "relationship_inference_median")
    inference_after = timing_value(after_timings, "relationship_inference_median")
    inference_ratio = inference_after / inference_before if inference_before > 0 else None
    inference_absolute_increase = inference_after - inference_before
    inference_exceeded = (
        inference_ratio is not None
        and inference_ratio > RELATIONSHIP_INFERENCE_MAX_RATIO
        and inference_absolute_increase > RELATIONSHIP_INFERENCE_MAX_ABSOLUTE_INCREASE_MS
    )
    memory_increase = (
        int(after_peak) - int(before_peak)
        if before_peak is not None and after_peak is not None
        else None
    )
    memory_exceeded = (
        memory_increase is not None
        and memory_increase > PYTHON_TRACED_MEMORY_MAX_INCREASE_BYTES
    )

    return {
        "comparison": "DataLens main versus feature branch",
        "performance_budget": {
            "passed": not inference_exceeded and not memory_exceeded,
            "relationship_inference": {
                "baseline_ms": inference_before,
                "candidate_ms": inference_after,
                "ratio": round(inference_ratio, 3) if inference_ratio is not None else None,
                "absolute_increase_ms": round(inference_absolute_increase, 3),
                "maximum_ratio": RELATIONSHIP_INFERENCE_MAX_RATIO,
                "maximum_absolute_increase_ms": RELATIONSHIP_INFERENCE_MAX_ABSOLUTE_INCREASE_MS,
                "exceeded": inference_exceeded,
                "policy": "fail only when both the relative and absolute limits are exceeded",
            },
            "python_traced_peak_memory": {
                "increase_bytes": memory_increase,
                "maximum_increase_bytes": PYTHON_TRACED_MEMORY_MAX_INCREASE_BYTES,
                "exceeded": memory_exceeded,
            },
            "scope": "Budget is calibrated to the checked-in 1,107-row fixture; it is not a production capacity target.",
        },
        "dataset": after["dataset"],
        "baseline_environment": before["environment"],
        "candidate_environment": after["environment"],
        "timings_ms": timings,
        "python_traced_peak_memory": {
            "baseline_bytes": before_peak,
            "candidate_bytes": after_peak,
            "change_percent": delta_percent(before_peak, after_peak),
            "measurement_limit": (
                "Python-traced allocations only; this is not process RSS and may not "
                "include all native NumPy/Pandas buffers."
            ),
        },
        "relationship_output": {
            "baseline_count": before["results"]["relationship_count"],
            "candidate_count": after["results"]["relationship_count"],
            "exactly_equal": before["results"]["relationships"] == after["results"]["relationships"],
            "baseline_deterministic": before["results"]["deterministic_relationship_output"],
            "candidate_deterministic": after["results"]["deterministic_relationship_output"],
        },
        "many_to_many_feature": {
            "baseline_supported": "many_to_many_count" in before["results"],
            "baseline_count": before["results"].get("many_to_many_count"),
            "candidate_count": after["results"].get("many_to_many_count", 0),
            "candidate_relationships": after["results"].get("many_to_many_relationships", []),
        },
        "note": (
            "This is a measured comparison on the same CI runner and checked-in fixture. "
            "It is not an Olist or production workload benchmark."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--baseline-memory", type=Path)
    parser.add_argument("--candidate-memory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    baseline_memory = load_memory(args.baseline_memory) if args.baseline_memory else None
    candidate_memory = load_memory(args.candidate_memory) if args.candidate_memory else None
    report = compare(
        load(args.baseline),
        load(args.candidate),
        baseline_memory,
        candidate_memory,
    )
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["performance_budget"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
