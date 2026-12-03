# DataLens Project Progress

**Last updated:** 2026-12-04  
**Active branch:** `audit/phase1-project-baseline`  
**Base branch:** `main`  
**Base commit:** `f17d00b515e1e53d264bc547695cab6feea7ee02`  
**Pull request:** [#10 — Audit DataLens and make relationship inference failures observable](https://github.com/Pranav-078/DataLens/pull/10) (open, draft)

## Current phase

**Phases 2–11 — Cross-cutting implementation and verification; work remains in progress**

## Latest execution update — 2026-12-04

- GitHub Actions run **47195012409** exposed a real fixture mistake: the supposed string child column was inferred as integer because 28/30 values were numeric-looking. The fixture was revised to keep 19 numeric-looking values out of 30, preserve 19/30 exact matches, and retain distinct leading-zero semantics.
- Run **47195207673** then exposed a test expectation mistake: the production contract intentionally caps orphan examples at five. The test now checks the deterministic five-example cap while separately checking the full orphan count (11).
- Added a mixed-type test correction commit `55b8bcdf1b1c314c42f679dfd6bca569e77ffae4` and bounded-example assertion correction commit `aed75de09428076789839878e97b78afded865ea`.
- Implemented partial-batch rollback in `backend/node-api/src/storage/writeUploadedFiles.ts`; a failed later write now triggers best-effort removal of paths attempted in that batch while preserving the original error. Added `backend/node-api/tests/writeUploadedFiles.test.ts`.
- Implemented authenticated project/version-scoped PATCH endpoint for confirming or rejecting a relationship, added frontend controls and API client, and added endpoint persistence/scope tests.
- Updated relationship recomputation to preserve existing confirmed/rejected decisions for the same directed table/column pair while refreshing inferred evidence; added repository regression coverage.
- Added exact-set precision/recall/F1/TP/FP/FN calculation helper, unit tests, a labelled-fixture evaluation CLI, and a CI step to emit measured results for the checked-in clean fixture.
- Compared the existing DataLens image-analysis implementation with `Pranav-078/DataLens_Image`. DataLens already contains the image ZIP analyzer, API, Node integration, and UI components, so avoid duplicating those features. Found and fixed the same response-body timeout gap in image analysis and cleaned-ZIP downloads: the timer now remains active through JSON/ZIP body consumption. Added stalled-body tests in `backend/node-api/tests/imageProfilerClient.test.ts`.
- CI run **47195486954** reported 185 backend tests passed but failed the job due to two unhandled rejections in the new timeout tests: the rejection assertions were attached after advancing fake timers. Commit `753883dd1cece9581e8e4ef19989dfd61107de88` attaches rejection assertions before advancing timers.
- CI run **47195671891** (commit `753883dd1cece9581e8e4ef19989dfd61107de88`) completed successfully: Python profiler tests, Node API build/tests/lint, React production build, and Production Compose validation/image builds all passed. This validates the image timeout and partial-write cleanup work at that commit, but not later relationship-review and evaluation changes.
- Runs **47196216775** and **47196253890** caught a TypeScript scope error in the first attempt to preserve relationship review status across recomputation. The status expression was initially inserted into the upload persistence function instead of the recompute function; corrected in commit `184bc7af42fb7080a3c664769f2240255a9957a5`.
- Runs **47196335726**, **47196374865**, and **47196438067** are validating the subsequent frontend styling, labelled-evaluation CI step, relationship persistence fix, and tests. Their final results are not yet known.
- Image analysis source review found that ZIP validation, SHA-256 exact grouping, pHash comparisons, image dimensions, blur heuristic, and safe cleaned-ZIP generation already exist in DataLens. These source observations are not yet a substitute for complete runtime/UX verification.

## Verified completed

- [x] Confirmed connected repository `Pranav-078/DataLens`, default branch `main`, and repository write/admin permissions.
- [x] Created and maintained the isolated branch `audit/phase1-project-baseline`; no changes were made directly to `main`.
- [x] Completed a source-based repository audit across the React frontend, Node/Express API, FastAPI/Pandas profiler, Prisma schema, relationship inference, quality scoring, evaluation harness, Docker Compose and CI.
- [x] Added `PROJECT_AUDIT.md` and this progress checkpoint.
- [x] Replaced silent relationship-candidate exception suppression with contextual exception logging and completion counters while preserving candidate-level isolation.
- [x] Added regression coverage for observable candidate failures, preservation of valid relationships, and leading-zero identifier semantics.
- [x] Added a mixed inferred-type regression case: integer parent identifiers versus string child identifiers, including zero-padded and non-numeric child values. This verifies exact string membership rather than implicit numeric coercion.
- [x] Updated the inference module docstring to describe its actual observable error-handling behavior.
- [x] Added Windows PowerShell setup, frontend, API and Python test commands to the README. These are documented instructions, not a claim of execution on a clean Windows host.
- [x] Updated the audit to reflect the current implementation and actual CI evidence.
- [x] Fixed profiler timeout coverage so the abort timer remains active through response-body JSON parsing; added a regression test for a server that flushes headers and stalls the body.

## CI evidence

GitHub Actions PR run **47192743156** completed with overall conclusion **success** for commit `1135c95dc5a0d6a727074c0e4048c1875b48723f`.

Successful jobs:
- Python profiler tests
- Node API build, tests and lint
- React production build
- Production Compose validation, image builds and smoke tests

The Python dependency-lock refresh job was **skipped**, as expected for the pull-request event. This successful run predates the latest follow-up commits and is historical evidence only. Later runs have exposed test failures described in the latest execution update. CI has not yet verified the latest branch head. A clean Windows clone and full local environment run have not been performed.

## Latest follow-up commits

- `443e0208f210b3defd6084c5a0616c4d5dcd2419` — inference error-handling docstring correction.
- `594e19df6da3f4f995c00ce2c0ee314e97921b0f` — initial mixed-type test draft.
- `3a6a0cbbd1ee745417c5e208a20d51336e80a23a` — corrected mixed integer/string identifier regression test.
- `02e69923e26335329fd1d08845659465dbf9306a` — Windows PowerShell setup documentation.
- `13b948ba8be39c5d21c28f2755e9681fd21e596a` — audit evidence and implementation status update.
- `97ea32704c2162b809059a91a7ccadde5e9c7583` — keep profiler timeout active through response-body parsing.
- `01e07dbfca463bb0586ff3c5ce5d606827b1758a` — stalled response-body timeout regression test.
- `1b221c68c67c8f01930c46dc04772e45b90f7ce1` — classify any aborted fetch/body read as a timeout using the abort signal.
- `c33f55cb395ca6651dd7aa91c12600e28410f275` — record the local abort smoke test and validation limits.
- `0fa21680188891c60f2e87a34d6137a2805e2400` — document upload memory/concurrency/partial-file cleanup risks.
- A local Node built-in fetch smoke test (Node v22.16.0 in this environment) confirmed that aborting after response headers rejects `response.json()` with `AbortError`. This verifies the runtime behavior used by the fix, but is not a substitute for the repository's Node 24 test suite.

## Accuracy and design limitations — still open

- Relationship confidence is a weighted heuristic score, not a calibrated probability.
- The parent candidate minimum remains 20 distinct values. Legitimate small lookup/reference tables can therefore be missed; lowering this threshold without labeled false-positive evaluation is unsafe.
- A 50% distinct-value containment floor can admit coincidental overlap in some domains.
- Existing labeled relationship fixtures are synthetic and limited; they do not establish broad real-world precision/recall.
- Composite-key relationship inference is not implemented in the inspected algorithm.
- Quality scoring documents an issue-overlap approximation because full affected-row sets are not persisted.
- Full browser-driven UI workflows, human relationship decision persistence, and target-host production behavior are not yet verified.
- CSV uploads use memory storage with defaults of 50 MiB/file, 10 files and 100 MiB aggregate request body; the concurrency guard is process-local, not distributed.
- The storage writer now attempts rollback of files created during a partially failed batch; the new regression test still requires a passing latest CI run. Files from a fully written batch whose later database/profiling step fails are retained under the failed version for diagnostics/retry; this retention policy should be documented and reviewed.
- The CSV profiler timeout default is 5 seconds; larger CSV workloads need representative timing and memory benchmarks before changing it. Image profiling retains a minimum 5-minute timeout, now covering response-body consumption; large archive benchmarks are still required.

## Next execution tasks

1. Confirm CI for commit `753883dd1cece9581e8e4ef19989dfd61107de88`; fix any genuine failures and rerun until green.
2. Update this progress file and PR description with actual latest CI outcomes.
3. Add a reproducible relationship accuracy report with precision, recall, F1, false positives and false negatives against the checked-in ground-truth manifest.
4. Expand labeled evaluation fixtures for small parent tables, coincidental overlaps, nulls, duplicates, mixed types and competing candidate parents; report metrics by fixture class.
5. Continue route-by-route review of API authorization, validation, transaction behavior, upload cleanup, profiling timeouts and resource limits.
6. Audit relationship graph/table filters and confirm/reject workflow against the actual UI and persistence model.
7. Review RAG grounding, source citations, tenant isolation, provider failure handling and prompt-injection boundaries.
8. Verify PowerShell commands on a clean Windows checkout when a Windows environment is available.
9. Run representative profiling benchmarks and record runtime/memory without changing correctness thresholds.
10. Keep the PR draft and do not merge until latest checks and review are satisfactory.

## Safety and execution rules

- Never push directly to `main`.
- Never overwrite or delete user datasets or database volumes.
- Never commit secrets, local datasets, generated database files or virtual environments.
- Do not make destructive migrations, major architecture changes, or externally billable provider/deployment changes without explicit approval.
- Never claim tests, benchmarks, accuracy or production readiness without actual evidence.

## Latest follow-up — 2026-12-04

- Corrected the relationship accuracy CLI report writer to append an actual newline, not a literal backslash-n sequence.
- Added an end-to-end CLI regression test that writes the clean-fixture report to disk, parses it as JSON, and checks exact foreign-key and many-to-many fixture metrics.
- Extended relationship metric reporting with false-negative rate. False-positive rate, true negatives and accuracy are emitted only when an explicit candidate universe is provided; otherwise these fields remain null rather than inventing a denominator.
- The labelled fixture CLI now defines its foreign-key candidate universe as every directed cross-table column pair in the supplied dataset and records that denominator in the report. This interpretation assumes the supplied manifest is exhaustive; the synthetic fixture metrics are not production accuracy claims.
- Added unit coverage for the explicit negative-class denominator and the undefined-denominator case.
- Changes were committed to the existing branch in sequential commits; no new branch, schema migration, or duplicate feature module was created.
- Latest branch commit at this checkpoint: `e63c1a120fbfeb6d490086483f20b63a5304229a`. A new Actions run for this exact commit has not yet appeared in the workflow-run lookup, so these latest metric changes remain unverified by CI.

## Newly completed implementation items

- [x] Relationship evaluation CLI writes parseable JSON with a trailing newline.
- [x] CLI report has a regression test for disk output and exact clean-fixture FK/M:N metrics.
- [x] Metrics expose false-negative rate and calculate false-positive rate/accuracy only with a documented candidate universe.
- [x] Evaluation documentation defines the denominator semantics and warns against comparing rates across different universes.

## Still open

- [ ] Run the latest Python tests and CI on the current branch head.
- [ ] General composite foreign-key inference and persistence are not implemented; current composite evidence is limited to bridge-table pairs.
- [ ] Expand adversarial labelled fixtures and real-world ground truth before threshold changes or broad accuracy claims.
- [ ] Full browser-driven frontend workflows, clean Windows checkout execution, target-host production deployment, load/capacity testing, and operational backup/restore verification remain outstanding.

## Composite relationship implementation checkpoint — 2026-12-04

**Status: implementation added; CI validation and remaining integration checks in progress.**

- Added bounded 2–3 column composite foreign-key candidate inference to the existing Python relationship engine. Parent tuples must be fully populated and unique across the complete parent table; child tuple containment is exact and leading-zero safe.
- Child partial-null tuples are reported separately; orphan counts and percentages are row-weighted over complete child tuples.
- Search limits are explicit: maximum three key columns, eight child-column options per component, and 500 mappings per parent/child table pair.
- Preserved source column order and pairing in the emitted relationship mapping.
- Extended the Python profiler response and Node profiler client contract with ordered parent_columns and child_columns.
- Added JSONB parent_column_ids / child_column_ids persistence columns with a migration that backfills existing single-column relationships. Legacy singular ID fields remain populated with the first component.
- Updated relationship review identity to include the complete ordered column mapping, so confirm/reject decisions can survive recomputation of composite relationships.
- Exposed all component column names through the version API and updated the relationship inspector, graph labels, search, and table view to show/filter every component.
- Added Python inference regression fixtures for valid composite keys, partial-null child tuples, orphan counts, and duplicate composite parent tuples; added Node persistence coverage for ordered column IDs.
- Latest known failing CI run 47211142683 identified two issues in the initial composite tests (source column ordering and a reverse-direction fixture ambiguity) and a Node test for missing-table handling. These were corrected in follow-up commits. Newer CI runs are being evaluated; do not mark this feature CI-green until a run on the current head succeeds.
- Current implementation still needs adversarial composite-key fixtures, reverse-direction ambiguity handling, and a real PostgreSQL migration/persistence verification before it can be considered fully production-validated.

### Remaining project gates (unchanged unless explicitly checked off above)

- [ ] Latest-head CI passes all Python, Node, React, Compose and smoke-test jobs.
- [ ] Add reviewed real-world relationship ground truth; synthetic fixtures are not proof of broad accuracy.
- [ ] Expand adversarial single-column and composite relationship fixtures, including reciprocal candidate tables and misleading name similarities.
- [ ] Resolve or explicitly retain/document the quality-score issue-overlap approximation.
- [ ] Run representative large multi-table runtime and memory benchmarks.
- [ ] Complete browser-driven end-to-end workflows for upload, profiling, dashboard, relationship review, and AI workspace.
- [ ] Verify RAG grounding, citations, prompt injection resistance, and project isolation end to end.
- [ ] Complete route-by-route authorization/security review and test cross-project isolation.
- [ ] Execute clean Windows PowerShell setup on a Windows host.
- [ ] Execute production deployment and backup/restore drills in the target environment.

No changes were made directly to main; PR #10 remains open and draft.