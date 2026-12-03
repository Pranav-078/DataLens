from app.relationships.metrics import evaluate_relationship_sets


def test_relationship_metrics_report_exact_tp_fp_fn_and_f1():
    expected = {
        ("customers", "id", "orders", "customer_id"),
        ("products", "id", "items", "product_id"),
    }
    actual = {
        ("customers", "id", "orders", "customer_id"),
        ("users", "id", "events", "user_id"),
    }

    result = evaluate_relationship_sets(expected, actual)

    assert result["true_positives"] == 1
    assert result["false_positives"] == 1
    assert result["false_negatives"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 0.5
    assert result["f1"] == 0.5
    assert result["false_negative_rate"] == 0.5
    assert result["false_positive_rate"] is None
    assert result["accuracy"] is None
    assert result["false_positive_relationships"] == [("users", "id", "events", "user_id")]
    assert result["false_negative_relationships"] == [("products", "id", "items", "product_id")]


def test_relationship_metrics_calculate_negative_rates_only_with_declared_universe():
    expected = {("customers", "id", "orders", "customer_id")}
    actual = {
        ("customers", "id", "orders", "customer_id"),
        ("users", "id", "events", "user_id"),
    }
    universe = {
        ("customers", "id", "orders", "customer_id"),
        ("users", "id", "events", "user_id"),
        ("products", "id", "items", "product_id"),
        ("accounts", "id", "payments", "account_id"),
    }

    result = evaluate_relationship_sets(expected, actual, universe)

    assert result["true_positives"] == 1
    assert result["false_positives"] == 1
    assert result["false_negatives"] == 0
    assert result["true_negatives"] == 2
    assert result["false_positive_rate"] == 0.333333
    assert result["false_negative_rate"] == 0.0
    assert result["accuracy"] == 0.75
    assert result["candidate_universe_count"] == 4


def test_relationship_metrics_handle_perfect_empty_prediction():
    result = evaluate_relationship_sets(set(), set())
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0
    assert result["f1"] == 1.0


def test_relationship_metrics_zero_precision_when_predictions_are_only_false_positives():
    result = evaluate_relationship_sets(
        {("customers", "id", "orders", "customer_id")},
        {("users", "id", "events", "user_id")},
    )
    assert result["precision"] == 0.0
    assert result["recall"] == 0.0
    assert result["f1"] == 0.0
