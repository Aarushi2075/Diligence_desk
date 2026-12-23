# Diligence Desk: developer entry points. Everything here is local and offline (fake model) unless a
# target says otherwise. Cloud targets never run from CI without the owner's approval.
SHELL := /bin/bash
export PATH := /opt/homebrew/opt/node@22/bin:$(PATH)
export PYTHONPATH := $(CURDIR)/backend:$(CURDIR)
TF ?= terraform

.PHONY: help setup dev fixtures fmt test-backend test-web test-e2e test-infra api-types check-api-types evaluate \
        smoke journey build-lambda logs scan-secrets ci clean

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-18s %s\n", $$1, $$2}'

setup: ## Install Python (uv) and web (npm ci) dependencies
	uv sync --frozen
	cd frontend && npm ci

dev: ## Local API (127.0.0.1:8000) + web (127.0.0.1:5173), fake model, synthetic seed
	./scripts/dev.sh

fixtures: ## Regenerate synthetic data rooms into .localdata/fixtures/
	uv run python -m tests.fixtures.generate --out .localdata/fixtures

fmt: ## Auto-format Python
	uv run ruff check --fix backend tests scripts
	uv run ruff format backend tests scripts

test-backend: ## Ruff + pytest (unit, integration, contracts) + >=90% branch coverage on calculations/citations/gate
	mkdir -p build
	uv run ruff check backend tests scripts
	uv run ruff format --check backend tests scripts
	uv run pytest --cov=backend --cov-branch --cov-report=term-missing:skip-covered --cov-report=json:build/coverage.json
	uv run python scripts/check_coverage.py build/coverage.json

test-web: ## ESLint + TypeScript + Vitest + production build
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build

test-e2e: ## Playwright against local services (offline, fake model)
	cd frontend && npx playwright test

test-infra: ## Terraform fmt/validate/test (mock providers, no AWS calls) + actionlint
	$(TF) fmt -check -recursive infra
	cd infra/bootstrap && $(TF) init -backend=false -input=false >/dev/null && $(TF) validate && $(TF) test
	cd infra/app && $(TF) init -backend=false -input=false >/dev/null && $(TF) validate && $(TF) test
	actionlint

api-types: ## Regenerate frontend/src/api/schema.d.ts from the API
	uv run python scripts/export_openapi.py
	cd frontend && npm run gen:api

check-api-types: api-types ## Fail if the committed generated types are stale
	git diff --exit-code -- frontend/src/api/schema.d.ts

evaluate: ## Compare runs with labelled keys (synthetic rooms, fake model). Owner mode: REPORT=... KEY=...
	@if [ -n "$(REPORT)" ]; then uv run python scripts/evaluate.py --report "$(REPORT)" --key "$(KEY)"; \
	else uv run python scripts/evaluate.py --seeds $(or $(SEEDS),1 2 3); fi

smoke: ## Post-deploy anonymous security/availability checks (no credentials, no Bedrock): WEB= API= BUCKET=
	uv run python scripts/smoke.py --web "$(WEB)" --api "$(API)" --bucket "$(BUCKET)" $(if $(WEB_BUCKET),--web-bucket "$(WEB_BUCKET)")

journey: ## Authenticated synthetic journey against a running `make dev` API (fake model, free)
	uv run python scripts/journey.py --api $(or $(API),http://127.0.0.1:8000)

scan-secrets: ## Fail on credentials or private assessment terms in publishable files
	./scripts/scan_secrets.sh

build-lambda: ## Build build/lambda.zip (arm64, python3.12)
	./scripts/build_lambda.sh

logs: ## Logs: `make logs [RUN=id]` local, `make logs ENV=aws SINCE=30m [RUN=id] [PROFILE=p]`
	@ENV=$(ENV) RUN=$(RUN) SINCE=$(SINCE) PROFILE=$(PROFILE) ./scripts/logs.sh

ci: scan-secrets test-backend test-web test-e2e test-infra evaluate build-lambda ## All suites except live tests

clean: ## Delete build and test output
	rm -rf build frontend/dist .pytest_cache .ruff_cache .coverage
