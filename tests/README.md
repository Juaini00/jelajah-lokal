# Bruno API acceptance collection

`tests/bruno/` is a version-controlled [Bruno](https://www.usebruno.com/) 4.4.0
collection exercising `apps/api` against `contracts/implementation.md` and the
PRD's P0 scenarios (user stories §6, T-01..T-20 in §PRD "Pengujian kontrak
kritis"). CI runs it on every pull request.

## Layout

```
tests/bruno/
  bruno.json              collection manifest
  collection.bru          shared pre-request/test hooks (per-run nonce, JSON content-type sanity check)
  environments/
    local.bru             points at http://127.0.0.1:8000, secrets from OS env
    ci.bru                same, documents the exact env var names CI must export
    harness.bru           points at the deterministic AI test-harness process (see "AI determinism" below)
  fixtures/
    sample-cover.jpg       real 640x480 JPEG for media upload tests
    invalid-not-image.txt  non-image file for upload-rejection test
  00-health/                healthz / readyz
  01-public/                published-only list/detail/categories/sitemap, query allowlist, token scoping
  02-admin-auth/             login/session/logout, CSRF + Origin checks, admin + editor principals
  03-taxonomy/               category/author CRUD (main + throwaway resources)
  04-media/                  upload (valid/invalid/no-URL-upload), list, delete
  05-articles/ (01..21)      draft CRUD, revision conflicts, publish/unpublish guards,
                              draft/published isolation, referential delete protection,
                              delete-only-when-unpublished
  06-editorial/ (01..27)     Editorial Assistant: list/usage, generate/apply contracts,
                              ownership, conflict, idempotency, cache-hit (T-04,T-09..T-15);
                              draft history, restore and preview links
  07-mcp/                    X-MCP-API-Key enforcement, five-tool allowlist, agent keys
  08-logout/                 cleanup + logout + server-side session revocation
```

Folder number prefixes (`00-`..`08-`) are the intended run order; Bruno's CLI
runner traverses a collection directory recursively in that order, and each
request's `meta.seq` fixes ordering within its folder. Requests chain state
(cookies, CSRF token, created documentIds, generate `requestId`s, revisions)
via `bru.setVar`/`bru.getVar` in `script:post-response` blocks — this is a
**stateful, sequential** collection, not independent requests; always run the
whole collection (or a whole folder) in order, never a single file in
isolation (except the handful of `GET` health/public checks).

## Running it

```sh
# from the repo root (installs @usebruno/cli as declared there)
pnpm install

cd tests/bruno
pnpm exec bru run --env local
# or, in CI:
pnpm exec bru run --env ci
```

Required OS environment variables before running (never commit real values;
`environments/*.bru` resolve them via Bruno's `{{process.env.VAR_NAME}}`
mechanism, see `vars:secret` blocks in each environment file):

| Variable | Must match |
|---|---|
| `API_CONTENT_TOKEN` | the API process's `API_CONTENT_TOKEN` |
| `MCP_API_KEY` | the API process's `MCP_API_KEY` |
| `JELAJAH_TEST_ADMIN_USERNAME` / `_PASSWORD` | a principal created via the real bootstrap CLI with `role=admin` |
| `JELAJAH_TEST_EDITOR_USERNAME` / `_PASSWORD` | a **second** principal, `role=editor`, bootstrapped owning zero articles (ownership-rejection tests in `06-editorial` depend on this) |

The API must be migrated and running at `baseUrl` (`http://127.0.0.1:8000` by
default) before invoking `bru run`.

## AI answers in tests

There is no mock flag in the application. Tests swap the Gemini client instead:

- `apps/api/scripts/run_test_harness.py` serves the real application with `FakeGeminiClient` and a local stand-in for
  Cloudinary uploads (`app/testing.py`). CI uses it, so quota, lease and idempotency behave the same on every run.
- Against `app.main:app` with real keys, the `06-editorial` requests accept `200` or `503 AI_NOT_CONFIGURED` and check
  only the shape of the answer, never its text.
- The editorial MCP server gets the same fake client. Its tools, from reading a draft to applying metadata, are tested in
  `apps/api/tests/test_mcp.py`; the `07-mcp` folder covers the keys, `initialize` and `tools/list`.

## Good to know

- Every `/api/admin/*` route checks CSRF, including `GET`, so those requests send `X-CSRF-Token` and `Origin`. Only
  `GET /api/admin/session` is exempt.
- `05-articles` creates its own category, author, media and article, so the collection passes with or without seed data.

## What this collection does not cover

- `/readyz` returning 503 with the database down.
- The daily quota limit (20 calls) and concurrent AI requests. `apps/api/tests/test_ai_limits.py` covers both.
- The quota reset at midnight UTC.
- Rendering of unsafe content in a browser. The collection only checks that no script reaches the public response.
- MCP tool calls beyond discovery.
- Some requests accept two status codes, for example `401` or `403` for a missing CSRF token.

# Browser tests

`tests/e2e/` holds Playwright tests of the built reader site and editor, with axe on each page: reading an article, filter, search, 404 and 503 pages, no JavaScript, signing in, a draft from the AI suggestion to publishing and unpublishing, a revision conflict, autosave, draft history, preview links and agent keys. They start everything themselves: the API with the fake AI client on port 8100, the reader site on 4421, and a second one without an API on 4422.

They need an empty PostgreSQL database with pgvector whose name ends in `_e2e`. They fill it and never touch another one.

```bash
pnpm exec playwright install chromium   # once; or set CHROMIUM_PATH to a Chrome that is already there
pnpm build
E2E_DATABASE_URL=postgresql+asyncpg://user:password@localhost:5432/jelajah_e2e pnpm test:e2e
```
