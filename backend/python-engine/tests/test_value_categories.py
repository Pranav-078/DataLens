from __future__ import annotations

import pandas as pd

from datasage_profiler.engine import DataProfiler


def test_null_empty_and_whitespace_only_values_are_counted_separately():
    frame = pd.DataFrame({
        "value": [None, "", "   ", "NA", "NULL", " data ", "x"],
    })

    result = DataProfiler().profile({"example": frame})
    column = result.tables[0].columns[0]

    # Null tokens are distinct from empty CSV fields and whitespace-only text.
    assert column.null_count == 3
    assert column.empty_string_count == 1
    assert column.whitespace_only_count == 1
    assert column.non_null_count == 2


def test_empty_and_whitespace_only_findings_have_distinct_evidence():
    frame = pd.DataFrame({
        "value": ["", "  ", "\t", "present", "also present"],
    })

    result = DataProfiler().profile({"example": frame})
    by_type = {issue.issue_type: issue for issue in result.issues}

    assert by_type["empty_string"].details["count"] == 1
    assert by_type["whitespace_only"].details["count"] == 2
    assert by_type["empty_string"].row_reference == {"row_indices": [0]}
    assert by_type["whitespace_only"].row_reference == {"row_indices": [1, 2]}
