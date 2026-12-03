import pandas as pd

from datasage_profiler.engine import DataProfiler


def test_empty_constant_and_exact_duplicate_columns_are_reported_once():
    frame = pd.DataFrame({
        "empty": ["", "NULL", "   "],
        "constant": ["active", "active", "active"],
        "primary": ["A", "B", "C"],
        "copy": ["A", "B", "C"],
        "different": ["A", "B", "D"],
    })

    result = DataProfiler().profile({"customers": frame})
    structural = [
        issue for issue in result.issues
        if issue.detector == "structural_column_detector"
    ]

    by_type_and_column = {(issue.issue_type, issue.column): issue for issue in structural}
    assert ("empty_column", "empty") in by_type_and_column
    assert ("constant_column", "constant") in by_type_and_column
    assert ("duplicate_column", "copy") in by_type_and_column
    assert by_type_and_column[("duplicate_column", "copy")].details["duplicate_of"] == "primary"
    assert ("duplicate_column", "different") not in by_type_and_column

    # Empty and constant columns are not redundantly reported as duplicate
    # columns even when two columns share the same degenerate values.
    assert not any(
        issue.issue_type == "duplicate_column"
        and issue.column in {"empty", "constant"}
        for issue in structural
    )


def test_structural_column_detector_handles_empty_tables_without_false_findings():
    frame = pd.DataFrame(columns=["empty", "also_empty"])
    result = DataProfiler().profile({"empty_table": frame})

    structural = [
        issue for issue in result.issues
        if issue.detector == "structural_column_detector"
    ]
    assert structural == []
