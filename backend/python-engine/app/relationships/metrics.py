"""Ground-truth set metrics for relationship inference evaluation."""

from __future__ import annotations

from typing import Iterable

RelationshipKey = tuple[str, ...]


def evaluate_relationship_sets(
    expected: set[RelationshipKey],
    actual: set[RelationshipKey],
    candidate_universe: Iterable[RelationshipKey] | None = None,
) -> dict[str, object]:
    """Compare exact keys; report negative-class rates only with a declared universe."""
    true_positives = expected & actual
    false_positives = actual - expected
    false_negatives = expected - actual

    precision = len(true_positives) / len(actual) if actual else (1.0 if not expected else 0.0)
    recall = len(true_positives) / len(expected) if expected else (1.0 if not actual else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    false_negative_rate = len(false_negatives) / len(expected) if expected else 0.0

    result: dict[str, object] = {
        "true_positives": len(true_positives),
        "false_positives": len(false_positives),
        "false_negatives": len(false_negatives),
        "expected_count": len(expected),
        "actual_count": len(actual),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "false_negative_rate": round(false_negative_rate, 6),
        "false_positive_rate": None,
        "true_negatives": None,
        "accuracy": None,
        "candidate_universe_count": None,
        "false_positive_relationships": sorted(false_positives),
        "false_negative_relationships": sorted(false_negatives),
    }

    if candidate_universe is not None:
        universe = set(candidate_universe) | expected | actual
        true_negatives = universe - expected - actual
        negative_count = len(false_positives) + len(true_negatives)
        result.update({
            "candidate_universe_count": len(universe),
            "true_negatives": len(true_negatives),
            "false_positive_rate": round(
                len(false_positives) / negative_count if negative_count else 0.0, 6
            ),
            "accuracy": round(
                (len(true_positives) + len(true_negatives)) / len(universe)
                if universe else 1.0,
                6,
            ),
        })

    return result
