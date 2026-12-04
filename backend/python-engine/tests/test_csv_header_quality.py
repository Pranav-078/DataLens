import pandas as pd

from app.api.profile_tables import _load_csv_string
from datasage_profiler.engine import DataProfiler


def test_duplicate_and_empty_csv_headers_are_preserved_as_quality_findings():
    frame = _load_csv_string("id,id,,name\n1,2,3,A\n4,5,6,B\n")
    assert list(frame.columns) == ["id", "id.1", "Unnamed: 2", "name"]
    assert frame.attrs["original_headers"] == ["id", "id", "", "name"]

    result = DataProfiler().profile({"orders": frame})
    structural = [
        issue for issue in result.issues
        if issue.detector == "structural_column_detector"
    ]

    assert any(
        issue.issue_type == "duplicate_column_name"
        and issue.column == "id.1"
        and issue.details["duplicate_of"] == "id"
        for issue in structural
    )
    assert any(
        issue.issue_type == "empty_column_name"
        and issue.column == "Unnamed: 2"
        for issue in structural
    )
