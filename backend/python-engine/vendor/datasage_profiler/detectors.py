"""Phase 1 quality detectors.

The detectors intentionally report findings, not a quality score.  Scoring
and relationship analysis are explicitly outside Phase 1.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Sequence

import pandas as pd

from .config import ProfilerConfig
from .contracts import Detector, DetectorContext
from .models import ColumnProfile, Issue
from .utils import (
    compact_key,
    date_format,
    is_missing,
    levenshtein_distance,
    name_matches,
    normalized_key,
    parse_date,
    parse_number,
    stable_issue_id,
)


def _safe_value(value: Any) -> Any:
    if value is None:
        return None
    text = str(value)
    return text if len(text) <= 200 else text[:197] + "..."


def _issue(
    *,
    issue_type: str,
    severity: str,
    table: str,
    column: Optional[str],
    description: str,
    detector: str,
    row_reference: Optional[Dict[str, Any]] = None,
    observed_value: Any = None,
    confidence: Optional[float] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Issue:
    payload = {
        "issue_type": issue_type,
        "severity": severity,
        "table": table,
        "column": column,
        "row_reference": row_reference,
        "observed_value": _safe_value(observed_value),
        "description": description,
        "detector": detector,
        "confidence": confidence,
        "details": details or {},
    }
    return Issue(issue_id=stable_issue_id(payload), **payload)


def _profile_for(context: DetectorContext, name: str) -> ColumnProfile:
    return next(column for column in context.columns if column.name == name)


def _values_with_rows(series: pd.Series, config: ProfilerConfig) -> Iterable[tuple[int, Any]]:
    for row_index, value in series.items():
        if not is_missing(value, config.missing_tokens):
            yield int(row_index), value


def _value_shape(value: Any) -> str:
    """Return a format-only shape used as a weak identifier stability signal.

    This deliberately ignores the actual prefix, suffix, and values.  It is
    only used to distinguish stable identifier-like columns from free-form
    text; uniqueness and column semantics remain the stronger signals.
    """

    text = str(value)
    text = re.sub(r"[A-Za-z]+", "A", text)
    text = re.sub(r"\d+", "9", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _is_identifier_like_name(name: str, config: ProfilerConfig) -> bool:
    """Identify names whose values are usually identifiers, not categories."""

    return name_matches(
        name,
        (
            "id",
            "key",
            "uuid",
            "guid",
            "email",
            "sku",
            "identifier",
        ),
    ) or name_matches(name, config.candidate_key_patterns)


def _boolean_representation(value: Any) -> Optional[str]:
    normalized = str(value).strip().casefold()
    if normalized in {"true", "false"}:
        return "true_false"
    if normalized in {"yes", "no"}:
        return "yes_no"
    if normalized in {"0", "1"}:
        return "zero_one"
    return None


def _candidate_key_signal(
    series: pd.Series,
    profile: ColumnProfile,
    config: ProfilerConfig,
) -> Optional[Dict[str, float]]:
    """Return candidate-key evidence when a column is eligible for duplicate checks.

    A name match is only a semantic prior.  A column must also be mostly
    populated, nearly unique in this snapshot, and structurally stable.  The
    last signal is intentionally soft: it catches values such as ``ABC-001``
    and UUID/email-like formats without requiring fixture-specific prefixes.
    """

    if not _is_identifier_like_name(profile.name, config):
        return None
    if profile.non_null_count < config.candidate_key_min_non_null:
        return None
    missing_ratio = 1 - (profile.non_null_count / max(len(series), 1))
    if missing_ratio > config.candidate_key_max_missing_ratio:
        return None
    uniqueness_ratio = profile.unique_count / max(profile.non_null_count, 1)
    if uniqueness_ratio < config.candidate_key_min_uniqueness_ratio:
        return None

    shapes = [
        _value_shape(value)
        for value in series.tolist()
        if not is_missing(value, config.missing_tokens)
    ]
    stability_ratio = 0.0
    if shapes:
        stability_ratio = Counter(shapes).most_common(1)[0][1] / len(shapes)
    if stability_ratio < config.candidate_key_min_stability_ratio:
        return None
    return {
        "uniqueness_ratio": round(uniqueness_ratio, 6),
        "non_null_ratio": round(1 - missing_ratio, 6),
        "stability_ratio": round(stability_ratio, 6),
    }


class StructuralColumnDetector:
    """Detect empty, constant and exactly duplicated columns."""

    name = "structural_column_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        frame = context.frame
        findings: List[Issue] = []
        candidate_groups: Dict[tuple, List[str]] = defaultdict(list)

        original_headers = frame.attrs.get("original_headers", [])
        for position in frame.attrs.get("empty_header_positions", []):
            if position >= len(frame.columns):
                continue
            column_name = str(frame.columns[position])
            findings.append(
                _issue(
                    issue_type="empty_column_name",
                    severity="warning",
                    table=context.table,
                    column=column_name,
                    description=f"Column at position {position + 1} has an empty or whitespace-only header.",
                    detector=self.name,
                    confidence=1.0,
                    details={
                        "column_position": position,
                        "original_header": original_headers[position] if position < len(original_headers) else "",
                    },
                )
            )

        for duplicate in frame.attrs.get("duplicate_headers", []):
            positions = duplicate.get("positions", [])
            if len(positions) < 2:
                continue
            first_position = positions[0]
            for position in positions[1:]:
                if position >= len(frame.columns) or first_position >= len(frame.columns):
                    continue
                findings.append(
                    _issue(
                        issue_type="duplicate_column_name",
                        severity="warning",
                        table=context.table,
                        column=str(frame.columns[position]),
                        description=f"CSV header '{duplicate.get('name', '')}' appears more than once.",
                        detector=self.name,
                        confidence=1.0,
                        details={
                            "original_header": duplicate.get("name", ""),
                            "duplicate_of": str(frame.columns[first_position]),
                            "column_position": position,
                            "first_column_position": first_position,
                        },
                    )
                )

        for column in frame.columns:
            name = str(column)
            series = frame[column]
            profile = _profile_for(context, name)

            if len(frame) > 0 and profile.non_null_count == 0:
                findings.append(
                    _issue(
                        issue_type="empty_column",
                        severity="warning",
                        table=context.table,
                        column=name,
                        description=f"Column '{name}' contains no non-missing values.",
                        detector=self.name,
                        confidence=1.0,
                        details={
                            "row_count": int(len(frame)),
                            "null_count": profile.null_count,
                            "empty_string_count": profile.empty_string_count,
                            "whitespace_only_count": profile.whitespace_only_count,
                        },
                    )
                )
                continue

            if profile.non_null_count > 0 and profile.unique_count == 1:
                observed_value = next(
                    (
                        value for value in series
                        if not is_missing(value, context.config.missing_tokens)
                        and not (isinstance(value, str) and (value == "" or value.strip() == ""))
                    ),
                    None,
                )
                findings.append(
                    _issue(
                        issue_type="constant_column",
                        severity="warning",
                        table=context.table,
                        column=name,
                        description=f"Column '{name}' contains only one distinct non-missing value.",
                        detector=self.name,
                        observed_value=observed_value,
                        confidence=1.0,
                        details={
                            "distinct_count": profile.unique_count,
                            "non_missing_count": profile.non_null_count,
                        },
                    )
                )
                continue

            if profile.unique_count < 2:
                continue

            # Identical columns must share these full-source statistics. Use
            # them as a cheap prefilter so hashing is only performed when at
            # least two columns could plausibly be duplicates.
            signature = (
                profile.non_null_count,
                profile.unique_count,
                profile.null_count,
                profile.empty_string_count,
                profile.whitespace_only_count,
            )
            candidate_groups[signature].append(name)

        for candidate_columns in candidate_groups.values():
            if len(candidate_columns) < 2:
                continue
            hash_groups: Dict[str, List[str]] = defaultdict(list)
            for name in candidate_columns:
                series = frame[name]
                try:
                    hashed = pd.util.hash_pandas_object(series, index=False)
                except (TypeError, ValueError):
                    # JSON-like columns may contain unhashable nested values.
                    # repr is only a candidate hash; Series.equals verifies exact
                    # equality before any duplicate-column finding is emitted.
                    hashed = pd.util.hash_pandas_object(series.map(repr), index=False)
                digest = hashlib.blake2b(
                    hashed.to_numpy().tobytes(), digest_size=16
                ).hexdigest()

                representatives = hash_groups[digest]
                duplicate_of = next(
                    (candidate for candidate in representatives
                     if frame[candidate].equals(series)),
                    None,
                )
                if duplicate_of is None:
                    representatives.append(name)
                    continue

                findings.append(
                    _issue(
                        issue_type="duplicate_column",
                        severity="warning",
                        table=context.table,
                        column=name,
                        description=(
                            f"Column '{name}' contains exactly the same values as "
                            f"'{duplicate_of}'."
                        ),
                        detector=self.name,
                        confidence=1.0,
                        details={
                            "duplicate_of": duplicate_of,
                            "row_count": int(len(frame)),
                            "comparison": "exact_series_equality_after_hash_prefilter",
                        },
                    )
                )

        return findings


class DuplicateDetector:
    name = "duplicate_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        frame = context.frame
        config = context.config
        findings: List[Issue] = []
        if len(frame.columns):
            duplicate_mask = frame.duplicated(keep=False)
            groups: Dict[tuple, List[int]] = defaultdict(list)
            for row_index in frame.index[duplicate_mask]:
                row = frame.loc[row_index]
                key = tuple(str(value) for value in row.tolist())
                groups[key].append(int(row_index))
            for row_indices in sorted(groups.values(), key=lambda rows: rows[0]):
                if len(row_indices) < 2:
                    continue
                findings.append(
                    _issue(
                        issue_type="duplicate_full_record",
                        severity="warning",
                        table=context.table,
                        column=None,
                        row_reference={"row_indices": row_indices},
                        observed_value="identical full records",
                        description=f"{len(row_indices)} identical full records were found.",
                        detector=self.name,
                        confidence=1.0,
                        details={"duplicate_count": len(row_indices)},
                    )
                )

        for column in frame.columns:
            column_name = str(column)
            profile = _profile_for(context, column_name)
            candidate_signal = _candidate_key_signal(frame[column], profile, config)
            if candidate_signal is None:
                continue
            groups = defaultdict(list)
            for row_index, value in _values_with_rows(frame[column], config):
                groups[normalized_key(value)].append(int(row_index))
            for key, row_indices in sorted(groups.items()):
                if not key or len(row_indices) < 2:
                    continue
                observed = frame.loc[row_indices[0], column]
                findings.append(
                    _issue(
                        issue_type="duplicate_candidate_key",
                        severity="warning",
                        table=context.table,
                        column=column_name,
                        row_reference={"row_indices": row_indices},
                        observed_value=observed,
                        description=(
                            f"Candidate-key column '{column_name}' repeats the value "
                            f"{len(row_indices)} times."
                        ),
                        detector=self.name,
                        confidence=0.9,
                        details={
                            "duplicate_count": len(row_indices),
                            "candidate_key_evidence": candidate_signal,
                        },
                    )
                )
        return findings


class TypeQualityDetector:
    name = "type_quality_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        findings: List[Issue] = []
        config = context.config
        for column in context.frame.columns:
            name = str(column)
            series = context.frame[column]
            values = list(_values_with_rows(series, config))
            if not values:
                continue
            profile = _profile_for(context, name)
            numeric_hint = name_matches(name, config.numeric_name_patterns)
            date_hint = name_matches(name, config.date_name_patterns)
            # Dataset profiling has already inferred this column's type.
            # Re-running infer_type here scans and reparses every cell again.
            inferred = profile.inferred_type
            numeric_parsed = [(row, value, parse_number(value)) for row, value in values]
            numeric_values = [(row, value) for row, value, number in numeric_parsed if number is not None]
            # Date parsing is cached and each date-like cell is evaluated once
            # in this detector; reuse the parsed result for both invalid-date
            # findings and format consistency checks.
            date_parsed = (
                [(row, value, parse_date(value)) for row, value in values]
                if date_hint or inferred == "date"
                else []
            )
            date_values = [(row, value) for row, value, parsed in date_parsed if parsed is not None]
            if (numeric_hint or inferred in {"integer", "float"}) and len(numeric_values) >= 3:
                invalid = [(row, value) for row, value, number in numeric_parsed if number is None]
                for row, value in invalid:
                    findings.append(
                        _issue(
                            issue_type="invalid_numeric",
                            severity="error",
                            table=context.table,
                            column=name,
                            row_reference={"row_index": row},
                            observed_value=value,
                            description=f"Value in numeric-like column '{name}' is not numeric.",
                            detector=self.name,
                            confidence=0.95 if numeric_hint else 0.85,
                        )
                    )
            if (
                numeric_values
                and len(numeric_values) < len(values)
                and not numeric_hint
                and inferred != "boolean"
            ):
                findings.append(
                    _issue(
                        issue_type="mixed_type",
                        severity="warning",
                        table=context.table,
                        column=name,
                        row_reference=None,
                        observed_value={"numeric_values": len(numeric_values), "total_values": len(values)},
                        description=f"Column '{name}' contains numeric and non-numeric value forms.",
                        detector=self.name,
                        confidence=0.75,
                    )
                )
            boolean_families: Dict[str, List[int]] = defaultdict(list)
            for row, value in values:
                family = _boolean_representation(value)
                if family is not None:
                    boolean_families[family].append(row)
            if len(boolean_families) > 1 and inferred == "boolean":
                dominant_family = max(
                    boolean_families,
                    key=lambda family: (len(boolean_families[family]), family),
                )
                minority_rows = sorted(
                    row
                    for family, rows in boolean_families.items()
                    if family != dominant_family
                    for row in rows
                )
                findings.append(
                    _issue(
                        issue_type="mixed_type",
                        severity="warning",
                        table=context.table,
                        column=name,
                        row_reference={"row_indices": minority_rows},
                        observed_value={
                            "representations": {
                                family: len(rows)
                                for family, rows in sorted(boolean_families.items())
                            }
                        },
                        description=(
                            f"Boolean-like column '{name}' mixes representation "
                            "families."
                        ),
                        detector=self.name,
                        confidence=0.9,
                        details={
                            "dominant_representation": dominant_family,
                            "representation_counts": {
                                family: len(rows)
                                for family, rows in sorted(boolean_families.items())
                            },
                        },
                    )
                )
            if date_hint or inferred == "date":
                invalid_dates = [(row, value) for row, value, parsed in date_parsed if parsed is None]
                for row, value in invalid_dates:
                    findings.append(
                        _issue(
                            issue_type="invalid_date",
                            severity="error",
                            table=context.table,
                            column=name,
                            row_reference={"row_index": row},
                            observed_value=value,
                            description=f"Value in date-like column '{name}' is not a valid date.",
                            detector=self.name,
                            confidence=0.95 if date_hint else 0.85,
                        )
                    )
                formats = Counter()
                for _, value in date_values:
                    detected_format = date_format(value)
                    if detected_format:
                        formats[detected_format] += 1
                if len(formats) > 1:
                    findings.append(
                        _issue(
                            issue_type="inconsistent_date_format",
                            severity="warning",
                            table=context.table,
                            column=name,
                            row_reference=None,
                            observed_value=dict(sorted(formats.items())),
                            description=f"Date-like column '{name}' uses more than one date format.",
                            detector=self.name,
                            confidence=0.9,
                            details={"formats": dict(sorted(formats.items()))},
                        )
                    )
        return findings


class StringQualityDetector:
    name = "string_quality_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        findings: List[Issue] = []
        config = context.config
        missing_tokens = frozenset(token.casefold() for token in config.missing_tokens)
        for column in context.frame.columns:
            name = str(column)
            series = context.frame[column]
            string_values = series.astype("string")
            stripped = string_values.str.strip()
            normalized_for_missing = stripped.str.casefold()
            missing_mask = (
                series.isna() | normalized_for_missing.isin(missing_tokens)
            ).fillna(False)
            empty_mask = (string_values.eq("") & string_values.notna()).fillna(False)
            whitespace_mask = (
                string_values.notna() & ~empty_mask & stripped.eq("")
            ).fillna(False)
            non_missing_mask = ~missing_mask

            empty_rows = [int(row) for row in series.index[empty_mask]]
            whitespace_only_rows = [
                int(row) for row in series.index[whitespace_mask]
            ]

            # Vectorize common string checks and only materialize row-level
            # findings for actual violations.
            leading_trailing_mask = (
                non_missing_mask & string_values.ne(stripped)
            ).fillna(False)
            replacement_mask = string_values.str.contains(
                "\ufffd", regex=False, na=False
            )
            control_mask = string_values.str.contains(
                r"[\x00-\x08\x0b\x0c\x0e-\x1f]", regex=True, na=False
            )
            encoding_mask = (
                non_missing_mask & (replacement_mask | control_mask)
            ).fillna(False)

            edge_mask = leading_trailing_mask | encoding_mask
            edge_rows = series[edge_mask]
            leading_flags = leading_trailing_mask[edge_mask].tolist()
            encoding_flags = encoding_mask[edge_mask].tolist()
            for (row, value), has_whitespace, has_encoding in zip(
                edge_rows.items(), leading_flags, encoding_flags
            ):
                row_index = int(row)
                if has_whitespace:
                    findings.append(
                        _issue(
                            issue_type="leading_trailing_whitespace",
                            severity="warning",
                            table=context.table,
                            column=name,
                            row_reference={"row_index": row_index},
                            observed_value=value,
                            description=f"Value in '{name}' has leading or trailing whitespace.",
                            detector=self.name,
                            confidence=1.0,
                        )
                    )
                if has_encoding:
                    findings.append(
                        _issue(
                            issue_type="encoding_edge_case",
                            severity="warning",
                            table=context.table,
                            column=name,
                            row_reference={"row_index": row_index},
                            observed_value=value,
                            description=f"Value in '{name}' contains a replacement or control character.",
                            detector=self.name,
                            confidence=0.95,
                        )
                    )

            if empty_rows:
                findings.append(
                    _issue(
                        issue_type="empty_string",
                        severity="warning",
                        table=context.table,
                        column=name,
                        row_reference={"row_indices": empty_rows},
                        observed_value="",
                        description=f"Column '{name}' contains {len(empty_rows)} empty strings.",
                        detector=self.name,
                        confidence=1.0,
                        details={"count": len(empty_rows)},
                    )
                )

            if whitespace_only_rows:
                findings.append(
                    _issue(
                        issue_type="whitespace_only",
                        severity="warning",
                        table=context.table,
                        column=name,
                        row_reference={"row_indices": whitespace_only_rows},
                        observed_value=" ",
                        description=(
                            f"Column '{name}' contains {len(whitespace_only_rows)} values "
                            "that contain whitespace only; these are not empty CSV fields."
                        ),
                        detector=self.name,
                        confidence=1.0,
                        details={"count": len(whitespace_only_rows)},
                    )
                )

            non_missing_values = string_values[non_missing_mask]
            original_unique_count = int(non_missing_values.nunique(dropna=False))
            normalized = (
                non_missing_values.str.strip()
                .str.replace(r"\s+", " ", regex=True)
                .str.casefold()
            )
            normalized_unique_count = int(normalized.nunique(dropna=False))

            # High-cardinality columns with no normalization collisions need
            # no Python dictionary of every value. Only group rows when two
            # distinct originals collapse to the same normalized key.
            if normalized_unique_count < original_unique_count:
                pairs = pd.DataFrame({
                    "normalized": normalized.to_numpy(),
                    "original": non_missing_values.to_numpy(),
                    "row": series.index[non_missing_mask].to_numpy(),
                })
                unique_pairs = pairs[["normalized", "original"]].drop_duplicates()
                variant_counts = unique_pairs.groupby(
                    "normalized", sort=True
                )["original"].size()
                collision_keys = variant_counts[variant_counts > 1].index

                for normalized_value in collision_keys:
                    group = pairs[pairs["normalized"] == normalized_value]
                    variants = sorted(group["original"].astype(str).unique().tolist())
                    if normalized_value and len(variants) > 1:
                        row_indices = sorted(int(row) for row in group["row"].tolist())
                        findings.append(
                            _issue(
                                issue_type="casing_inconsistency",
                                severity="warning",
                                table=context.table,
                                column=name,
                                row_reference={"row_indices": row_indices},
                                observed_value=variants,
                                description=f"Equivalent values in '{name}' use inconsistent casing or spacing.",
                                detector=self.name,
                                confidence=0.9,
                                details={
                                    "normalized_value": normalized_value,
                                    "variants": variants,
                                },
                            )
                        )
        return findings

class RequiredFieldDetector:
    name = "required_field_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        findings: List[Issue] = []
        config = context.config
        explicit = {name.casefold() for name in config.required_columns}
        for column in context.frame.columns:
            name = str(column)
            if name.casefold() not in explicit and not name_matches(name, config.required_name_patterns):
                continue
            missing_rows = [
                int(row) for row, value in context.frame[name].items()
                if is_missing(value, config.missing_tokens)
            ]
            if not missing_rows:
                continue
            source = "explicit configuration" if name.casefold() in explicit else "required-name heuristic"
            findings.append(
                _issue(
                    issue_type="required_field_missing",
                    severity="error",
                    table=context.table,
                    column=name,
                    row_reference={"row_indices": missing_rows},
                    observed_value=None,
                    description=(
                        f"Required-like column '{name}' has {len(missing_rows)} missing values; "
                        f"classified using {source}."
                    ),
                    detector=self.name,
                    confidence=1.0 if name.casefold() in explicit else 0.7,
                    details={
                        "heuristic": (
                            "Configured required_columns are always required; otherwise "
                            "column names matching common identifier/business-field patterns "
                            "are treated as required-like."
                        ),
                        "classification_source": source,
                    },
                )
            )
        return findings


class NumericOutlierDetector:
    name = "numeric_outlier_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        findings: List[Issue] = []
        config = context.config
        for column in context.frame.columns:
            name = str(column)
            profile = _profile_for(context, name)
            if profile.inferred_type not in {"integer", "float"}:
                continue
            values = [(row, parse_number(value)) for row, value in context.frame[name].items()]
            numeric = [(row, value) for row, value in values if value is not None]
            if len(numeric) < config.outlier_min_non_null:
                continue
            numeric_series = pd.Series([value for _, value in numeric], dtype="float64")
            q1 = float(numeric_series.quantile(0.25))
            q3 = float(numeric_series.quantile(0.75))
            iqr = q3 - q1
            if iqr == 0:
                continue
            lower = q1 - config.outlier_iqr_multiplier * iqr
            upper = q3 + config.outlier_iqr_multiplier * iqr
            for row, value in numeric:
                if value < lower or value > upper:
                    findings.append(
                        _issue(
                            issue_type="numeric_outlier",
                            severity="warning",
                            table=context.table,
                            column=name,
                            row_reference={"row_index": row},
                            observed_value=value,
                            description=(
                                f"Numeric value {value:g} in '{name}' is outside the "
                                f"Tukey IQR bounds [{lower:g}, {upper:g}]."
                            ),
                            detector=self.name,
                            confidence=0.85,
                            details={
                                "algorithm": "Tukey IQR",
                                "iqr_multiplier": config.outlier_iqr_multiplier,
                                "q1": q1,
                                "q3": q3,
                                "lower_bound": lower,
                                "upper_bound": upper,
                            },
                        )
                    )
        return findings


class ValueConsistencyDetector:
    name = "value_consistency_detector"

    def detect(self, context: DetectorContext) -> List[Issue]:
        findings: List[Issue] = []
        config = context.config
        for column in context.frame.columns:
            name = str(column)
            profile = _profile_for(context, name)
            if profile.inferred_type not in {"string", "boolean"}:
                continue
            # Identifier values often differ by one digit or character while
            # legitimately repeating across child rows.  They are not
            # categorical vocabularies, even when their cardinality is low.
            # Relationship/orphan detection remains out of scope.
            if _is_identifier_like_name(name, config):
                continue
            values = [(row, str(value)) for row, value in _values_with_rows(context.frame[name], config)]
            if not values or profile.unique_count / max(profile.non_null_count, 1) > config.value_consistency_max_cardinality_ratio:
                continue
            counts = Counter(value for _, value in values)
            dominant = [
                value for value, count in counts.items()
                if (
                    count >= config.value_consistency_min_dominant_count
                    and count / len(values) >= 0.5
                )
            ]
            variants = [value for value, count in counts.items() if count < config.value_consistency_min_dominant_count]
            for variant in sorted(variants):
                best: Optional[str] = None
                best_score = 0.0
                for candidate in dominant:
                    if normalized_key(candidate) == normalized_key(variant):
                        continue
                    left, right = compact_key(candidate), compact_key(variant)
                    if not left or not right:
                        continue
                    distance = levenshtein_distance(left, right)
                    score = difflib.SequenceMatcher(None, left, right).ratio()
                    if distance <= config.value_consistency_max_edit_distance or score >= config.value_consistency_min_similarity:
                        if score > best_score:
                            best, best_score = candidate, score
                if best is None:
                    continue
                rows = [row for row, value in values if value == variant]
                findings.append(
                    _issue(
                        issue_type="inconsistent_categorical_value",
                        severity="warning",
                        table=context.table,
                        column=name,
                        row_reference={"row_indices": rows},
                        observed_value=variant,
                        description=(
                            f"Categorical value '{variant}' in '{name}' is a likely variant "
                            f"of common value '{best}'."
                        ),
                        detector=self.name,
                        confidence=round(min(0.99, 0.7 + best_score * 0.29), 6),
                        details={
                            "dominant_value": best,
                            "dominant_count": counts[best],
                            "variant_count": counts[variant],
                            "similarity": round(best_score, 6),
                            "heuristic": (
                                "Only low-cardinality columns are checked; a rare value must "
                                "be very close to a repeated value."
                            ),
                        },
                    )
                )
        return findings


DEFAULT_DETECTORS: Sequence[Detector] = (
    StructuralColumnDetector(),
    DuplicateDetector(),
    TypeQualityDetector(),
    StringQualityDetector(),
    RequiredFieldDetector(),
    NumericOutlierDetector(),
    ValueConsistencyDetector(),
)