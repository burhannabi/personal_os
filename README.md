# Personal AI OS

Self-hostable, local-first multi-agent Personal Knowledge & Intelligence Platform.

## Architecture Documentation

Start with [docs/architecture/README.md](./docs/architecture/README.md) for the full 7-layer architecture specification, data models, API contracts, security architecture, and 8-phase implementation roadmap.

## Phase 1 Quickstart (Backend Foundation)

1. Copy `.env.example` to `.env` if customizing credentials:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL (bound to `127.0.0.1:5432`):
   ```bash
   make db-up
   ```
3. Install Python dependencies and run database migrations:
   ```bash
   make api-sync
   make api-migrate
   ```
4. Run lint, static type checks, and tests:
   ```bash
   make check
   ```
5. Start the FastAPI server locally:
   ```bash
   make api-dev
   ```
