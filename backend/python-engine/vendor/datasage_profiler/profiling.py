"""Dataset and column profiling, separate from quality issue detectors."""

from __future__ import annotations

from typing import List

import pandas as pd

from .config import ProfilerConfig
from .models import ColumnProfile, DatasetProfile
from .utils import infer_type_from_values, name_matches


def build_dataset_profile(table: str, frame: pd.DataFrame, config: ProfilerConfig) -> DatasetProfile:
    columns: List[ColumnProfile] = []
    null_tokens = frozenset(
        token.strip().casefold()
        for token in config.missing_tokens
        if token != ""
    )
    for name in frame.columns:
        series = frame[name]
        # CSV columns are usually strings. Normalize null/empty/whitespace
        # masks with pandas string operations instead of a Python loop over
        # every cell; keep the original values for type inference.
        string_values = series.astype("string")
        normalized = string_values.str.strip().str.casefold()
        null_mask = (series.isna() | normalized.isin(null_tokens)).fillna(False)
        empty_mask = (string_values.eq("") & string_values.notna()).fillna(False)
        whitespace_mask = (
            string_values.notna() & ~empty_mask & normalized.eq("")
        ).fillna(False)
        valid_mask = ~(null_mask | empty_mask | whitespace_mask)

        non_null_values = series[valid_mask].tolist()
        unique_count = int(string_values[valid_mask].nunique(dropna=False))
        null_count = int(null_mask.sum())
        empty_count = int(empty_mask.sum())
        whitespace_only_count = int(whitespace_mask.sum())
        columns.append(
            ColumnProfile(
                name=str(name),
                inferred_type=infer_type_from_values(
                    non_null_values,
                    numeric_name_hint=name_matches(str(name), config.numeric_name_patterns),
                    date_name_hint=name_matches(str(name), config.date_name_patterns),
                ),
                non_null_count=len(non_null_values),
                unique_count=unique_count,
                null_count=null_count,
                null_percentage=round((null_count / len(frame) * 100) if len(frame) else 0.0, 6),
                empty_string_count=empty_count,
                whitespace_only_count=whitespace_only_count,
            )
        )
    return DatasetProfile(
        table=table,
        row_count=int(len(frame)),
        column_count=int(len(frame.columns)),
        column_names=[str(name) for name in frame.columns],
        columns=columns,
    )