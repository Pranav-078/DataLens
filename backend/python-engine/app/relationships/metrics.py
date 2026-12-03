"""Ground-truth set metrics for relationship inference evaluation."""

from __future__ import annotations


RelationshipKey = tuple[str, str, str, str]


def evaluate_relationship_sets(
    expected: set[RelationshipKey],
    actual: set[RelationshipKey],
) -> dict[str, object]:
    """Compare exact parent/child table-column pairs without fuzzy matching."""
    true_positives = expected & actual
    false_positives = actual - expected
    false_negatives = expected - actual

    precision = len(true_positives) / len(actual) if actual else (1.0 if not expected else 0.0)
    recall = len(true_positives) / len(expected) if expected else (1.0 if not actual else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0

    return {
        "true_positives": len(true_positives),
        "false_positives": len(false_positives),
        "false_negatives": len(false_negatives),
        "expected_count": len(expected),
        "actual_count": len(actual),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "false_positive_relationships": sorted(false_positives),
        "false_negative_relationships": sorted(false_negatives),
    }
