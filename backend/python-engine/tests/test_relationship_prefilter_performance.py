"""Performance regression tests for relationship candidate prefiltering."""

from __future__ import annotations

import pandas as pd

import app.relationships.inference as inference
from datasage_profiler.engine import DataProfiler


def test_columns_with_incompatible_types_are_not_scanned_for_relationships(monkeypatch):
    customers = pd.DataFrame(
        {
            "customer_id": [f"C{i:03d}" for i in range(30)],
            "created_at": pd.date_range("2024-01-01", periods=30, freq="D"),
            "balance": [float(i) + 0.5 for i in range(30)],
            "active": [i % 2 == 0 for i in range(30)],
        }
    )
    orders = pd.DataFrame(
        {
            "order_id": [f"O{i:03d}" for i in range(60)],
            "customer_id": [f"C{i % 30:03d}" for i in range(60)],
            "placed_at": pd.date_range("2024-02-01", periods=60, freq="h"),
            "total": [float(i) * 2.5 for i in range(60)],
        }
    )
    tables = {"customers": customers, "orders": orders}
    profiles = DataProfiler().profile(tables)
    profile_types = {
        (table.table, column.name): column.inferred_type
        for table in profiles.tables
        for column in table.columns
    }
    assert profile_types[("customers", "balance")] not in inference.PARENT_CANDIDATE_TYPES
    assert profile_types[("orders", "total")] not in inference.PARENT_CANDIDATE_TYPES

    scanned_columns: list[str] = []
    original_counter = inference._count_non_missing_values

    def track_scans(series: pd.Series):
        scanned_columns.append(series.name)
        return original_counter(series)

    monkeypatch.setattr(inference, "_count_non_missing_values", track_scans)
    inferred = inference.infer_relationships(tables, profiles.tables)

    assert any(
        item.parent_table == "customers"
        and item.parent_column == "customer_id"
        and item.child_table == "orders"
        and item.child_column == "customer_id"
        for item in inferred
    )
    assert "balance" not in scanned_columns
    assert "total" not in scanned_columns
