# Development

The short version is in the [README](../README.md#run-it-locally).

## Repository layout

```
apps/web      Astro SSR reader site (public, published-only)
apps/admin    React private editor (served in production under FastAPI /admin/)
apps/api      FastAPI backend: content, auth, media, editorial AI, MCP
seed/         Seed dataset, asset manifest, asset preparation script
contracts/    Frozen API contract (implementation.md) and generated contracts/openapi.json / contracts/api.d.ts
infra/        Local Docker Compose PostgreSQL service
scripts/      Local setup and start
tests/bruno/  API acceptance tests
docs/         Architecture, development, operations, deployment, performance, evidence
```

## Prerequisites

- Node `24.19.0` (see `.nvmrc`) and pnpm `10.33.4` (pinned via `packageManager` in `package.json`)
- Python `3.13.x` and `uv` for `apps/api`
- Docker, for the local PostgreSQL 18 service with pgvector
- Bruno CLI (`@usebruno/cli`, installed as a root devDependency) for API acceptance tests

## Quick setup

`pnpm local:setup` does the steps below in order: it writes `.env` with random local secrets (an existing `.env` is kept), starts PostgreSQL, migrates the development and test databases, asks for a password for a local `admin` account, loads the sample guides and builds the editor. It is safe to run again. `pnpm local:dev` then starts the API and the reader site. The rest of this page is for doing a step by hand.

## Install dependencies

```bash
pnpm install
uv sync --directory apps/api
```

## Configure environment

Copy `.env.example` to `.env` at the repo root and fill in real values (Cloudinary credentials, `ADMIN_SESSION_SECRET`, `MCP_API_KEY`, `GEMINI_API_KEY`, database password, etc.). `.env` is git-ignored; never commit it. `API_CONTENT_TOKEN`, `ADMIN_SESSION_SECRET`, `MCP_API_KEY`, Cloudinary secrets and Gemini keys are backend-only and must never appear in frontend bundles, logs, or screenshots.

## Start local PostgreSQL

```bash
docker compose -f infra/compose.yaml --env-file .env up -d
```

This starts a single PostgreSQL 18 container with pgvector 0.8.7 on loopback `127.0.0.1:${POSTGRES_PORT:-55438}` with a persistent named volume. Application and test databases (`jelajah` / `jelajah_test` by convention) are separate logical databases on the same server; `DATABASE_URL` and `TEST_DATABASE_URL` in `.env` must point at different databases so tests never touch development data.

The image changed from `postgres:18.3-alpine` on 2026-12-27. Alpine and Debian sort text differently, so do not reuse an old volume: with only sample data, remove it with `docker compose -f infra/compose.yaml --env-file .env down --volumes` (this deletes the local database) and run `pnpm local:setup` again. To keep the data, take a `pg_dump` before switching and restore it afterwards.

## Run database migrations

```bash
uv run --directory apps/api alembic upgrade head
```

## Bootstrap an admin/editor account

There is no seeded default administrator. Create the first principal explicitly:

```bash
uv run --directory apps/api python -m scripts.bootstrap --username <username> --role admin
```

Omit `--password` to be prompted interactively; the password is never printed or logged. Run again with `--role editor` for editor accounts.

## Seed illustrative content (optional, idempotent)

The photos are already on Cloudinary and listed in `seed/assets-manifest.json` (`seed/prepare_assets.py` wrote it), so no Cloudinary account is needed. An admin account must exist first.

```bash
uv run --directory apps/api python -m scripts.seed
```

This calls backend content services directly (not HTTP), publishes through the same validation as the editor UI, never resets the database, and never creates a default admin account.

## Run the apps in development

```bash
# FastAPI backend (http://127.0.0.1:8000)
# Note: `fastapi dev`/`fastapi run` mis-resolve this project's module path
# (no `__init__.py` under app/); use uvicorn directly instead.
cd apps/api && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Astro reader site (http://127.0.0.1:4321). It reads environment variables, not the .env file.
set -a; . ./.env; set +a; pnpm dev:web

# React admin editor, dev server with API proxy (not the production hosting path)
pnpm --filter admin dev
```

In production, the admin build is served by FastAPI itself under `/admin/` so cookie mutations stay same-origin; the Vite dev server above is a development convenience only.

## Build and typecheck

```bash
pnpm build     # astro build (web) + tsc -b && vite build (admin)
pnpm check     # astro check (web) + tsc -b (admin)
pnpm lint      # oxlint, whole repository
pnpm test      # Vitest: functions of the reader site and the editor
pnpm test:e2e  # Playwright and axe, needs a build and a database: tests/README.md
```

The backend has no build step. Its checks, from `apps/api`: `uv run pytest`, `uv run ruff check` and `uv run ruff format`.

One commit only changed the formatting. To skip it in blame: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

## Export the OpenAPI contract and generate frontend types

```bash
uv run --directory apps/api python -m scripts.export_openapi   # writes contracts/openapi.json
pnpm exec openapi-typescript contracts/openapi.json -o contracts/api.d.ts
```

CI fails when either file differs from a fresh export.

Frontend code must use the generated `contracts/api.d.ts`, not hand-written DTOs, once this export exists.

## Change the default sharing picture

Pages without a cover use `apps/web/public/og-default.png`. Its source is `apps/web/og/default.html`: open it in a browser at 1200x630 after `pnpm install` and save a screenshot over the PNG.

## Backend tests

```bash
uv run --directory apps/api pytest
```

Requires a migrated PostgreSQL `TEST_DATABASE_URL` (no SQLite substitution); never targets the development or production database.

## API acceptance tests (Bruno)

With a running API instance (see above), from the repo root:

```bash
pnpm api:acceptance   # cd tests/bruno && bru run --env local
```

The Bruno collection and its `local`/CI environments live under `tests/bruno/` and exercise the routes frozen in `contracts/implementation.md`, including auth, CSRF, media, editorial, and MCP boundaries. Required secrets (`API_CONTENT_TOKEN`, `MCP_API_KEY`, `JELAJAH_TEST_ADMIN_USERNAME`/`PASSWORD`, `JELAJAH_TEST_EDITOR_USERNAME`/`PASSWORD`) must be exported in the shell first and must match a *freshly bootstrapped* admin/editor pair and a backend instance started against an isolated test database — running against the development database will show unrelated failures from prior state (stale quota, pre-existing drafts), not a script defect. CI (`.github/workflows/ci.yml`) starts the API via `uv run --directory apps/api python -m scripts.run_test_harness` instead of `uvicorn app.main:app` — this swaps in a local stand-in for Cloudinary uploads and a deterministic fake Gemini client (`app/testing.py`) for the editorial routes and the editorial MCP server, so CI gets real, repeatable AI-assistant coverage (including quota-exhaustion and concurrent-lease scenarios against the real database logic) without calling the actual Gemini API.

## Search

Word search works as soon as an article is published. For articles published before the index existed, run once:

```bash
uv run --directory apps/api python -m scripts.index_search
```

Search by meaning also needs `GEMINI_API_KEY` and `SEARCH_SEMANTIC_ENABLED=true`; then run the same command to make the vectors. It can be repeated at any time and retries what failed. Measuring quality: [evals/search/README.md](../evals/search/README.md).

## Connect an AI agent (MCP)

The API exposes a Streamable HTTP MCP server at `/mcp/`. An agent can work on drafts, but it cannot publish: the server registers exactly five tools and nothing else.

| Tool | What it does |
|---|---|
| `list_drafts` | List saved drafts |
| `read_draft` | Read one draft |
| `generate_metadata` | Ask Gemini for excerpt, SEO description and tags (counts against the daily quota) |
| `apply_metadata` | Apply selected suggested fields to the draft — never to the live version |
| `read_usage` | Read today's AI quota |

There are no publish, unpublish, delete, SQL, file or environment tools. Publishing stays a human action in the editor. Every request, including `initialize`, needs the `X-MCP-API-Key` header (constant-time compared); without it the server answers `401`. Create one key per agent in the editor under "Kunci agen" (admin only). It is shown once, expires, and can be revoked. The key decides the identity, so callers cannot pick their own role. The `MCP_API_KEY` that `pnpm local:setup` writes to `.env` is an older shared key that also works.

Point an MCP client at your own deployment, for example in Claude Code's `.mcp.json`:

```json
{
  "mcpServers": {
    "jelajah-lokal": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp/",
      "headers": { "X-MCP-API-Key": "${MCP_API_KEY}" }
    }
  }
}
```

The server answers 421 when the host it is called by is not in `MCP_ALLOWED_HOSTS`; the default lists port 8000 only.

The live instance gives out no keys; run your own backend.

### Reader MCP

A second server at `/mcp-public/` lets anyone's agent search and read published guides, without a key. It is off by default. Set `MCP_PUBLIC_ENABLED=true` in `.env`, restart the API, and connect Claude Code:

```bash
claude mcp add --transport http jelajah-lokal http://127.0.0.1:8000/mcp-public/
```

Tools: `search_guides` (query of 2–80 characters) and `read_guide` (slug). The server answers 421 when the host it is called by is not in `MCP_ALLOWED_HOSTS`.

## Security notes

- Never commit `.env`, print credential values, or paste secrets into logs, issues, or screenshots.
- `API_CONTENT_TOKEN` authorizes only published-only public reads; it cannot authenticate any private route.
- An agent key can read and change the metadata of every draft. Give each agent its own and revoke it when the agent is no longer used. All clients of the older `MCP_API_KEY` share one identity.
