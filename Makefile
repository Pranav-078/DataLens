.PHONY: help install install-node install-python dev down \
        test test-node test-python test-eval typecheck \
        generate-data evaluate benchmark-relationships migrate clean

help:
	@echo "DataLens — common commands"
	@echo ""
	@echo "  make install         Install Node and one shared Python environment"
	@echo "  make dev             docker compose up --build (requires Docker)"
	@echo "  make down            docker compose down"
	@echo "  make migrate         Run Prisma migrations against the running db (requires Docker)"
	@echo ""
	@echo "  make test            Run every test suite (Node + Python service + evaluation harness)"
	@echo "  make test-node       Run backend/node-api's vitest suite"
	@echo "  make test-python     Run backend/python-engine's pytest suite"
	@echo "  make test-eval       Run the evaluation harness's own pytest suite"
	@echo "  make typecheck       tsc --noEmit across backend/node-api (src + tests)"
	@echo ""
	@echo "  make generate-data   Regenerate data/clean and data/corrupted deterministically"
	@echo "  make evaluate        Run the detector evaluation harness against data/corrupted"
	@echo "  make benchmark-relationships  Measure profiling and relationship inference speed"
	@echo ""
	@echo "  make clean           Remove all generated/installed artifacts"

# ── install ──────────────────────────────────────────────────────────────

install: install-node install-python

install-node:
	cd backend/node-api && npm install

install-python:
	cd backend/python-engine && python3 -m venv .venv && .venv/bin/python -m pip install --upgrade pip && .venv/bin/python -m pip install -e ".[dev]"

# ── docker ───────────────────────────────────────────────────────────────

dev:
	docker compose up --build

down:
	docker compose down

migrate:
	docker compose run --rm --build migrate npx prisma migrate deploy

# ── tests ────────────────────────────────────────────────────────────────

test: test-node test-python test-eval

test-node:
	cd backend/node-api && npm run test

test-python:
	cd backend/python-engine && .venv/bin/python -m pytest -v

test-eval:
	cd backend/python-engine && PYTHONPATH=../.. .venv/bin/python -m pytest ../../evaluation/tests -v

typecheck:
	cd backend/node-api && npx tsc -p tsconfig.json --noEmit

# ── data / evaluation ────────────────────────────────────────────────────

generate-data:
	backend/python-engine/.venv/bin/python data/generators/make_clean_data.py
	backend/python-engine/.venv/bin/python data/generators/corrupt_data.py

evaluate:
	backend/python-engine/.venv/bin/python evaluation/detector_eval.py

benchmark-relationships:
	backend/python-engine/.venv/bin/python evaluation/relationship_benchmark.py --dataset-dir fixtures/data/v1_clean --repeat 5

# ── cleanup ──────────────────────────────────────────────────────────────

clean:
	rm -rf backend/node-api/node_modules backend/node-api/dist
	rm -rf backend/python-engine/.venv backend/python-engine/.pytest_cache
	rm -rf .venv .pytest_cache
	rm -rf data/clean/*.csv data/corrupted/*.csv data/corrupted/ground_truth.json
	rm -rf evaluation/results/*.json
