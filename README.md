# Personal AI OS

Self-hostable, local-first multi-agent Personal Knowledge & Intelligence Platform.

## Architecture Documentation

Start with [docs/architecture/README.md](./docs/architecture/README.md) for the full 7-layer architecture specification, data models, API contracts, security architecture, and 8-phase implementation roadmap.

## Phase 1 Quickstart

### Option A: Local Development (Hot Reload)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL (bound to `127.0.0.1:5432`):
   ```bash
   make db-up
   ```
3. Install dependencies and apply database migrations:
   ```bash
   make api-sync
   make api-migrate
   make web-install
   ```
4. Run lint, static type checks, unit/integration tests, and Next.js build:
   ```bash
   make check
   ```
5. Start FastAPI (`127.0.0.1:8000`) and Next.js (`127.0.0.1:3000`) in separate terminals:
   ```bash
   make api-dev
   make web-dev
   ```

### Option B: Full-Stack Docker Compose

Build and start `postgres`, `api` (auto-runs `alembic upgrade head`), and `web` on `127.0.0.1`:
```bash
make up
```
Run the automated containerized end-to-end smoke check:
```bash
make docker-smoke
```
Stop all containers:
```bash
make down
```
