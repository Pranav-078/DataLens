# DataLens Repository Audit

**Audit date:** 2026-12-04  
**Audited ref:** `main` at `f17d00b515e1e53d264bc547695cab6feea7ee02`  
**Audit branch:** `audit/phase1-project-baseline`  
**Scope:** Repository structure, current CI, profiling/relationship inference, quality scoring, frontend entry points, setup and deployment documentation.

> This is an evidence-based baseline audit, not a claim that every endpoint, screen, security control, or production deployment has been exhaustively exercised. Items marked pending require deeper code review or runtime verification.

## Continuation update — 2026-12-04

**Current working branch:** `audit/phase1-project-baseline`  
**Current PR:** [#10](https://github.com/Pranav-078/DataLens/pull/10), open and draft  
**Latest documentation checkpoint before this update:** `11b4f3b4ab25d9370260a091b9685756dfe1332d`

This section supersedes time-sensitive implementation claims in the historical baseline sections below. The original audit remains useful as a record of the main-branch starting point.

### Implemented since the baseline audit

- **Composite foreign keys:** bounded ordered 2–3 column inference; complete and unique parent tuples; exact string tuple matching; partial-null child tuples reported separately; orphan tuple and row evidence; leading-zero preservation; bounded candidate search; heuristic confidence explicitly not a probability.
- **Persistence and review:** ordered parent/child column ID arrays are stored while singular legacy IDs remain compatible; relationship identity includes ordered components; API responses and the relationship inspector expose all components. Competing parent mappings and reciprocal directions are marked `ambiguous_inferred`, shown as alternatives/evidence, and excluded from referential-integrity scoring until reviewed.
- **Composite ground truth:** `fixtures/data/v4_composite` contains a labelled 2-column key, an orphan caused by `1` versus `001`, and a partial-null tuple. The evaluation reports composite precision/recall/F1 separately and deliberately leaves composite false-positive rate undefined because no exhaustive ordered 2–3 column negative-class universe is declared. The checked-in synthetic fixture has exact-set precision, recall and F1 of 1.0; this is not evidence of broad real-world accuracy.
- **Profiler contract:** Node validates ordered component array lengths, order/legacy first-column consistency, uniqueness, finite confidence/overlap/orphan percentages and valid count ranges before persistence.
- **Quality score safeguards:** invalid issue percentages/counts are rejected; invalid orphan percentages are excluded with an explicit reason; weak and ambiguous inferred relationships remain excluded until confirmation. The documented row-overlap approximation remains: full affected-row sets are not persisted, so issue overlap is not exactly deduplicated.
- **Performance:** source-column caching, NumPy tuple selection, name-score prefiltering/caching and vectorized value counts reduced the earlier severe regression. CI measurements vary by runner. The latest green run measured 107.79 ms candidate versus 14.234 ms baseline (7.57x, +93.556 ms) on the 1,107-row/58-column fixture; Python-traced peak memory increased by 1,626,993 bytes. The current fixture-calibrated guard fails only when inference exceeds both 9.0x and +125 ms, or traced memory grows by more than 5 MB. This is not a large-data capacity result.
- **RAG/AI:** retrieved document text and conversation history are treated as untrusted reference material; source markers are sanitized; project/version scope is enforced for dataset tools. The AI relationship tool now resolves and returns every ordered composite component plus evidence and ambiguity status. Documentation now states that PDF page-aware extraction/citations are not implemented and pageNumber remains null.
- **Windows:** a clean Windows GitHub Actions job has passed Node API install/build/test/lint, Prisma generation, frontend install/build, Python dependency installation and Python tests on commit `b74319d19be7a9ce79587cae007f79121c73d807`.
- **Production Compose:** the production stack, database privilege checks, auth/project isolation and real Node → Python → PostgreSQL upload smoke tests passed on the same CI checkpoint. A coordinated database + file-volume backup was created and checksum-verified. The isolated restore script then restored the database and uploaded-file volume, reapplied grants, and passed readiness, restored-record counts, storage-file count and login checks in workflow [47262652025](https://github.com/Pranav-078/DataLens/actions/runs/47262652025).
- **Restore drill:** `scripts/restore-production.sh` performs explicit-confirmation restore, checksum/archive preflight, database restore, file-volume replacement and least-privilege grant reapplication. The isolated Compose CI restore drill passed on commit `b74319d`; off-host restore on the eventual hosting provider remains an operator task.

### Current unresolved or unverified items

- Latest-head workflow 47266386737 passed all code, browser, Windows, production Compose, image-build, upload, backup and isolated restore jobs on code commit 389329d6de16a41dc520e1d391736f07bb59d678.
- The current benchmark fixture is small and synthetic. Large, wide, high-cardinality and real-world multi-table benchmarks remain necessary before claiming scalability.
- Playwright browser UI coverage now passes for signup, CSV upload, profiling result, dashboard, relationship review/refresh/rebuild, AI stream, theme and logout. The browser suite uses mocked API responses; a full browser-to-live-API/database flow remains unverified.
- The composite fixture is synthetic. Independent real-world ground truth and adversarial evaluation are still needed.
- Quality-score row overlap remains an explicit approximation, not exact row-union scoring.
- The restore script's isolated CI drill passed; a real off-host backup restore on the eventual hosting provider remains an operator task.
- Target-host TLS, firewall, secret provisioning, monitoring, capacity/load testing and production rollout have not been performed.
- Authentication-attempt and upload-concurrency guards are process-local. The documented deployment remains one API replica until shared coordination is introduced.

The historical findings below describe the state at the audited main commit, not the current branch state.

## 1. Repository state

- Public repository: `Pranav-078/DataLens`.
- Default branch: `main`.
- Connected GitHub permissions include push and admin.
- Repository tree is not truncated; the audited tree contains the React frontend, Node/Express TypeScript API, FastAPI/Pandas profiler, Prisma schema/migrations, fixtures, evaluation harness, Docker Compose files, deployment docs, and CI workflow.
- Existing commits on main already include relationship containment/orphan metric corrections, fixture ground-truth tests, repeatable performance benchmarking, and prefiltering of incompatible columns.
- No `PROJECT_AUDIT.md` or `PROJECT_PROGRESS.md` existed in the audited main tree.

## 2. Existing implemented areas (source inspection)

| Area | Evidence | Baseline assessment |
|---|---|---|
| CSV upload validation | `backend/node-api/src/modules/uploads/upload.validator.ts` | Filename/path checks, file count/size, binary signature checks, strict UTF-8 validation, strict CSV parsing, duplicate header/file/table-name checks are implemented. |
| Python profiling | `backend/python-engine/app/api/profile_tables.py`, `vendor/datasage_profiler` | FastAPI endpoint loads CSV text as strings, supports fast/full modes, profiles with the vendored profiler, and returns aggregated findings and relationships. |
| Relationship inference | `backend/python-engine/app/relationships/inference.py` | Deterministic candidate generation, cached full-source value counts, uniqueness/null/type gates, containment, heuristic scoring, evidence and deterministic disambiguation are implemented. |
| Relationship tests | `backend/python-engine/tests/test_relationships_inference.py` | Synthetic positive/negative, orphan, key, and scoring tests exist. |
| Labeled fixture checks | `backend/python-engine/tests/test_relationships_fixture_accuracy.py` | Clean and schema-drift fixture sets are compared exactly with a checked-in 7-FK manifest; dirty expectations are adjusted for parent keys that are no longer complete and unique. |
| Performance tooling | `evaluation/relationship_benchmark.py`, `tests/test_relationship_benchmark.py` | Repeatable warm-up/repeat timing report covers loading, profiling and relationship inference, reports medians and deterministic output. It explicitly does not infer accuracy for unlabelled datasets. |
| API persistence | `backend/node-api/src/repo`, `src/services/uploadProfilingService.ts`, Prisma schema | Persistence layer and upload orchestration exist; deeper transaction/recovery review remains pending. |
| Quality score | `backend/node-api/src/modules/quality/qualityScore.ts` | Dimension weights, severity caps, referential-integrity calculation and breakdown are implemented. The module documents a limitation: overlapping row-level issues can be double-counted because full affected-row sets are not persisted. |
| Frontend | `frontend/src/pages`, `frontend/e2e/smoke.py` | Dashboard, datasets, issues, login, relationships, upload and AI workspace pages exist. Playwright browser smoke covers the core UI journey with a deterministic mocked API; live browser-to-API persistence remains pending. |
| AI/RAG | `backend/node-api/src/modules/ai`, README and docs | Gemini integration and hybrid retrieval are present. Provider-independent core workflow and failure-mode testing remain pending. |
| Deployment/CI | `docker-compose.yml`, `docker-compose.production.yml`, `.github/workflows/validate.yml` | Separate local/production Compose definitions and a multi-job validation workflow exist. Real target-host deployment and load testing are not established by CI. |

## 3. Relationship engine: verified design and risks to investigate

The current implementation uses these explicit gates/weights:

- Parent candidate: inferred type integer/string; null percentage no greater than 10%; exactly unique non-null values; at least 20 distinct values.
- Child candidate: compatible inferred type; null percentage no greater than 60%.
- Minimum distinct-value containment: 0.50.
- Confidence weights: containment 0.55, name similarity 0.20, type exactness 0.15, null-rate score 0.10.
- Minimum reported heuristic score: 0.50; high band begins at 0.85 and medium at 0.65.
- Integer/string inferred types are considered compatible with type score 0.6. Actual membership is computed using stringified values; no numeric coercion is performed in the relationship membership check. This preserves distinctions such as `00123` versus `123`, but the intended semantics for digit-only mixed-type identifiers need additional labeled tests.
- Relationship containment is distinct-child-value weighted; orphan row count/rate is row-weighted. The evidence carries both distinct and row-level counts.
- Fast Preview quality detectors use a deterministic sample, while relationship inference receives the complete loaded source tables.

### Confirmed engineering concern

The relationship inference loops contain broad `except Exception: continue` handlers for malformed parent profiles and candidate pairs. This prevents one bad pair from aborting the whole inference pass, but it also suppresses diagnostic information. It conflicts with the project's requirement not to silently ignore processing errors. The safe next change is to preserve isolation while logging structured exceptions/counters, then test that a bad pair is observable and does not stop valid pairs.

### Accuracy limitations to validate before changing thresholds

- A minimum of 20 distinct parent values creates a deliberate lower bound but can miss legitimate small lookup tables.
- A 50% distinct-value containment gate can admit coincidental overlap in some domains; confidence is a heuristic score, not a calibrated probability.
- Name similarity contributes 20% of the heuristic score and therefore needs adversarial labeled tests even though name similarity alone is not a hard gate.
- Current checked-in fixture evaluation is valuable regression evidence, but its declared relationships are synthetic and cannot establish broad real-world precision/recall.
- Composite keys are not implemented in the inspected inference algorithm.
- Human confirmation/rejection workflow and persistent decision handling need a dedicated API/UI audit; do not assume the presence of a relationship graph means those controls exist.

## 4. Quality scoring limitations

The scoring module documents that non-referential dimensions average issue-level affected percentages weighted by issue row counts. If two issue types affect the same records, those rows may contribute more than once. The current schema retains capped examples rather than complete affected-row sets, so this is an acknowledged approximation, not exact deduplicated row scoring.

The weights (completeness 0.25, validity 0.25, referential integrity 0.20, uniqueness 0.20, consistency 0.10) and severity caps (critical 60, high 80) are explicit policy choices. Their empirical validity and sensitivity should be evaluated with labeled quality fixtures before presenting the overall score as a universal measure.

## 5. Upload pipeline, API limits and recovery review

Source review of `upload.controller.ts`, `uploadRequestGuard.ts`, `uploadProfilingService.ts`, `writeUploadedFiles.ts`, `profilerClient.ts` and `config.ts` confirms:

- Multer buffers CSV uploads in memory. Defaults are 50 MiB per file, 10 files, and 100 MiB aggregate multipart body; a process-local guard allows one CSV upload at a time per API process.
- The process-local upload guard is not a distributed semaphore. Multiple API replicas can each accept an upload concurrently; production capacity must account for that.
- CSV content is then serialized into a JSON request to the Python profiler. This can create additional in-memory copies, so the configured body limit is not equivalent to peak process memory.
- The profiler timeout is configurable and defaults to 5 seconds. The API client previously cleared its abort timer immediately after response headers arrived, leaving JSON body consumption unbounded. The audit branch now retains the timer through body parsing and maps an abort during parsing to the existing timeout error; a stalled-body regression test has been added.
- The upload pipeline writes raw files before creating table rows and before profiling. If a later step fails, the version/job is marked failed, but the inspected storage writer has no explicit rollback/cleanup for a partially written batch. Determine whether failed-version raw files are intentionally retained for retry/diagnostics; add a tested cleanup or retention policy before changing this lifecycle.
- The 5-second default may be too short for large datasets and should be evaluated with representative upload/profiling benchmarks before changing the default.

These are source-review findings and design risks; no peak-memory or large-upload benchmark was run in this session.

## 6. CI evidence at audit time

The latest observed main push workflow was run **47188273196**, on commit `f17d00b515e1e53d264bc547695cab6feea7ee02`, created 2026-12-03 19:44 UTC.

All five jobs completed successfully:
- Python profiler tests
- Node API build and tests
- React production build
- Commit verified Python dependency locks
- Production Compose validation and image builds/smoke tests

This verifies that the configured CI jobs passed on that commit. It does not prove a clean Windows clone, external production deployment, real-world relationship accuracy, or capacity at the intended upload limits.

## 7. Setup/documentation gaps

- The root README's quick-start uses `cp .env.example .env`, while the Makefile uses POSIX-style `.venv/bin/python` paths. The requested Windows PowerShell clean-clone instructions need explicit verification and documentation.
- The README says Node API requires Node >=24 <25; verify the user's local Node runtime before promising a local start.
- Docker Desktop/Compose is the documented route for PostgreSQL and backend services; direct host execution requires additional environment/database setup.
- Production deployment docs explicitly require real HTTPS ingress, secrets, off-host encrypted backups/retention, target-host restore drills and capacity tests. These remain operator tasks, not completed by this audit.

## 8. Prioritized implementation plan

1. Add durable project progress tracking and keep this audit linked to evidence.
2. Improve relationship inference observability: replace silent broad exception swallowing with structured logs/counters and regression tests.
3. Expand labeled relationship tests for small parent tables, accidental overlap, digit-string identifiers/leading zeros, null-heavy columns, duplicate parent keys, and mixed inferred types; report precision/recall/F1 and FP/FN counts.
4. Review candidate scoring and thresholds against expanded labeled fixtures; retain heuristic labeling unless calibration is statistically demonstrated.
5. Audit profiling memory/time costs, API timeouts and Fast Preview/full-mode disclosure; benchmark representative large datasets with reproducible commands.
6. Audit quality score semantics and avoid implying exact row-deduplicated quality where the schema cannot support it.
7. Verify relationship review controls and all visible frontend actions end to end.
8. Complete Windows PowerShell clean-clone instructions and validate against a clean environment.
9. Review auth, upload, storage, database, RAG and production security boundaries; record unresolved production requirements.

## 9. Open verification items

- [x] GitHub Actions PR run 47192743156 completed successfully for Python profiler tests, Node API build/tests/lint, React production build, and production Compose validation/image builds/smoke tests. The Python lockfile refresh job was skipped for the pull_request event.
- [ ] Run exact Python, Node, frontend and integration test suites in a fresh local checkout after the latest follow-up commits, including the profiler response-body timeout regression.
- [ ] Capture current CI job test counts and skipped tests, not just workflow conclusion.
- [ ] Run labeled benchmark and report precision, recall, F1, FP and FN by fixture class.
- [ ] Run representative large multi-table dataset benchmark and record memory where feasible.
- [x] Source review found that the profiler HTTP timeout was cleared as soon as response headers arrived, leaving response-body parsing unbounded. The API client now keeps the abort timer active through JSON body consumption and maps an abort during body parsing to the existing timeout error; a stalled-body regression test was added. This code change still requires CI execution.
- [ ] Verify Windows PowerShell clone/setup/run/test commands.
- [ ] Complete route-by-route API and UI interaction audit.
- [ ] Verify manual relationship confirm/reject behavior and persistence, if implemented.
- [ ] Complete target-host load, backup/restore, TLS and operational security checks before claiming production readiness.


## Latest-head verification addendum (2026-12-04)

- Workflow 47266386737 passed on code commit 389329d6de16a41dc520e1d391736f07bb59d678.
- Python profiler: 166 passed, 4 skipped; Node API: 235 passed across 21 test files; React production build, Windows clean-checkout verification and Playwright browser smoke passed.
- Production Compose validation, production API/migration/profiler/frontend image builds, auth and origin protections, cross-project isolation, DB privilege restrictions and real Node → Python → PostgreSQL upload passed.
- The same workflow created and checksum-verified a coordinated database/storage backup, restored it into a separate Compose project, checked restored records and uploaded files, verified readiness and authenticated login.
- Browser E2E uses mocked API responses; it does not establish real database persistence through the browser or live Gemini provider behaviour. The separate production smoke does exercise real API/database upload and restore paths.
- The CI performance comparison passed its fixture guard (11.213 ms baseline; 83.690 ms candidate; 7.464x; +72.477 ms). It is not a production capacity claim, and Python tracemalloc may omit native allocations.
- Independent real-world ground truth, target-host deployment, TLS/firewall/secrets/monitoring, off-host restore and multi-replica coordination remain outside the evidence provided by CI.
