# Relationship accuracy and real-dataset benchmarking

## Checked-in regression fixtures

The CI workflow evaluates relationship inference against the checked-in
fixtures/ground_truth/ground_truth.json manifest for:

- fixtures/data/v1_clean
- fixtures/data/v2_dirty
- fixtures/data/v3_schema_drift
- fixtures/data/v4_composite

The report contains exact-set true positives, false positives, false
negatives, precision, recall and F1 for single-column foreign-key edges,
ordered composite foreign-key mappings and verified many-to-many bridge
paths. The `v4_composite` fixture checks a two-column key whose components
are individually non-unique, one orphan tuple, a partial-null tuple and
leading-zero preservation. Composite false-positive rate is left undefined
because an exhaustive ordered 2–3-column negative-class universe has not
been declared. The fixtures are synthetic regression tests, not a claim of
real-world accuracy.

Run one fixture locally from the repository root:

    python evaluation/relationship_accuracy.py
    python evaluation/relationship_accuracy.py --dataset-dir fixtures/data/v2_dirty
    python evaluation/relationship_accuracy.py --dataset-dir fixtures/data/v3_schema_drift

## Olist performance benchmark

The official [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
is a real multi-table dataset published on Kaggle. Its listed licence is
CC BY-NC-SA 4.0. Download it from the official Kaggle page and retain the
required attribution/licence conditions. Do not commit or redistribute the
raw CSVs in this repository.

Place the extracted CSVs in a local, git-ignored directory such as
data/raw/olist/. Then run the benchmark from the repository root:

    python evaluation/relationship_benchmark.py --dataset-dir data/raw/olist --repeat 3 --warmup 1 --output evaluation/results/olist_benchmark.json

For a separate peak Python-traced memory measurement:

    python evaluation/memory_benchmark.py --repo-root . --dataset-dir data/raw/olist --output evaluation/results/olist_memory.json

These scripts load one CSV per table. The benchmark reports CSV parsing,
profiling and relationship-inference timings, relationship candidates and
Python-traced memory. The memory figure is not process RSS and may not include
all native Pandas/NumPy buffers.

**Important:** Olist does not ship with a ground-truth foreign-key label
manifest in this repository. Do not treat inferred relationships as labels
or report precision/recall for Olist until a reviewed expected-relationship
manifest has been created. Performance measurements can be run without such
labels; accuracy claims cannot.

## Metric semantics

- Strict primary-key candidates require a supported identifier type, at least
  20 distinct values, exact uniqueness and zero null/empty/whitespace values.
  Nullable but otherwise unique columns are reported separately as reference-key
  candidates; duplicate and low-evidence columns include explicit rejection
  reasons. Candidate confidence is a heuristic score, not a probability.
- Distinct-value containment is the proportion of distinct non-missing child
  identifiers that match a unique parent key.
- Orphan rows are counted by child row; distinct orphan values are reported
  separately.
- Null tokens, empty strings and whitespace-only values are excluded from the
  orphan denominator and reported separately in evidence.
- Leading zeros are preserved. No numeric coercion is used for identifier
  membership.
- Ordered composite mappings require 2–3 columns, complete unique parent tuples and exact child tuple containment. Partial-null child tuples are excluded from containment and reported separately. If multiple parent mappings or reciprocal parent/child directions fit the same child columns, candidates are marked `ambiguous_inferred` and excluded from referential-integrity scoring until reviewed.
- In Fast Preview, value membership and key uniqueness are computed from the
  full source columns, while inferred data types and ordinary column statistics
  still come from the sampled profile. Use Full Analysis when type inference
  must also be based on every row.
- Whitespace trimming and case-folding are considered only when exact matching
  is incomplete and the parent key remains unique after normalization. The
  selected normalization method and confidence penalty are retained in the
  evidence.
- Many-to-many paths are reported only through two high-containment
  one-to-many edges sharing a bridge table, with sufficient complete rows,
  unique composite bridge pairs and bidirectional distinct mappings.
- The default parent-key threshold is 20 distinct values. A small lookup
  exception is limited to 3–19 distinct parent values, at least 20 non-missing
  child rows, exact type compatibility, very high name similarity and 100%
  exact containment. Such candidates are capped as weak and excluded from
  referential-integrity scoring until a user confirms them.
- Confidence remains a heuristic score, not a calibrated probability.

## Metric interpretation

The foreign-key CLI report also includes false-negative rate and, when the
candidate universe is supplied, false-positive rate and accuracy. For this
fixture evaluator the explicit negative-class universe is every directed
cross-table column pair in the supplied CSV dataset. This is meaningful only
when the ground-truth manifest is exhaustive for that dataset. The report
names this denominator explicitly; do not compare its false-positive rate
with a benchmark that uses a different candidate universe. If a caller uses
the metrics helper without a candidate universe, false-positive rate, true
negatives and accuracy are returned as null rather than inferred from an
arbitrary denominator. Many-to-many metrics currently report exact-set
precision, recall, F1, false positives and false negatives; a separate
many-to-many candidate universe has not been defined.


## Composite foreign-key inference

The relationship engine now evaluates bounded composite-key candidates in
addition to its existing single-column inference. A candidate composite
parent key must:

- contain 2 or 3 ordered columns;
- have at least 20 source rows;
- be fully populated on every parent row;
- be unique as a tuple across the full parent table;
- use compatible inferred types for each paired child component;
- have a child mapping supported by column-name similarity; and
- achieve at least 90% distinct child-tuple containment.

Child rows with one or more missing components are excluded from tuple
containment and counted separately as partial-null tuples. Orphan counts are
row-weighted among complete child tuples. Matching uses exact string
representations; leading zeros are preserved and no trimming or case-folding
is silently applied.

The search is deliberately bounded: at most three key columns, eight child
column alternatives per parent component, and 500 candidate mappings per
parent/child table pair. These limits prevent unbounded combinatorial search;
they can cause a valid mapping to be missed in unusually wide schemas and
are included in the evidence.

Composite mappings are stored as ordered parent/child column-ID arrays in
the relationship record. Existing singular column-ID fields remain populated
with the first component for backward compatibility. The API and relationship
inspector expose the complete ordered mapping.

The confidence value remains a heuristic ranking score, not a probability.
The composite inference thresholds are initial conservative rules and must
be evaluated against reviewed real-world ground truth before making broad
accuracy claims. Composite candidates remain advisory; confirming a
relationship does not create a database constraint.

## Multi-scale synthetic benchmarks

`evaluation/relationship_scalability.py` generates deterministic related CSV pairs for small (1,000 rows), medium (5,000), large (20,000) and wide (1,000 rows with 40 decoy columns per table) cases. Each case includes an ordered two-column parent key, one-percent orphan tuples, one-percent partial-null tuples and high-cardinality decoy columns. CI records CSV load, profiling, inference and total time, Python-traced peak memory, inferred candidate counts and exact composite/orphan checks. It is one measured pass per case, not a stable production benchmark; Python tracemalloc may exclude native NumPy/Pandas allocations.

## CI performance regression budget

CI benchmarks the main branch and feature branch on the same checked-in 1,107-row fixture and runner. It fails relationship inference only when both the relative slowdown exceeds **9.0x** and the absolute increase exceeds **125 ms**. It also fails if Python-traced peak memory increases by more than **5 MB**. This catches the earlier approximately 10x / 127 ms regression without treating a ratio-only change on a very small baseline as a production capacity failure. The thresholds are calibrated to this fixture; they are not production capacity targets. Python-traced memory is not process RSS and may exclude native NumPy/Pandas buffers.
