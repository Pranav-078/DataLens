# DataLens — Engineering Progress

**Updated:** 2026-12-04  
**Repository:** `Pranav-078/DataLens`  
**Working branch:** `audit/phase1-project-baseline`  
**Pull request:** [#10](https://github.com/Pranav-078/DataLens/pull/10) — open, draft, not merged  
**Default branch:** `main` — no direct changes made

## Current checkpoint

The work resumed from the existing PR branch; no project restart or duplicate architecture was created.

- The previous baseline audit is preserved in [PROJECT_AUDIT.md](PROJECT_AUDIT.md). Its historical main-branch observations are superseded by the continuation update at the top of that file.
- Last fully green full-workflow checkpoint: commit `b74319d19be7a9ce79587cae007f79121c73d807`, workflow run [47262652025](https://github.com/Pranav-078/DataLens/actions/runs/47262652025). Python, Node API, React, Windows PowerShell, production Compose, backup creation/checksum and the isolated restore-script recovery drill all passed on that checkpoint.
- The current branch contains later UI badge and documentation changes after that green checkpoint. The latest-head run for commit `22e10d8758547539fb043fa5685f9b897d74ac00` is in progress; the restore-script drill itself has already passed on `b74319d`.
- A later benchmark run [47261735533](https://github.com/Pranav-078/DataLens/actions/runs/47261735533) failed only because the first performance budget (5x and 75 ms) was too strict for hosted-runner variance. The budget was adjusted to require both a 9.0x ratio and a 125 ms absolute increase, or a 5 MB traced-memory increase. The latest-head run is pending.

## Implemented

### Relationship inference

- Bounded ordered composite foreign-key inference for 2–3 columns.
- Parent tuples must be complete and unique across the full parent table.
- Child tuple containment is exact after string representation; leading zeros are preserved.
- Partial-null child tuples are excluded from containment and counted separately.
- Orphan tuple and row counts/examples are returned as evidence.
- Candidate search limits are explicit and reported.
- Confidence remains a heuristic score, not a calibrated probability.
- Multiple competing parent mappings and reciprocal parent/child directions are marked `ambiguous_inferred`; they are not silently treated as verified links.
- Candidate errors remain isolated but are logged with table/column context and counters; regression coverage verifies valid candidates survive a malformed pair.

### Persistence, API and UI

- Ordered parent and child column IDs are persisted; legacy singular IDs remain available for compatibility.
- Relationship identity includes ordered component IDs.
- API responses expose all component names.
- The relationship inspector displays composite components, evidence, alternatives and ambiguity status; search and filtering include composite names.
- Profiler response validation checks ordered component count/order, uniqueness, confidence, overlap, orphan percentage and count ranges.
- Confirm/reject decisions remain version-scoped and survive recomputation through the existing persistence workflow.

### Composite evaluation

- Added `fixtures/data/v4_composite` and labelled ground truth.
- The fixture includes 30 parent rows, 32 child rows, a leading-zero mismatch (`1` versus `001`) and one partial-null child tuple.
- The evaluator reports composite precision, recall and F1 separately from single-column foreign keys.
- The labelled synthetic fixture produced exact-set precision=1.0, recall=1.0 and F1=1.0 in CI run [47260057714](https://github.com/Pranav-078/DataLens/actions/runs/47260057714).
- Composite false-positive rate is intentionally not calculated: the exhaustive ordered 2–3 column negative-class universe is not defined. Synthetic success is not a claim of real-world accuracy.

### Quality scoring

- Invalid/non-finite issue percentages and invalid affected/total row counts are rejected.
- Invalid orphan percentages are excluded from referential-integrity scoring with an explicit reason.
- Rejected, weak and ambiguous inferred relationships remain excluded until review.
- Existing dimension weights, severity caps and breakdown remain explainable and tested.
- **Known limitation:** issue-level percentages cannot exactly deduplicate overlapping row sets because complete affected-row sets are not persisted. This remains an approximation and is not represented as exact row-union scoring.

### Performance

The earlier severe slowdown was investigated and reduced using lazy source-column caching, NumPy tuple selection, cached name normalization/threshold prefiltering and vectorized value counts.

Measured CI results vary with hosted-runner load on the same 1,107-row, 7-table, 58-column fixture:

| Run | Main median | Candidate median | Ratio | Absolute increase |
|---|---:|---:|---:|---:|
| Earlier optimized run | ~9.7 ms | ~70 ms | ~7.3x | ~60 ms |
| Latest green run | 14.234 ms | 107.790 ms | 7.57x | 93.556 ms |

The later run's Python-traced memory increase was approximately 1.63 MB. Traced memory may exclude native NumPy/Pandas allocations. These are small-fixture measurements, not large-dataset or production-capacity results.

The current CI performance budget is calibrated to the fixture: fail only when inference exceeds both 9.0x and +125 ms, or when Python-traced peak memory increases by more than 5 MB. The latest green run's Python-traced memory increase was 1,626,993 bytes. See [relationship accuracy and performance methodology](docs/relationship-accuracy.md).

### AI / RAG

- Retrieval remains project-scoped; dataset tools verify the selected version belongs to the project.
- Retrieved document text and conversation history are treated as untrusted reference material.
- Citation markers are sanitized against the retrieved source set.
- The AI relationships tool now resolves and returns every ordered composite parent/child component, evidence and ambiguity status.
- Documentation matches the configured Gemini generation/embedding models.
- PDF page-aware extraction is not implemented; pageNumber remains null. Chunk citations use document/chunk/section metadata.

### Windows and deployment

- The Windows CI job passed clean Windows Node API install/build/test/lint, Prisma generation, frontend install/build, Python dependency installation and Python tests on workflow run [47261470985](https://github.com/Pranav-078/DataLens/actions/runs/47261470985).
- Production Compose validation, image builds, auth/project-isolation checks, real Node → Python → PostgreSQL upload smoke test and coordinated backup/checksum smoke test passed on that checkpoint.
- Added `scripts/restore-production.sh` with explicit destructive confirmation, checksum and archive preflight, database restore, storage-volume replacement and least-privilege grant reapplication.
- The isolated Compose recovery drill passed on workflow [47262652025](https://github.com/Pranav-078/DataLens/actions/runs/47262652025). It verified restored users, projects, dataset versions, tables, relationships, uploaded storage files, API readiness and login. Off-host restore on the eventual hosting provider remains unverified.
- Actual target-host TLS, firewall, secrets, monitoring and off-host backup media remain infrastructure/operator tasks.

## Current verification state

| Area | Status |
|---|---|
| Python profiler tests | Passed on last fully green checkpoint; latest-head run pending |
| Node API build/tests/lint | Passed on last fully green checkpoint; latest-head run pending |
| React production build | Passed on last fully green checkpoint; latest-head run pending |
| Windows PowerShell install/build/test | Passed on last fully green checkpoint; latest-head run pending |
| Composite labelled fixture metrics | Passed; synthetic fixture only |
| PostgreSQL migration and production Compose smoke | Passed on last fully green checkpoint |
| Backup creation and checksum verification | Passed on last fully green checkpoint |
| Guarded restore script in isolated Compose | Passed on run 47262652025; off-host restore not verified |
| Performance regression budget | Passed on run 47262652025; latest-head UI/docs run pending |
| Browser-driven frontend end-to-end flows | Not verified |
| Large/wide/high-cardinality benchmarks | Not verified |
| Independent real-world relationship ground truth | Not verified |
| Actual target-host deployment and off-host restore | Not verified |

## Remaining work

1. Recover the latest workflow run for the current branch HEAD and fix any real failures. Do not treat superseded run failures as current once a fix has passed.
2. Verify the new isolated restore-script drill and the adjusted performance budget on latest HEAD.
3. Continue adversarial relationship evaluation: reciprocal schemas, misleading names, multiple plausible mappings, small parent tables and mixed identifier types.
4. Add medium/large/wide/high-cardinality performance benchmarks and report memory with a metric that includes native allocations where possible.
5. Complete browser-driven E2E coverage for upload, profiling, dashboard, relationship review/refresh persistence and AI workspace.
6. Review the issue-overlap approximation and decide whether compact per-table row-union summaries should be persisted; do not claim exact deduplication until implemented.
7. Run independent real-world ground-truth evaluation; do not tune thresholds only to synthetic fixtures.
8. Perform a real isolated restore using off-host backup media on the eventual hosting provider before claiming operational readiness.

## Continuation rules

- Keep PR #10 open and draft. Do not merge it.
- Work only on `audit/phase1-project-baseline`; never push directly to `main`.
- Inspect current branch HEAD and workflow status before every continuation.
- Commit only focused, tested changes. A commit is not proof of completion.
- If work pauses, update this file with the exact latest commit SHA, CI run, failures and remaining tasks.

## Continuation — profiler response contract hardening (2026-12-04)

- Tightened the Node API boundary validation for Python profiler table summaries: row/column/profiled-row counts must be non-negative safe integers; profiled rows cannot exceed source rows; returned column arrays must match the declared column count; column counts and percentages must be within valid bounds; uniqueness ratios must be finite and within 0–1.
- The top-level profiler response now requires non-negative safe-integer table/finding counts and requires tableCount to match the returned table array.
- Added regression tests for negative counts, out-of-range percentages, mismatched column counts and mismatched table counts.
- Changes were committed to audit/phase1-project-baseline in commits 656f69da91e074538a397c5f52b0c53a44757dda and 9bac8e513a173f349038fd028bda27ef74e08945.
- Verification status: these two commits were made after workflow run 47263355931 started, so that run does not verify these changes. A latest-head run is required. Do not treat this hardening as CI-verified until then.
- Follow-up hardening also applies the same non-negative safe-integer table-count rule to the relationship-only profiler endpoint, with tests for negative/fractional counts and a valid empty response.
- Follow-up commits: 149e990f13e2431f82e0af8895156844f52cbe04 and e1fb1c1efdb2a075dcedea144a60dbf6e836ef41. CI verification is still pending for these changes.
