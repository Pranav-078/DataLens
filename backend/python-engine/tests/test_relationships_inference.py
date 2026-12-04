"""
Tests for app/relationships/inference.py.

Synthetic fixtures only — the authoritative datasage-fixtures repository is
never touched here, consistent with the Phase 2 requirement that unit
tests use small, purpose-built data. Where realistic Phase 1 ColumnProfile
stats are needed, they're produced by actually running the real, unmodified
DataProfiler() engine over a small synthetic DataFrame, rather than
hand-constructing ColumnProfile objects — this exercises the real
integration seam, not just a mock of it.
"""

import pandas as pd
import pytest

# Must be imported before anything under datasage_profiler.* — importing
# this module is what patches sys.path to make that package resolvable
# (see app/_vendor_path.py's docstring). Same ordering requirement as the
# existing tests/test_phase1_adapter.py.
from app.relationships.inference import (
    infer_relationships,
    name_similarity,
    name_similarity_at_least,
    type_exactness,
    _is_parent_candidate,
    _compute_containment,
    _normalize_token,
    CONFIDENCE_WEIGHT_CONTAINMENT,
    CONFIDENCE_WEIGHT_NAME_SIMILARITY,
    CONFIDENCE_WEIGHT_TYPE_EXACTNESS,
    CONFIDENCE_WEIGHT_NULL_RATE,
    CONFIDENCE_BAND_HIGH_MIN,
    CONFIDENCE_BAND_MEDIUM_MIN,
    MIN_CONTAINMENT,
    MIN_CONFIDENCE_TO_REPORT,
    MAX_ORPHAN_EXAMPLES,
)

from datasage_profiler.engine import DataProfiler


def profile(tables: dict[str, pd.DataFrame]):
    """Runs the real Phase 1 engine to get real ColumnProfile stats."""
    return DataProfiler().profile(tables)


def make_customers(n: int = 30) -> pd.DataFrame:
    return pd.DataFrame({"id": [f"C{i:03d}" for i in range(n)], "name": [f"Customer {i}" for i in range(n)]})


# ──────────────────────────────────────────────────────────────────────
# A. Positive relationship
# ──────────────────────────────────────────────────────────────────────


class TestPositiveRelationship:
    def test_orders_customer_id_references_customers_id(self):
        customers = make_customers(30)
        # Every order's customer_id is a real customer id -> perfect containment.
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(50)],
            "customer_id": [customers["id"][i % 30] for i in range(50)],
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)

        matches = [r for r in relationships if r.child_table == "orders" and r.child_column == "customer_id"]
        assert len(matches) == 1
        rel = matches[0]
        assert rel.parent_table == "customers"
        assert rel.parent_column == "id"
        assert rel.value_overlap == 1.0
        assert rel.orphan_count == 0
        assert rel.confidence_band in {"high", "medium"}

    def test_evidence_explains_why_the_relationship_was_inferred(self):
        customers = make_customers(25)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(40)],
            "customer_id": [customers["id"][i % 25] for i in range(40)],
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)
        [rel] = [r for r in infer_relationships(tables, result.tables) if r.child_column == "customer_id"]

        assert "score_terms" in rel.evidence
        assert "weights_used" in rel.evidence
        assert set(rel.evidence["score_terms"].keys()) >= {
            "containment", "name_similarity", "type_exactness", "null_rate_score",
        }
        assert rel.evidence["parent_distinct_count"] == 25


# ──────────────────────────────────────────────────────────────────────
# B. No relationship — unrelated columns must not produce one
# ──────────────────────────────────────────────────────────────────────


class TestNoRelationship:
    def test_unrelated_columns_with_no_value_overlap_produce_nothing(self):
        customers = make_customers(30)
        # products has no plausible FK into customers at all.
        products = pd.DataFrame({
            "sku": [f"SKU{i:04d}" for i in range(30)],
            "category": ["electronics", "home", "toys"] * 10,
        })
        tables = {"customers": customers, "products": products}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        assert relationships == []

    def test_similar_column_names_alone_do_not_create_a_false_relationship(self):
        """The exact scenario requirement 5 warns about: two columns named
        alike but with genuinely unrelated values must not be linked."""
        customers = make_customers(30)
        # "customer_id" name, but values are from a totally different
        # domain (UUID-like strings), so containment will be ~0.
        unrelated = pd.DataFrame({
            "customer_id": [f"ZZZ-{i:05d}-UNRELATED" for i in range(30)],
            "notes": ["x"] * 30,
        })
        tables = {"customers": customers, "unrelated_table": unrelated}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        matches = [r for r in relationships if r.child_table == "unrelated_table"]
        assert matches == [], (
            "name similarity alone must never be sufficient — containment was ~0 here"
        )

    def test_self_relationships_are_never_inferred(self):
        customers = make_customers(30)
        tables = {"customers": customers}
        result = profile(tables)
        assert infer_relationships(tables, result.tables) == []

    def test_low_containment_is_hard_gated_even_with_perfect_name_match(self):
        parent = pd.DataFrame({"id": [f"P{i:03d}" for i in range(25)]})
        # Only ~20% of child values exist in parent -> below MIN_CONTAINMENT.
        child_values = [f"P{i:03d}" for i in range(5)] + [f"X{i:03d}" for i in range(45)]
        child = pd.DataFrame({"id": child_values})
        tables = {"parent": parent, "child": child}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        assert relationships == []


# ──────────────────────────────────────────────────────────────────────
# C. Orphan detection
# ──────────────────────────────────────────────────────────────────────


class TestOrphanDetection:
    def test_known_invalid_fk_values_are_detected_as_orphans(self):
        # A 100-customer parent, with only 40 of them actually referenced
        # by orders, leaves real headroom against the cardinality gate
        # (child distinct <= parent distinct * 1.05) once 10 distinct bad
        # ids are added — unlike referencing all 100, which would leave
        # almost no room for any orphan values at all.
        customers = make_customers(100)
        valid_pool = list(customers["id"])[:40]
        bad_ids = [f"BAD{i}" for i in range(10)]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(50)],
            "customer_id": valid_pool + bad_ids,
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)

        [rel] = [r for r in infer_relationships(tables, result.tables) if r.child_column == "customer_id"]
        assert rel.orphan_count == 10
        assert rel.orphan_percentage == pytest.approx(20.0, abs=0.01)
        assert set(rel.orphan_examples).issubset(set(bad_ids))

    def test_orphan_examples_are_bounded_and_deterministic(self):
        # 100-customer parent; only 20 of them repeatedly referenced by
        # orders, leaving ample headroom for 8 distinct bad values without
        # tripping the cardinality gate (20 + 8 = 28 child-distinct, far
        # under 100 * 1.05 = 105).
        customers = make_customers(100)
        valid_pool = list(customers["id"])[:20]
        bad_ids = [f"BAD{i:03d}" for i in range(8)]  # more than MAX_ORPHAN_EXAMPLES (5)
        orders = pd.DataFrame({
            "order_id": [f"O{i:04d}" for i in range(188)],
            "customer_id": [valid_pool[i % 20] for i in range(180)] + bad_ids,
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)

        [rel] = [r for r in infer_relationships(tables, result.tables) if r.child_column == "customer_id"]
        assert rel.orphan_count == 8  # all 8 distinct bad values correctly counted...
        assert len(rel.orphan_examples) == MAX_ORPHAN_EXAMPLES  # ...but the examples list is capped
        assert rel.orphan_examples == sorted(rel.orphan_examples)  # deterministic ordering

    def test_no_complete_source_column_is_ever_stored_in_evidence_or_examples(self):
        customers = make_customers(50)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(50)],
            "customer_id": list(customers["id"]),
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)
        [rel] = [r for r in infer_relationships(tables, result.tables) if r.child_column == "customer_id"]

        assert len(rel.orphan_examples) <= MAX_ORPHAN_EXAMPLES
        serialized_evidence_size = len(str(rel.evidence))
        assert serialized_evidence_size < 5000  # nowhere near large enough to hold a 50-row column


# ──────────────────────────────────────────────────────────────────────
# D. Confidence determinism
# ──────────────────────────────────────────────────────────────────────


class TestDeterminism:
    def test_same_input_produces_the_same_confidence_every_time(self):
        customers = make_customers(30)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(45)],
            "customer_id": [customers["id"][i % 30] for i in range(45)],
        })
        tables = {"customers": customers, "orders": orders}

        results = []
        for _ in range(5):
            result = profile(tables)
            [rel] = [r for r in infer_relationships(tables, result.tables) if r.child_column == "customer_id"]
            results.append(rel.confidence)

        assert len(set(results)) == 1, f"confidence varied across runs: {results}"

    def test_output_ordering_is_deterministic_regardless_of_dict_construction_order(self):
        customers = make_customers(30)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(40)],
            "customer_id": [customers["id"][i % 30] for i in range(40)],
        })

        tables_a = {"customers": customers, "orders": orders}
        tables_b = {"orders": orders, "customers": customers}  # reversed insertion order

        result_a = profile(tables_a)
        result_b = profile(tables_b)
        rels_a = infer_relationships(tables_a, result_a.tables)
        rels_b = infer_relationships(tables_b, result_b.tables)

        assert [(r.parent_table, r.parent_column, r.child_table, r.child_column) for r in rels_a] == [
            (r.parent_table, r.parent_column, r.child_table, r.child_column) for r in rels_b
        ]


# ──────────────────────────────────────────────────────────────────────
# Confidence weights / bands — explicit, testable design constants
# ──────────────────────────────────────────────────────────────────────


class TestConfidenceWeightsAndBands:
    def test_weights_sum_to_exactly_one(self):
        total = (
            CONFIDENCE_WEIGHT_CONTAINMENT
            + CONFIDENCE_WEIGHT_NAME_SIMILARITY
            + CONFIDENCE_WEIGHT_TYPE_EXACTNESS
            + CONFIDENCE_WEIGHT_NULL_RATE
        )
        assert total == pytest.approx(1.0)

    def test_confidence_formula_matches_the_documented_weighted_sum(self):
        containment, name_sim, type_score, null_rate = 0.9, 0.8, 1.0, 0.95
        expected = round(
            CONFIDENCE_WEIGHT_CONTAINMENT * containment
            + CONFIDENCE_WEIGHT_NAME_SIMILARITY * name_sim
            + CONFIDENCE_WEIGHT_TYPE_EXACTNESS * type_score
            + CONFIDENCE_WEIGHT_NULL_RATE * null_rate,
            6,
        )
        assert expected == pytest.approx(0.55 * 0.9 + 0.20 * 0.8 + 0.15 * 1.0 + 0.10 * 0.95)

    @pytest.mark.parametrize(
        "confidence,expected_band",
        [
            (0.95, "high"),
            (CONFIDENCE_BAND_HIGH_MIN, "high"),
            (0.84999, "medium"),
            (CONFIDENCE_BAND_MEDIUM_MIN, "medium"),
            (0.5, "low"),
            (0.64999, "low"),
        ],
    )
    def test_confidence_band_boundaries(self, confidence, expected_band):
        from app.relationships.inference import _confidence_band

        assert _confidence_band(confidence) == expected_band

    def test_min_confidence_to_report_matches_min_containment_by_documented_coincidence(self):
        # Both happen to be 0.50 but gate different quantities (raw
        # containment vs final weighted confidence) — this test exists so
        # a future edit to one doesn't silently drift without notice.
        assert MIN_CONFIDENCE_TO_REPORT == 0.50
        assert MIN_CONTAINMENT == 0.50


# ──────────────────────────────────────────────────────────────────────
# Pure helper functions
# ──────────────────────────────────────────────────────────────────────


class TestNameSimilarity:
    def test_exact_normalized_match_scores_1(self):
        assert name_similarity("customers", "customer_id", "orders", "customer_id") == 1.0

    def test_completely_different_names_score_low(self):
        score = name_similarity("customers", "id", "orders", "shipping_zone")
        assert score < 0.5

    def test_is_pure_and_deterministic(self):
        a = name_similarity("customers", "id", "orders", "customer_id")
        b = name_similarity("customers", "id", "orders", "customer_id")
        assert a == b

    def test_threshold_prefilter_preserves_accepted_scores(self):
        pairs = [
            ("customers", "customer_id", "orders", "customer_id"),
            ("customers", "id", "orders", "customer_id"),
            ("regions", "region_code", "sales", "region_code"),
        ]
        for parent_table, parent_column, child_table, child_column in pairs:
            expected = name_similarity(parent_table, parent_column, child_table, child_column)
            actual = name_similarity_at_least(
                parent_table, parent_column, child_table, child_column, 0.30
            )
            if expected >= 0.30:
                assert actual == expected
            else:
                assert actual is None

    def test_threshold_prefilter_rejects_names_below_threshold(self):
        assert name_similarity_at_least(
            "customers", "id", "orders", "shipping_zone", 0.30
        ) is None


class TestTypeExactness:
    def test_exact_match_is_1(self):
        assert type_exactness("integer", "integer") == 1.0

    def test_int_string_mismatch_is_0_6(self):
        assert type_exactness("integer", "string") == 0.6
        assert type_exactness("string", "integer") == 0.6

    def test_incompatible_types_score_0(self):
        assert type_exactness("date", "boolean") == 0.0


class TestNormalizeToken:
    def test_strips_id_suffix(self):
        assert _normalize_token("customer_id") == "customer"

    def test_never_returns_empty_string(self):
        assert _normalize_token("id") != ""


class TestManyToManyBridgeDetection:
    @staticmethod
    def _bridge_tables():
        authors = pd.DataFrame({"author_id": [f"A{i:03d}" for i in range(30)]})
        books = pd.DataFrame({"book_id": [f"B{i:03d}" for i in range(20)]})
        bridge = pd.DataFrame({
            "author_id": [f"A{i % 30:03d}" for i in range(60)],
            "book_id": [f"B{i % 20:03d}" for i in range(60)],
        })
        return {"authors": authors, "books": books, "author_books": bridge}

    def test_detects_many_to_many_only_through_a_complete_unique_bridge(self):
        from app.relationships.inference import infer_many_to_many_relationships

        tables = self._bridge_tables()
        profiles = profile(tables)
        edges = infer_relationships(tables, profiles.tables)
        groups = infer_many_to_many_relationships(tables, edges)

        assert len(edges) == 2
        assert len(groups) == 1
        group = groups[0]
        assert group["relationship_type"] == "many_to_many"
        assert group["bridge_table"] == "author_books"
        assert group["complete_pair_rows"] == 60
        assert group["distinct_pair_count"] == 60
        assert group["pair_uniqueness_percentage"] == 100.0
        assert group["pair_coverage_percentage"] == 100.0
        assert all(edge.evidence["many_to_many_groups"] == groups for edge in edges)

    def test_does_not_label_duplicate_bridge_pairs_as_valid_many_to_many(self):
        from app.relationships.inference import infer_many_to_many_relationships

        tables = self._bridge_tables()
        tables["author_books"] = pd.concat(
            [tables["author_books"], tables["author_books"].iloc[[0]]],
            ignore_index=True,
        )
        profiles = profile(tables)
        edges = infer_relationships(tables, profiles.tables)

        assert infer_many_to_many_relationships(tables, edges) == []

    def test_does_not_label_incomplete_bridge_keys_as_many_to_many(self):
        from app.relationships.inference import infer_many_to_many_relationships

        tables = self._bridge_tables()
        tables["author_books"].loc[:10, "book_id"] = ""
        profiles = profile(tables)
        edges = infer_relationships(tables, profiles.tables)

        assert infer_many_to_many_relationships(tables, edges) == []


class TestVectorizedValueCounts:
    def test_frequency_counts_preserve_identifier_text_and_exclude_missing_tokens(self):
        from app.relationships.inference import _count_non_missing_values

        values = pd.Series(["001", "1", "1", "NULL", "", "   ", " A "])
        counts = _count_non_missing_values(values)

        assert counts == {"001": 1, "1": 2, " A ": 1}


class TestPrimaryKeyCandidateDiagnostics:
    def test_reports_strict_primary_key_candidates_with_exact_counts(self):
        from app.relationships.inference import analyze_primary_key_candidates

        tables = {
            "customers": pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]}),
        }
        profiles = profile(tables)
        candidates = analyze_primary_key_candidates(tables, profiles.tables)
        candidate = next(item for item in candidates if item["column_name"] == "customer_id")

        assert candidate["candidate_status"] == "primary_key_candidate"
        assert candidate["is_primary_key_candidate"] is True
        assert candidate["is_reference_key_candidate"] is True
        assert candidate["confidence"] == 1.0
        assert candidate["distinct_count"] == 30
        assert candidate["duplicate_rows_count"] == 0
        assert candidate["missing_count"] == 0
        assert candidate["rejection_reasons"] == []

    def test_reports_duplicate_parent_keys_as_rejected_with_duplicate_counts(self):
        from app.relationships.inference import analyze_primary_key_candidates

        values = [f"C{i:03d}" for i in range(30)] + ["C000"]
        tables = {"customers": pd.DataFrame({"customer_id": values})}
        profiles = profile(tables)
        candidate = analyze_primary_key_candidates(tables, profiles.tables)[0]

        assert candidate["candidate_status"] == "rejected"
        assert candidate["is_primary_key_candidate"] is False
        assert candidate["duplicate_key_values_count"] == 1
        assert candidate["duplicate_rows_count"] == 1
        assert "duplicate_non_null_key_values" in candidate["rejection_reasons"]

    def test_unique_but_nullable_key_is_not_misreported_as_a_primary_key(self):
        from app.relationships.inference import analyze_primary_key_candidates

        values = [f"C{i:03d}" for i in range(30)] + [""]
        tables = {"customers": pd.DataFrame({"customer_id": values})}
        profiles = profile(tables)
        candidate = analyze_primary_key_candidates(tables, profiles.tables)[0]

        assert candidate["candidate_status"] == "reference_key_candidate", {
            "inferred_type": candidate["inferred_type"],
            "distinct_count": candidate["distinct_count"],
            "non_missing_count": candidate["non_missing_count"],
            "uniqueness_ratio": candidate["uniqueness_ratio"],
            "missing_percentage": candidate["missing_percentage"],
            "rejection_reasons": candidate["rejection_reasons"],
        }
        assert candidate["is_primary_key_candidate"] is False
        assert candidate["is_reference_key_candidate"] is True
        assert candidate["empty_string_count"] == 1
        assert "nullable_unique_reference_key_not_a_strict_primary_key" in candidate["rejection_reasons"]

    def test_unique_parent_key_above_ten_percent_missing_is_rejected(self):
        from app.relationships.inference import analyze_primary_key_candidates

        values = [f"C{i:03d}" for i in range(27)] + [""] * 4
        tables = {"customers": pd.DataFrame({"customer_id": values})}
        profiles = profile(tables)
        candidate = analyze_primary_key_candidates(tables, profiles.tables)[0]

        assert candidate["candidate_status"] == "rejected"
        assert candidate["is_reference_key_candidate"] is False
        assert candidate["missing_percentage"] > 10.0
        assert "missing_key_rate_exceeds_10_percent" in candidate["rejection_reasons"]

    def test_fast_preview_marks_key_type_inference_as_sampled(self):
        from app.relationships.inference import analyze_primary_key_candidates

        tables = {"customers": pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})}
        profiles = profile(tables)
        candidate = analyze_primary_key_candidates(
            tables, profiles.tables, profile_mode="fast"
        )[0]

        assert candidate["statistics_source"] == "full_source"
        assert candidate["type_inference_source"] == "sampled_profile"
        assert candidate["profile_mode"] == "fast"

    def test_small_unique_tables_are_reported_as_insufficient_evidence(self):
        from app.relationships.inference import analyze_primary_key_candidates

        tables = {"lookup": pd.DataFrame({"code": [f"K{i}" for i in range(10)]})}
        profiles = profile(tables)
        candidate = analyze_primary_key_candidates(tables, profiles.tables)[0]

        assert candidate["candidate_status"] == "small_lookup_key_candidate"
        assert candidate["is_primary_key_candidate"] is False
        assert candidate["is_small_lookup_candidate"] is True
        assert "small_lookup_requires_exact_high_confidence_child_match" in candidate["review_notes"]


class TestAmbiguousParentCandidates:
    def test_equal_parent_candidates_are_flagged_instead_of_appearing_verified(self):
        values = [f"ID{i:03d}" for i in range(30)]
        tables = {
            "alpha": pd.DataFrame({"id": values}),
            "beta": pd.DataFrame({"id": values}),
            "records": pd.DataFrame({"id": values}),
        }
        profiles = profile(tables)
        relationships = infer_relationships(tables, profiles.tables)
        record_relationship = next(
            item for item in relationships
            if item.child_table == "records" and item.child_column == "id"
        )

        assert record_relationship.evidence["ambiguous_parent_candidates"] is True
        assert record_relationship.evidence["confidence_margin_to_next_candidate"] == 0.0
        assert record_relationship.evidence["verification_level"] == "ambiguous_inferred"
        assert len(record_relationship.evidence["other_candidate_parents"]) >= 1
        assert "multiple_parent_candidates_have_similar_confidence" in record_relationship.evidence["uncertainty_reasons"]


class TestConservativeValueNormalization:
    def test_trim_whitespace_matches_identifiers_without_changing_source_values(self):
        parent = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})
        child = pd.DataFrame({"customer_id": [f" C{i:03d} " for i in range(30)]})
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)
        relationships = infer_relationships(tables, profiles.tables)

        assert len(relationships) == 1
        relation = relationships[0]
        assert relation.value_overlap == 1.0
        assert relation.evidence["raw_value_overlap"] == 0.0
        assert relation.evidence["normalization_method"] == "trim_whitespace"
        assert relation.evidence["normalization_penalty"] == 0.03
        assert relation.orphan_count == 0
        assert "non_exact_value_normalization_was_required" in relation.evidence["uncertainty_reasons"]

    def test_casefold_matching_is_explicit_and_penalized(self):
        parent = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})
        child = pd.DataFrame({"customer_id": [f"c{i:03d}" for i in range(30)]})
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)
        relationships = infer_relationships(tables, profiles.tables)

        assert len(relationships) == 1
        relation = relationships[0]
        assert relation.value_overlap == 1.0
        assert relation.evidence["raw_value_overlap"] == 0.0
        assert relation.evidence["normalization_method"] == "trim_whitespace_casefold"
        assert relation.evidence["normalization_penalty"] == 0.08
        assert "case_insensitive_matching_was_used" in relation.evidence["uncertainty_reasons"]

    def test_normalization_is_rejected_when_it_collapses_distinct_parent_keys(self):
        parent_values = ["A", " A "] + [f"C{i:03d}" for i in range(2, 30)]
        child_values = ["A", " a "] + [f"C{i:03d}" for i in range(2, 30)]
        tables = {
            "customers": pd.DataFrame({"customer_id": parent_values}),
            "orders": pd.DataFrame({"customer_id": child_values}),
        }
        profiles = profile(tables)
        relationships = infer_relationships(tables, profiles.tables)

        assert len(relationships) == 1
        relation = relationships[0]
        assert relation.evidence["normalization_method"] == "exact_string"
        assert relation.evidence["raw_value_overlap"] < 1.0
        assert relation.orphan_count == 1

    def test_leading_zero_identifiers_are_never_numerically_coerced(self):
        parent = pd.DataFrame({"customer_id": [f"{i:03d}" for i in range(30)]})
        child = pd.DataFrame({"customer_id": [str(i) for i in range(30)]})
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)

        assert infer_relationships(tables, profiles.tables) == []


class TestMissingValueEvidence:
    def test_empty_and_whitespace_values_are_not_reported_as_null_or_orphans(self):
        parent = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})
        child = pd.DataFrame({
            "customer_id": ["C000", "NOT-FOUND", None, "", "   "],
        })
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)
        relationships = infer_relationships(tables, profiles.tables)

        assert len(relationships) == 1
        relation = relationships[0]
        assert relation.orphan_count == 1
        assert relation.orphan_percentage == 50.0
        assert relation.evidence["child_checked_count"] == 2
        assert relation.evidence["child_non_null_count"] == 2
        assert relation.evidence["child_null_count"] == 1
        assert relation.evidence["child_empty_string_count"] == 1
        assert relation.evidence["child_whitespace_only_count"] == 1
        assert relation.evidence["child_missing_count"] == 3
        assert relation.evidence["child_row_count"] == 5
        assert relation.evidence["parent_row_count"] == 30
        assert relation.evidence["parent_key_is_unique"] is True
        assert relation.evidence["parent_duplicate_rows_count"] == 0
        assert relation.evidence["matched_row_count"] == 1
        assert relation.evidence["unmatched_row_count"] == 1
        assert relation.evidence["referential_integrity_ratio"] == 0.5
        assert relation.evidence["normalization_method"] == "exact_string"
        assert relation.evidence["verification_level"] == "moderate_inferred"
        assert "some_non_null_child_rows_do_not_match_the_parent_key" in relation.evidence["uncertainty_reasons"]

    def test_parent_with_more_than_ten_percent_blank_identifiers_is_not_a_parent_key(self):
        parent = pd.DataFrame({
            "customer_id": [f"C{i:03d}" for i in range(30)] + ["   "] * 5,
        })
        child = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)

        assert infer_relationships(tables, profiles.tables) == []

    def test_child_with_more_than_sixty_percent_blank_identifiers_is_not_inferred(self):
        parent = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)]})
        child = pd.DataFrame({"customer_id": [f"C{i:03d}" for i in range(30)] + [" "] * 70})
        tables = {"customers": parent, "orders": child}
        profiles = profile(tables)

        assert infer_relationships(tables, profiles.tables) == []


class TestErrorHandling:
    """Requirement 10: never crash on one bad candidate pair."""

    def test_empty_table_does_not_crash_inference(self):
        customers = make_customers(30)
        empty = pd.DataFrame({"a": []})
        tables = {"customers": customers, "empty_table": empty}
        result = profile(tables)
        # Should not raise.
        relationships = infer_relationships(tables, result.tables)
        assert isinstance(relationships, list)

    def test_all_missing_column_is_not_treated_as_a_parent_candidate(self):
        customers = pd.DataFrame({"id": ["NULL"] * 30, "name": [f"n{i}" for i in range(30)]})
        orders = pd.DataFrame({"customer_id": ["NULL"] * 30})
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)
        assert infer_relationships(tables, result.tables) == []


class TestIsParentCandidate:
    def test_accepts_a_genuine_unique_id_column(self):
        customers = make_customers(30)
        result = profile({"customers": customers})
        id_profile = next(c for c in result.tables[0].columns if c.name == "id")
        assert _is_parent_candidate(id_profile) is True

    def test_rejects_parent_column_with_any_duplicate_non_null_key(self):
        values = [f"C{i:04d}" for i in range(2_000)] + ["C0000"]
        result = profile({"customers": pd.DataFrame({"id": values})})
        id_profile = next(c for c in result.tables[0].columns if c.name == "id")
        assert _is_parent_candidate(id_profile) is False

    def test_rejects_a_low_cardinality_column(self):
        df = pd.DataFrame({"status": ["active", "inactive"] * 15})
        result = profile({"t": df})
        status_profile = next(c for c in result.tables[0].columns if c.name == "status")
        assert _is_parent_candidate(status_profile) is False


class TestComputeContainment:
    def test_perfect_overlap_is_containment_1(self):
        parent = pd.Series(["a", "b", "c"])
        child = pd.Series(["a", "b", "a", "c"])
        result = _compute_containment(parent, child)
        assert result.containment == 1.0
        assert result.orphan_count == 0

    def test_distinct_containment_is_not_row_weighted_and_orphans_are_row_counted(self):
        parent = pd.Series(["A", "B", "C"])
        child = pd.Series(["A"] * 90 + ["X"] * 10)
        result = _compute_containment(parent, child)
        assert result.containment == pytest.approx(0.5)
        assert result.matched_distinct_count == 1
        assert result.orphan_distinct_count == 1
        assert result.orphan_count == 10
        assert result.orphan_percentage == pytest.approx(10.0)

    def test_orphan_values_do_not_make_a_real_fk_candidate_disappear_at_parent_cardinality(self):
        customers = make_customers(25)
        valid_ids = list(customers["id"])[:16]
        child_values = [value for value in valid_ids for _ in range(5)] + [f"BAD{i:02d}" for i in range(15)]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(len(child_values))],
            "customer_id": child_values,
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)
        matches = [
            rel for rel in infer_relationships(tables, result.tables)
            if rel.child_table == "orders" and rel.child_column == "customer_id"
        ]
        assert len(matches) == 1
        rel = matches[0]
        assert rel.value_overlap == pytest.approx(16 / 31)
        assert rel.orphan_count == 15
        assert rel.evidence["unmatched_distinct_child_values"] == 15
        assert rel.evidence["matched_child_values"] == 16
        assert rel.evidence["parent_duplicate_key_count"] == 0

    def test_empty_child_after_filtering_missing_values_is_handled_safely(self):
        parent = pd.Series(["a", "b"])
        child = pd.Series(["NULL", "", "na"])
        result = _compute_containment(parent, child)
        assert result.containment == 0.0
        assert result.child_checked_count == 0
        assert result.orphan_count == 0  # not an orphan — there's nothing to check



class TestFullSourceParentValidation:
    def test_rare_duplicate_in_full_source_prevents_sampled_false_parent(self):
        customers = pd.DataFrame({
            "id": [f"C{i:03d}" for i in range(40)] + ["C000"],
            "name": [f"Customer {i}" for i in range(41)],
        })
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(40)],
            "customer_id": [f"C{i:03d}" for i in range(40)],
        })
        sampled_profile = profile({
            "customers": customers.iloc[1:].copy(),
            "orders": orders,
        })
        # The sampled profile sees 40 unique parent ids, but full source has
        # a duplicate. It must not infer a primary-key relationship from it.
        assert not any(
            rel.parent_table == "customers" and rel.child_column == "customer_id"
            for rel in infer_relationships(
                {"customers": customers, "orders": orders},
                sampled_profile.tables,
            )
        )

    def test_child_side_statistics_are_taken_from_full_source(self):
        customers = make_customers(100)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(100)],
            "customer_id": [customers["id"][i % 20] for i in range(100)],
        })
        orders.loc[90:, "customer_id"] = None
        source = {"customers": customers, "orders": orders}
        sampled_profile = profile({
            "customers": customers,
            "orders": orders.iloc[:80].copy(),
        })
        [rel] = [
            item for item in infer_relationships(source, sampled_profile.tables)
            if item.child_table == "orders" and item.child_column == "customer_id"
        ]
        assert rel.evidence["statistics_source"] == "full_source"
        assert rel.evidence["child_null_percentage"] == pytest.approx(10.0)
        assert rel.evidence["child_checked_count"] == 90
        assert rel.evidence["relationship_shape"] == "one_to_many"



    def test_exactly_unique_child_values_are_classified_one_to_one(self):
        customers = make_customers(30)
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(25)],
            "customer_id": list(customers["id"])[:25],
        })
        tables = {"customers": customers, "orders": orders}
        result = profile(tables)
        [rel] = [
            item for item in infer_relationships(tables, result.tables)
            if item.child_table == "orders" and item.child_column == "customer_id"
        ]
        assert rel.evidence["relationship_shape"] == "one_to_one"


class TestMixedIdentifierTypes:
    def test_digit_string_child_matches_integer_parent_without_numeric_coercion(self):
        customers = pd.DataFrame({"id": list(range(1, 31))})
        # Keep fewer than 80% numeric-looking values so the profiler
        # classifies this column as string, while retaining >50% overlap.
        child_ids = [str(value) for value in range(1, 21)]
        child_ids[0] = "001"  # not the same identifier as integer 1
        child_ids.extend(f"external-{value}" for value in range(10))
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(30)],
            "customer_id": child_ids,
        })
        tables = {"customers": customers, "orders": orders}
        profiles = profile(tables)

        matches = [
            item for item in infer_relationships(tables, profiles.tables)
            if item.child_table == "orders" and item.child_column == "customer_id"
        ]

        assert len(matches) == 1
        relationship = matches[0]
        assert relationship.evidence["parent_type"] == "integer"
        assert relationship.evidence["child_type"] == "string"
        assert relationship.evidence["score_terms"]["type_exactness"] == 0.6
        assert relationship.value_overlap == pytest.approx(19 / 30)
        assert relationship.orphan_count == 11
        # The API deliberately caps orphan examples to five deterministic values.
        assert relationship.orphan_examples == ["001", "external-0", "external-1", "external-2", "external-3"]


class TestErrorObservability:
    def test_skipped_candidate_errors_are_logged_and_valid_pairs_still_survive(
        self, monkeypatch, caplog
    ):
        import logging
        import app.relationships.inference as inference

        customers = make_customers(30)
        customers["broken_id"] = [f"B{i:03d}" for i in range(30)]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(40)],
            "customer_id": [customers["id"][i % 30] for i in range(40)],
        })
        tables = {"customers": customers, "orders": orders}
        profiles = profile(tables)

        original = inference._source_column_data

        def fail_one_column(sampled_profile, series, source_counts=None):
            if series.name == "broken_id":
                raise RuntimeError("synthetic column scan failure")
            return original(sampled_profile, series, source_counts)

        monkeypatch.setattr(inference, "_source_column_data", fail_one_column)
        with caplog.at_level(logging.ERROR, logger="datasage-profiler"):
            relationships = inference.infer_relationships(tables, profiles.tables)

        assert any(
            item.parent_table == "customers"
            and item.parent_column == "id"
            and item.child_table == "orders"
            and item.child_column == "customer_id"
            for item in relationships
        )
        assert "relationship parent candidate skipped" in caplog.text
        assert "relationship candidate pair skipped" in caplog.text
        assert "synthetic column scan failure" in caplog.text


    def test_identifier_values_with_leading_zeros_are_not_normalized_away(self):
        # Stringified membership must preserve identifier semantics:
        # "00123" and "123" are distinct values unless a future, explicit
        # normalization policy says otherwise.
        parent = pd.Series(["00123", "00456"])
        child = pd.Series(["123", "00456"])
        result = _compute_containment(parent, child)

        assert result.containment == pytest.approx(0.5)
        assert result.matched_distinct_count == 1
        assert result.orphan_distinct_count == 1
        assert result.orphan_examples == ["123"]

class TestSmallLookupRelationships:
    def test_exact_small_lookup_domain_is_reported_as_unconfirmed_candidate(self):
        statuses = pd.DataFrame({"status": ["open", "pending", "closed", "cancelled", "archived"]})
        values = ["open", "pending", "closed", "cancelled", "archived"]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(30)],
            "status": [values[i % len(values)] for i in range(30)],
        })
        tables = {"statuses": statuses, "orders": orders}
        result = profile(tables)

        matches = [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "statuses" and item.child_table == "orders"
            and item.parent_column == "status" and item.child_column == "status"
        ]

        assert len(matches) == 1
        assert matches[0].value_overlap == 1.0
        assert matches[0].confidence <= 0.64
        assert matches[0].evidence["verification_level"] == "weak_inferred"
        assert matches[0].evidence["small_lookup_candidate"] is True
        assert "small_lookup_key_requires_manual_confirmation" in matches[0].evidence["uncertainty_reasons"]

    def test_similar_column_name_with_unrelated_small_domain_is_rejected(self):
        statuses = pd.DataFrame({"status": ["open", "pending", "closed", "cancelled", "archived"]})
        values = ["new", "queued", "failed", "done", "unknown"]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(30)],
            "status": [values[i % len(values)] for i in range(30)],
        })
        tables = {"statuses": statuses, "orders": orders}
        result = profile(tables)

        assert not [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "statuses" and item.child_table == "orders"
        ]

    def test_partial_overlap_in_small_lookup_is_not_promoted(self):
        statuses = pd.DataFrame({"status": ["open", "pending", "closed", "cancelled", "archived"]})
        values = ["open", "pending", "closed", "cancelled", "archived"]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(30)],
            "status": [values[i % len(values)] if i < 24 else "unknown" for i in range(30)],
        })
        tables = {"statuses": statuses, "orders": orders}
        result = profile(tables)

        assert not [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "statuses" and item.child_table == "orders"
        ]

    def test_duplicate_small_parent_values_are_rejected(self):
        statuses = pd.DataFrame({"status": ["open", "pending", "closed", "closed", "archived"]})
        values = ["open", "pending", "closed", "archived"]
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(30)],
            "status": [values[i % len(values)] for i in range(30)],
        })
        tables = {"statuses": statuses, "orders": orders}
        result = profile(tables)

        assert not [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "statuses" and item.child_table == "orders"
        ]

class TestDateAndUuidRelationshipKeys:
    def test_date_dimension_keys_are_supported_with_exact_matching(self):
        dates = pd.date_range("2024-01-01", periods=30).strftime("%Y-%m-%d").tolist()
        calendar = pd.DataFrame({"date": dates})
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(60)],
            "date": [dates[i % len(dates)] for i in range(60)],
        })
        tables = {"calendar": calendar, "orders": orders}
        result = profile(tables)

        matches = [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "calendar" and item.child_table == "orders"
            and item.parent_column == "date" and item.child_column == "date"
        ]

        assert len(matches) == 1
        assert matches[0].value_overlap == 1.0
        assert matches[0].evidence["score_terms"]["type_exactness"] == 1.0
        assert matches[0].evidence["normalization_method"] == "exact_string"

    def test_uuid_string_identifiers_are_supported_without_numeric_coercion(self):
        import uuid

        user_ids = [str(uuid.UUID(int=index + 1)) for index in range(30)]
        users = pd.DataFrame({"user_id": user_ids})
        orders = pd.DataFrame({
            "order_id": [f"O{i:03d}" for i in range(60)],
            "user_id": [user_ids[i % len(user_ids)] for i in range(60)],
        })
        tables = {"users": users, "orders": orders}
        result = profile(tables)

        matches = [
            item for item in infer_relationships(tables, result.tables)
            if item.parent_table == "users" and item.child_table == "orders"
            and item.parent_column == "user_id" and item.child_column == "user_id"
        ]

        assert len(matches) == 1
        assert matches[0].value_overlap == 1.0
        assert matches[0].evidence["normalization_method"] == "exact_string"


class TestCompositeForeignKeyInference:
    def test_infers_ordered_composite_foreign_key_and_counts_orphan_rows(self):
        parent = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        })
        child = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)] + ["R9", None],
            "period_code": [f"P{i // 5}" for i in range(30)] + ["P9", "P0"],
        })
        tables = {"region_periods": parent, "sales": child}
        # The child has one novel region value, so per-component distinct-value
        # overlap is only 5/6 even though composite tuple containment is >90%.
        assert len(set(child["region_code"]) & set(parent["region_code"])) / len(set(child["region_code"])) < 0.9
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        composite = [
            relationship for relationship in relationships
            if relationship.evidence.get("relationship_type") == "composite_foreign_key"
        ]

        assert len(composite) == 1
        relationship = composite[0]
        assert relationship.parent_table == "region_periods"
        assert relationship.child_table == "sales"
        assert relationship.parent_columns == ("region_code", "period_code")
        assert relationship.child_columns == ("region_code", "period_code")
        assert relationship.evidence["parent_tuple_is_unique"] is True
        assert relationship.evidence["child_partial_null_tuple_rows"] == 1
        assert relationship.evidence["unmatched_child_rows"] == 1
        assert relationship.orphan_count == 1
        assert relationship.orphan_examples == ["R9 | P9"]
        assert relationship.value_overlap > 0.9

    def test_rejects_duplicate_composite_parent_tuples(self):
        parent = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        })
        parent.loc[29, ["region_code", "period_code"]] = ["R0", "P0"]
        # Repeated child tuples ensure neither side qualifies as a unique
        # composite parent after the duplicate is introduced above.
        child = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 10}" for i in range(30)],
        })
        tables = {"region_periods": parent, "sales": child}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)

        assert not [
            relationship for relationship in relationships
            if relationship.evidence.get("relationship_type") == "composite_foreign_key"
        ]

    def test_empty_and_whitespace_composite_components_are_partial_nulls(self):
        parent = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        })
        child = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)] + ["R9", None, "", "R1"],
            "period_code": [f"P{i // 5}" for i in range(30)] + ["P9", "P0", "P1", "   "],
        })
        tables = {"region_periods": parent, "sales": child}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        composite = [
            relationship for relationship in relationships
            if relationship.evidence.get("relationship_type") == "composite_foreign_key"
            and relationship.parent_table == "region_periods"
            and relationship.child_table == "sales"
        ]

        assert len(composite) == 1
        relationship = composite[0]
        assert relationship.evidence["child_complete_tuple_rows"] == 31
        assert relationship.evidence["child_partial_null_tuple_rows"] == 3
        assert relationship.evidence["unmatched_child_rows"] == 1
        assert relationship.orphan_examples == ["R9 | P9"]

    def test_marks_competing_composite_parent_tables_as_ambiguous(self):
        parent_values = {
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        }
        first_parent = pd.DataFrame(parent_values)
        second_parent = pd.DataFrame(parent_values)
        child = pd.DataFrame({
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        })
        tables = {
            "region_periods": first_parent,
            "region_periods_backup": second_parent,
            "sales": child,
        }
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        candidates = [
            relationship for relationship in relationships
            if relationship.evidence.get("relationship_type") == "composite_foreign_key"
            and relationship.child_table == "sales"
        ]

        assert {item.parent_table for item in candidates} == {
            "region_periods", "region_periods_backup"
        }
        assert all(
            item.evidence["verification_level"] == "ambiguous_inferred"
            and item.evidence["ambiguous_parent_mapping"] is True
            and len(item.evidence["competing_parent_mappings"]) == 2
            and len(item.evidence["other_candidate_parents"]) == 1
            and "multiple_parent_composite_mappings_match_same_child_columns"
            in item.evidence["uncertainty_reasons"]
            for item in candidates
        )

    def test_preserves_leading_zeroes_in_composite_tuple_matching(self):
        parent = pd.DataFrame({
            "region_code": [f"{i % 5:03d}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        })
        child = pd.DataFrame({
            "region_code": [f"{i % 5:03d}" for i in range(30)] + ["1"],
            "period_code": [f"P{i // 5}" for i in range(30)] + ["P0"],
        })
        tables = {"region_periods": parent, "sales": child}
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        composite = [
            relationship for relationship in relationships
            if relationship.evidence.get("relationship_type") == "composite_foreign_key"
            and relationship.parent_table == "region_periods"
            and relationship.child_table == "sales"
        ]

        assert len(composite) == 1
        assert composite[0].orphan_count == 1
        assert composite[0].orphan_examples == ["1 | P0"]
        assert composite[0].evidence["tuple_containment"] < 1.0

    def test_marks_reciprocal_composite_relationships_as_directionally_ambiguous(self):
        shared_values = {
            "region_code": [f"R{i % 5}" for i in range(30)],
            "period_code": [f"P{i // 5}" for i in range(30)],
        }
        tables = {
            "source_a": pd.DataFrame(shared_values),
            "source_b": pd.DataFrame(shared_values),
        }
        result = profile(tables)

        relationships = infer_relationships(tables, result.tables)
        reciprocal = [
            item for item in relationships
            if item.evidence.get("relationship_type") == "composite_foreign_key"
        ]

        assert {
            (item.parent_table, item.child_table) for item in reciprocal
        } == {("source_a", "source_b"), ("source_b", "source_a")}
        assert all(
            item.evidence["reciprocal_candidate"] is True
            and item.evidence["verification_level"] == "ambiguous_inferred"
            and "reciprocal_composite_relationship_candidates"
            in item.evidence["uncertainty_reasons"]
            for item in reciprocal
        )

