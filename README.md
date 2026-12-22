# DataLens

DataLens is a multi-table CSV data quality and schema intelligence application. The active application is maintained in one repository structure: React frontend, Node.js API, Python profiling engine, PostgreSQL metadata store and evaluation assets.

## Repository structure

```text
DataLens/
├── frontend/                 # React + Vite user interface
├── backend/
│   ├── node-api/             # Express + TypeScript API, Prisma and PostgreSQL
│   └── python-engine/        # FastAPI profiler and relationship inference
├── data/                     # Data generators
├── fixtures/                 # Sample CSV versions and ground-truth fixtures
├── docs/                     # Architecture and technical documentation
├── evaluation/               # Detector evaluation harness and tests
├── docker-compose.yml
├── Makefile
└── .env.example
```

## Technology

- Frontend: React, Vite, React Router, Axios and Lucide
- API: Node.js, Express, TypeScript and Prisma
- Profiling: Python, FastAPI, pandas and the DataSage profiler
- Database: PostgreSQL with pgvector
- AI: Gemini, PostgreSQL pgvector, PostgreSQL full-text search and hybrid RAG
- Local orchestration: Docker Compose

## Run the application locally

### 1. Configure environment

Copy the root environment template:

```bash
cp .env.example .env
```

The Docker Compose `DATABASE_URL` must use the service hostname `db:5432`, not `localhost`. The published host port is only for tools running directly on your computer.

To enable account registration and sign-in, set these values in the root `.env` file:

```dotenv
AUTH_ENABLED=true
AUTH_ALLOW_REGISTRATION=true
AUTH_COOKIE_SECRET=<random-secret-at-least-32-characters>
```

Generate a private random secret locally and never commit or share the `.env` file. See [docs/authentication.md](docs/authentication.md) for the full setup and security notes. Authentication is disabled by default for local preview environments.

Add `GEMINI_API_KEY` to the root `.env` to use Gemini-powered document indexing and AI chat. Keep provider credentials on the server; never expose them through frontend environment variables.

### 2. Start backend services

From the repository root:

```bash
docker compose up --build
```

Compose starts PostgreSQL, applies checked-in Prisma migrations through a one-shot `migrate` service, and then starts the API, profiler and production-built web frontend. Open the website at http://localhost:5173. The service endpoints are:
- Web frontend: http://localhost:5173
- Node API (direct diagnostics): http://localhost:8000
- Python profiler (direct diagnostics): http://localhost:8001
- PostgreSQL: the host port configured in `docker-compose.yml`

Check API liveness at http://localhost:8000/health and readiness at http://localhost:8000/health/ready.

### 3. Start frontend

Open a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite proxies frontend API requests from `/api` to the Node API at `http://localhost:8000`.


### Windows PowerShell setup

Prerequisites:
- Git
- Docker Desktop configured to use Linux containers, with Docker Compose v2
- Node.js 24.x (the Node API declares `>=24 <25`)
- Python 3.12 if you want to run the profiler tests directly on Windows

From the repository root in PowerShell:

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Keep this terminal open. In a second PowerShell window, start the frontend:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open http://localhost:5173. The API and profiler run in Docker; PostgreSQL remains on the Compose network. Use `db:5432` for service-to-service database connections, not `localhost:5432`.

To run the Python profiler tests directly on Windows:

```powershell
Set-Location backend/python-engine
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m pytest -q
```

If PowerShell blocks virtual-environment activation, either use the current-session policy command below (only if permitted by your machine's policy) or invoke the environment's Python executable directly:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Open a new PowerShell window at the repository root before running the following API checks (with Node.js 24.x):

```powershell
Set-Location backend/node-api
npm ci
npx prisma generate
npm run build
npm test
npm run lint
```

Open another PowerShell window at the repository root to build-check the frontend separately:

```powershell
Set-Location frontend
npm ci
npm run build
```

The `windows-developer-check` job in `.github/workflows/validate.yml` runs the clean Windows Node API install/build/test/lint, frontend install/build, Prisma generation and Python install/test steps. Docker Desktop itself and the full Compose runtime are not available in that hosted Windows job, so verify `docker compose up --build` on the target Windows machine before relying on it. If Docker Desktop, Node, or Python reports a version/platform error, capture the exact output before changing dependencies or lockfiles.

## Main application capabilities

- Multi-file CSV upload, validation and profiling.
- Optional image ZIP analysis for exact duplicates, visually similar images, corrupted files, low resolution and blur heuristics. Users can select exact duplicate copies and download a cleaned ZIP without modifying the original archive.
- Column statistics, data quality issues and quality scoring.
- Dataset version history and structural schema-drift comparison.
- Full-source primary-key and reference-key candidate diagnostics with duplicate, missing, uniqueness, sample-size and rejection evidence; nullable unique keys are not mislabeled as strict primary keys.
- Cross-table relationship inference with exact matching first, collision-safe whitespace/case normalization when needed, leading-zero preservation, parent-key uniqueness checks, confidence margins and explicit uncertainty reasons.
- Ordered 2–3 column composite foreign-key inference with full-parent tuple uniqueness, exact tuple containment, partial-null handling, leading-zero preservation and explicit competing-parent ambiguity evidence. Inference remains advisory and never creates database constraints.
- Per-relationship evidence separating distinct orphan values, orphan rows, non-null child rows, null/empty/whitespace counts, matched rows and referential-integrity ratios.
- Many-to-many detection through verified bridge tables, including composite bridge-key candidate evidence and bidirectional cardinality checks.
- Relationship Graph View, Table View, server-side issue search/severity filters, paginated issue review and an evidence inspector.
- Human confirm/reject actions persisted per dataset version; recomputation preserves review decisions. Weak/ambiguous inferred links are excluded from referential-integrity scoring until explicitly confirmed.
- Account registration and sign-in with hashed passwords and signed HttpOnly session cookies when authentication is enabled.
- A private default workspace for each newly registered account.
- Project-scoped document indexing and AI chat using hybrid vector and keyword retrieval, optional reranking, read-only dataset tools and source citations.

## Frontend-to-backend flow

- API readiness: `GET /health/ready`
- CSV upload and profiling: `POST /uploads/validate` (multipart field `files`, with the signed-in user's workspace `projectId`)
- Image ZIP analysis: `POST /images/analyze` (multipart field `archive`; returns image metadata, SHA-256 duplicate groups, pHash similarity pairs and quality findings)
- Cleaned image ZIP: `POST /images/clean` (multipart fields `archive` and JSON `removePaths`; accepts only selected exact duplicate copies and returns a new ZIP)
- Project metadata: `GET /projects/:projectId` and `GET /projects/:projectId/versions`
- Version data: tables, issues, relationships and quality score endpoints under `/projects/:projectId/versions/:versionId`. The issues endpoint supports server-side `severity` and `search` query filters and returns global severity counts and pagination metadata.
- Knowledge document indexing: `POST /projects/:projectId/knowledge`
- AI chat: `POST /projects/:projectId/ai/chat` or `POST /projects/:projectId/ai/chat/stream`
- Node orchestrates persistence and calls the Python profiler at `POST /internal/profile/tables`. Python performs profiling and relationship inference; Node persists the returned results in PostgreSQL.

## Current limitations and production considerations

- A dedicated project-management interface for creating, renaming and transferring multiple projects is not currently available. Registration creates a default personal workspace.
- Existing projects created before account registration remain unowned legacy projects. They are not automatically assigned to the first registered user; see [docs/authentication.md](docs/authentication.md).
- The frontend stores the active project and dataset-version selection in browser local storage. These IDs are not authorization credentials; the API must enforce authentication and project ownership on every protected request.
- Email verification, password reset/recovery, multi-factor authentication, organization roles, invitations and audit-log screens are not implemented.
- The current IP-based authentication limiter is held in API process memory and resets when the API restarts. A shared rate-limit store is needed for multi-instance deployments.
- Relationship inference normally requires at least 20 distinct parent-key values and retains a 50% distinct-value containment floor. A conservative 3–19-value lookup exception requires at least 20 child rows, exact type compatibility, very high column-name similarity and 100% exact containment; these candidates remain weak and require manual confirmation. Coincidental overlap remains possible, and confidence is a heuristic, not a calibrated probability.
- General composite foreign-key inference is implemented for ordered 2–3 column mappings between parent/child tables, with bounded candidate search, parent-tuple uniqueness, exact tuple containment checks, partial-null handling, and ambiguity evidence. It remains conservative: minimum row/containment thresholds can miss small or dirty real-world relationships, and inferred links must be reviewed before use.
- Relationship accuracy CI uses checked-in synthetic clean, dirty and schema-drift fixtures. These metrics are regression evidence, not a claim of production accuracy. A representative Olist dataset has not been benchmarked in this repository session.
- The CI benchmark compares the feature branch with `main` on the same synthetic fixture. Python-traced memory is not process RSS and may omit native Pandas/NumPy buffers.
- Knowledge indexing is capped at 250 chunks per document by default to bound synchronous provider work; split larger documents before indexing.
- Production deployment requires HTTPS, secure cookie settings, monitoring, a shared rate limiter where applicable, and a security review. Do not expose the local preview mode with `AUTH_ENABLED=false` to the public internet.
- RAG citations and similarity scores are evidence aids, not guarantees of correctness. Verify important conclusions against the source documents and dataset.

## Tests and maintenance

From the repository root:

```bash
make test
make typecheck
```

For Node API tests and build checks:

```bash
cd backend/node-api
npm test
npm run build
```

See [docs/architecture.md](docs/architecture.md), [docs/authentication.md](docs/authentication.md), [docs/relationship-accuracy.md](docs/relationship-accuracy.md) and [backend/node-api/src/modules/ai/README.md](backend/node-api/src/modules/ai/README.md) for architecture, account security, relationship evaluation and RAG implementation details.


### Benchmark relationship inference

Measure CSV loading, profiling, and relationship inference separately on a
multi-table directory containing one CSV per table:

```bash
make benchmark-relationships
```

To benchmark another dataset or repeat the measurement more times:

```bash
backend/python-engine/.venv/bin/python evaluation/relationship_benchmark.py \
  --dataset-dir /path/to/your/csv-folder --repeat 7 --output benchmark.json
```

The report includes dataset size, per-stage timing samples and medians,
relationship evidence, and whether the output stayed deterministic across
runs. Timings are machine- and dataset-dependent; compare runs on the same
machine with the same data. Accuracy is validated separately against the
checked-in relationship ground truth by the Python profiler tests.


## Production deployment

A hardened production-only Compose stack, reverse-proxy configuration, restricted runtime database role and deployment runbook are maintained separately from the local development stack. See [docs/production-deployment.md](docs/production-deployment.md) and [`.env.production.example`](.env.production.example). Do not expose the development Compose file to the public internet.
