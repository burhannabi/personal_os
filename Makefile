.PHONY: db-up db-down db-logs up down docker-build docker-smoke api-sync api-migrate api-dev api-lint api-typecheck api-test web-install web-dev web-lint web-typecheck web-build check

db-up:
	docker compose up -d postgres qdrant --wait

db-down:
	docker compose down

db-logs:
	docker compose logs -f postgres

up:
	docker compose up -d --build --wait

down:
	docker compose down

docker-build:
	docker compose build

docker-smoke:
	./scripts/smoke-containers.sh

api-sync:
	cd apps/api && uv sync

api-migrate:
	cd apps/api && uv run alembic upgrade head

api-dev:
	cd apps/api && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

api-lint:
	cd apps/api && uv run ruff check . && uv run ruff format --check .

api-typecheck:
	cd apps/api && uv run mypy app tests

api-test:
	cd apps/api && uv run pytest -v

web-install:
	cd apps/web && npm install

web-dev:
	cd apps/web && npm run dev

web-lint:
	cd apps/web && npm run lint

web-typecheck:
	cd apps/web && npm run typecheck

web-build:
	cd apps/web && npm run build

check: api-lint api-typecheck api-test web-lint web-typecheck web-build
