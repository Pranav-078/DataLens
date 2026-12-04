import pandas as pd

from datasage_profiler.engine import DataProfiler


def _string_quality_issues(frame: pd.DataFrame):
    result = DataProfiler().profile({"customers": frame})
    return [
        issue
        for issue in result.issues
        if issue.detector == "string_quality_detector"
    ]


def test_string_quality_preserves_empty_whitespace_encoding_and_casing_findings():
    frame = pd.DataFrame({
        "customer_name": [
            "Alice",
            "alice",
            " Alice ",
            "",
            "   ",
            "bad\x01value",
            "ordinary",
        ],
    })

    issues = _string_quality_issues(frame)
    by_type = {}
    for issue in issues:
        by_type.setdefault(issue.issue_type, []).append(issue)

    leading = by_type["leading_trailing_whitespace"]
    assert [(issue.row_reference, issue.observed_value) for issue in leading] == [
        ({"row_index": 2}, " Alice "),
    ]

    encoding = by_type["encoding_edge_case"]
    assert [(issue.row_reference, issue.observed_value) for issue in encoding] == [
        ({"row_index": 5}, "bad\x01value"),
    ]

    empty = by_type["empty_string"][0]
    assert empty.row_reference == {"row_indices": [3]}
    assert empty.details["count"] == 1

    whitespace = by_type["whitespace_only"][0]
    assert whitespace.row_reference == {"row_indices": [4]}
    assert whitespace.details["count"] == 1

    casing = by_type["casing_inconsistency"][0]
    assert casing.row_reference == {"row_indices": [0, 1, 2]}
    # Issue.observed_value is intentionally string-sanitized by _safe_value;
    # the structured variant list remains available in details for consumers.
    assert casing.observed_value == "[' Alice ', 'Alice', 'alice']"
    assert casing.details["variants"] == [" Alice ", "Alice", "alice"]
    assert casing.details["normalized_value"] == "alice"


def test_high_cardinality_unique_strings_do_not_create_casing_findings():
    frame = pd.DataFrame({
        "external_id": [f"ID-{index:08d}" for index in range(5_000)],
    })

    issues = _string_quality_issues(frame)

    assert not any(issue.issue_type == "casing_inconsistency" for issue in issues)
