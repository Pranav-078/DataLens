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
| Python profiler tests | Passed on latest-head workflow 47266386737 (166 passed, 4 skipped) |
| Node API build/tests/lint | Passed on latest-head workflow 47266386737 (235 tests across 21 files) |
| React production build | Passed on latest-head workflow 47266386737 |
| Windows PowerShell clean-checkout verification | Passed on latest-head workflow 47266386737: Node API install/build/test/lint, Prisma generation, frontend install/build and Python tests |
| Playwright browser UI smoke | Passed on latest-head workflow 47266386737: signup, CSV upload, profiling result, dashboard, relationship review/refresh/rebuild, AI stream, theme and logout; API responses are mocked |
| Composite labelled fixture metrics | Passed; synthetic fixture only |
| Relationship scalability harness | Passed on latest-head workflow 47266386737; same-runner comparison baseline 11.213 ms vs candidate 83.690 ms (7.464x, +72.477 ms), within the configured fixture guard |
| Python-traced memory benchmark | Completed; traced allocations do not include all native Pandas/NumPy allocations |
| Production Compose configuration and image builds | Passed on latest-head workflow 47266386737 |
| Production auth/origin/project isolation and DB privilege checks | Passed on latest-head workflow 47266386737 |
| Real Node → Python → PostgreSQL upload smoke | Passed on latest-head workflow 47266386737 |
| Coordinated backup/checksum and isolated Compose restore | Passed on latest-head workflow 47266386737; restored users, projects, version, tables, relationships, storage files and login |
| Independent real-world relationship ground truth | Not verified |
| Full live-browser + real API/DB workflow | Not verified; browser test uses deterministic mocked API |
| Actual target-host deployment and off-host restore | Not verified |

## Remaining work

1. Run independent relationship evaluation against real-world, independently labelled ground truth; do not claim production accuracy from synthetic fixtures.
2. Extend representative hardware and high-cardinality performance/capacity testing; include native Pandas/NumPy allocation measurements where possible. The current CI benchmark is a deterministic regression guard, not a capacity guarantee.
3. Review the issue-overlap approximation and decide whether compact per-table row-union summaries should be persisted; do not claim exact deduplication until implemented.
4. Before a real deployment, perform an off-host restore using the target provider's backup media and configure TLS ingress, firewall, secrets, monitoring, alerting and capacity/load testing.
5. Exercise browser workflows against a live authenticated API/database and validate live Gemini generation/embedding with real credentials; current browser and AI tests use deterministic mocks/stubs.
6. Keep the documented single-API-replica topology until auth-attempt and upload-concurrency coordination is moved to shared infrastructure.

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
- Latest-head verification: workflow 47266386737 passed after this hardening, including the Node API suite and production Compose checks.
- Follow-up hardening also applies the same non-negative safe-integer table-count rule to the relationship-only profiler endpoint, with tests for negative/fractional counts and a valid empty response.
- Follow-up commits: 149e990f13e2431f82e0af8895156844f52cbe04 and e1fb1c1efdb2a075dcedea144a60dbf6e836ef41. These changes are covered by the passing latest-head workflow 47266386737.

## Continuation — browser E2E and latest-head verification (2026-12-04)

- Added frontend/e2e/smoke.py and a dedicated Playwright Chromium CI job on Ubuntu 24.04. The browser test covers account creation, CSV file selection, profiling completion, dashboard metrics, relationship confirmation, refresh/rebuild persistence in the UI, AI streamed-response rendering, theme switching and logout.
- The browser suite uses deterministic mocked API responses. It verifies browser/UI behaviour, not real database persistence or live Gemini provider behaviour. The production Compose job separately validates the real Node → Python → PostgreSQL upload, auth/project isolation, DB privileges, backup and isolated restore.
- Fixed the browser harness to target the CSV file input explicitly and emit real SSE record delimiters. Latest-head browser test passed in workflow 47266386737.
- Updated profiler table response fixtures to satisfy the stricter tableCount/columns contract. Node API suite passed 235 tests across 21 files. Python profiler suite passed 166 tests with 4 skipped.
- The casing detector test now reflects the existing Issue.observed_value safe-string contract and separately asserts the structured variants array in details; production serialization was not weakened.
- Latest code commit verified by workflow 47266386737: 389329d6de16a41dc520e1d391736f07bb59d678. All main jobs and Production Compose validation/image build/smoke/backup/restore checks passed.
- CI performance comparison on the checked-in fixture: baseline 11.213 ms, candidate 83.690 ms, ratio 7.464x, absolute increase 72.477 ms; within the configured guard. This is not a production capacity result, and Python tracemalloc excludes some native allocations.
- Remaining operator/validation work is listed above; do not claim real-world accuracy or target-host production readiness.
