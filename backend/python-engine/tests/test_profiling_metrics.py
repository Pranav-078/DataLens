import pandas as pd

from datasage_profiler.config import ProfilerConfig
from datasage_profiler.profiling import build_dataset_profile


def test_profile_separates_null_empty_whitespace_and_case_sensitive_uniques():
    frame = pd.DataFrame({
        "customer_code": [None, "NULL", "", "   ", "A", "a", "A"],
    })

    profile = build_dataset_profile("customers", frame, ProfilerConfig())
    column = profile.columns[0]

    assert column.null_count == 2
    assert column.empty_string_count == 1
    assert column.whitespace_only_count == 1
    assert column.non_null_count == 3
    assert column.unique_count == 2
    assert column.null_percentage == round(2 / 7 * 100, 6)


def test_custom_whitespace_missing_token_keeps_empty_and_whitespace_buckets_distinct():
    config = ProfilerConfig(missing_tokens=frozenset({"", "  "}))
    frame = pd.DataFrame({"value": ["", " ", "x"]})

    column = build_dataset_profile("example", frame, config).columns[0]

    # Tokens are compared after value trimming, but the configured token itself
    # is not rewritten; a whitespace-only value stays in its own bucket.
    assert column.null_count == 0
    assert column.empty_string_count == 1
    assert column.whitespace_only_count == 1
    assert column.non_null_count == 1


def test_empty_table_has_zero_counts_and_zero_null_percentage():
    frame = pd.DataFrame({"id": pd.Series(dtype="object")})

    column = build_dataset_profile("empty", frame, ProfilerConfig()).columns[0]

    assert column.non_null_count == 0
    assert column.unique_count == 0
    assert column.null_count == 0
    assert column.empty_string_count == 0
    assert column.whitespace_only_count == 0
    assert column.null_percentage == 0.0
