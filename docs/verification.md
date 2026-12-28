# Verification record

This is the record of the first full check on 2026-10-07 (UTC), made on a local machine before the site went live later that day. It is kept because it documents real bugs and their causes. Section 10 lists what has been checked since.

Environment: local development (macOS, Docker Desktop 28.4.0, Node 24.19.0, pnpm 10.33.4, uv 0.11.21, Python 3.13.14). Every result below was observed directly; nothing is inferred.

## Runtime versions actually exercised

- PostgreSQL 18.3-alpine, isolated Docker Compose service, persistent named volume, loopback port 55438.
- FastAPI (`fastapi[standard]==0.142.2`), SQLAlchemy 2.1.3 (async, asyncpg 0.32.0), Alembic 1.20.0, Pydantic v2, google-genai 2.28.0, cloudinary 1.46.3, mcp 2.3.0, pwdlib[argon2] 0.3.1.
- Astro 7.3.6 with `@astrojs/node` 11.1.7 (standalone adapter, SSR, `output: 'server'`).
- React 19.2.8 / Vite 8.3.0 admin, built and served same-origin from FastAPI at `/admin/`.
- Gemini model: `gemini-3.5-flash-lite` (verified available via official `google-genai` `models.get` call with the supplied `GEMINI_API_KEY`; standard API-key auth, no gateway/header forwarding needed).
- Bruno CLI 4.0.0 (`@usebruno/cli`).
- An automated Chromium browser (see §6 for a limitation of that tool).

## 1. Backend unit/integration tests

`uv run pytest` inside `apps/api`, against the real isolated `TEST_DATABASE_URL` (separate PostgreSQL database, not a mock): **7/7 passed**. Covers draft lifecycle/publish guard, stale-revision 409, editor ownership 403, delete-unpublished-draft, generate+apply roundtrip via the dependency-injected `FakeGeminiClient` test harness, short-body rejection, AI-not-configured rejection.

## 2. Bruno acceptance collection

`tests/bruno/` run with `pnpm exec bru run --env local` against the real `apps/api` app started via `scripts/run_test_harness.py` (real FastAPI app, real isolated PostgreSQL, only the Gemini client dependency-overridden with a deterministic fake so the 20/day quota boundary is provable without spending real provider quota).

Final run: **86/86 requests passed, 145/145 tests, 120/120 assertions.** Covers: health/readiness; public list/detail/categories/sitemap with query allowlist and public-token scoping; admin login/CSRF/logout and bad-Origin rejection; article draft CRUD, publish/unpublish guards, draft/published isolation, referential delete protection (category/author/media); Editorial Assistant generate/apply with ownership, conflict (`ARTICLE_CHANGED`), idempotency (same-key dedup, cache-hit, identical-payload replay success, incompatible-payload replay conflict); MCP missing/wrong-key rejection, public-token rejection, valid-key initialize, five-tool allowlist.

### Real bugs found and fixed during this run (backend `apps/api/app`)

1. **Idempotent apply replay was broken.** `services/editorial.py:apply()` only accepted `status == 'succeeded'`; after the first successful apply the status becomes `applied`, so every subsequent identical-payload replay incorrectly returned `409 IDEMPOTENCY_CONFLICT` instead of the required idempotent `200` success. Fixed by adding an explicit `applied`-status branch that compares the replay payload against the stored `applied_payload` and returns the original response on match, `409` only on a genuine mismatch.
2. **Referenced-row deletes silently "succeeded" without actually deleting.** `delete_category`/`delete_author`/`delete_media` called `db.delete(row)` but never `db.flush()`; the FK `RESTRICT` violation only surfaced at the implicit commit inside `get_db()`'s post-`yield` phase, by which point the route handler had already returned its `200` response body. The row was never actually removed and the client was told `deleted: true` for an operation that failed. Fixed by adding an explicit `await db.flush()` immediately after each `db.delete()`, inside the route handler's own execution, so the real `IntegrityError` → `409 RELATION_REFERENCED` path fires before any response is constructed. Verified directly against PostgreSQL: before the fix, the category row was provably still present after a `200 {"deleted":true}` response; after the fix, the same request correctly returns `409`.
3. **Generate dedup/cache-hit branch required an unchanged fingerprint.** `services/editorial.py:generate()`'s idempotency-key replay path only returned the cached terminal result when `existing.revision_fingerprint == fingerprint` (current). Since a successful `apply()` legitimately changes the article (and therefore its fingerprint), replaying the *same* `idempotencyKey` after a successful apply incorrectly fell through to `409 IDEMPOTENCY_CONFLICT` instead of the contractually required "same key → same result, no new generation" behavior. Fixed by returning the cached/terminal result unconditionally for `status in ('succeeded', 'applied')`, and returning the *stored* `revisionFingerprint` from generation time (not a freshly recomputed one) so later `apply()` conflict checks remain correct.
4. **MCP server never started its session manager.** `app.main` mounted the MCP sub-app without wiring `mcp.session_manager.run()` into the FastAPI app's lifespan. Every MCP POST past the API-key check crashed with `RuntimeError: Task group is not initialized. Make sure to use run().` — meaning the entire protected MCP server was non-functional despite passing the auth gate. Fixed by giving `app.main:create_app()` an explicit `@asynccontextmanager` lifespan that runs `async with mcp.session_manager.run(): yield` when `MCP_ENABLED` is true. Verified: `initialize` now returns `200` with real server capabilities, `tools/list` returns exactly the five allowlisted tools.
5. **Static admin mount pointed at the wrong path.** `ADMIN_DIST = Path(__file__).resolve().parents[3] / 'admin' / 'dist'` resolved one directory too high (to `jelajah-lokal/admin/dist` instead of `jelajah-lokal/apps/admin/dist`), so the built admin UI silently never mounted at `/admin`. Fixed the `parents[]` index; `/admin/` now serves the real built React app (verified `200` + correct HTML/asset loading in the browser).
6. **Admin frontend CSRF/Origin bugs** (`apps/admin/src/api.tsx`, `apps/api/app/deps.py`) — see §4 below; these were caught only through real browser testing, not curl/Bruno (which always set an explicit `Origin` header, masking the bug).

### Bruno-collection fixture bugs found and fixed (not app bugs)

Several `.bru` request fixtures used schema-invalid or ambiguous test data that were corrected to match the frozen contract exactly: `idempotencyKey` values must be real UUIDs (fixed string-suffixed keys → generated UUIDv4 per named purpose); a draft-mutation step overwrote the entire draft body via PATCH's full-replace semantics, leaving it too short for the next generate call (fixed by resending a complete valid body); two apply-conflict fixtures used excerpt/metaDescription values shorter than the 50/70-character minimums (fixed lengths); a stale-revision test used `revision: 0`, which the `ge=1` schema constraint rejects before the conflict-detection logic ever runs (fixed to a schema-valid but genuinely mismatched revision); the "raw Strapi filter" test asserted a hard `400` for an unknown query parameter, which is stricter than the actual (and sufficient) contract — FastAPI safely ignores unrecognized query parameters rather than ever applying them as a hidden filter, so the test was corrected to assert that safety property instead of an unspecified rejection status; the MCP `tools/list` test incorrectly expected `application/json` instead of the correct `text/event-stream` Streamable HTTP content type, and was missing the `Mcp-Session-Id` header chained from `initialize` (both fixed).

## 3. End-to-end application smoke (real services, real browser)

All of the following were executed against the actually running `apps/api` (dev PostgreSQL database `jelajah`), `apps/web` (Astro SSR), and `apps/admin` (built, served by FastAPI), via direct HTTP calls and an automated Chromium browser.

1. **Draft creation → 404 publicly.** New draft article created via the real admin API; its slug returned `404` from both `/api/public/articles/{slug}` and the Astro SSR `/panduan/{slug}` route.
2. **Real Gemini generation.** `POST /api/admin/editorial/generate` against the actual `gemini-3.5-flash-lite` model (no mock) via the real admin UI (screenshot: `docs/verification-shots/admin-assistant-generated.png` capturing the live "Menghubungi Gemini..." pending state, and `admin-assistant-result.png` showing the real returned excerpt/metaDescription/4 tags). One borderline non-deterministic response was correctly rejected as `INVALID_AI_OUTPUT` without an automatic retry (as required); a fresh request with a new idempotency key succeeded. Quota counter advanced from 2/20 → 3/20 and was reflected live in the UI badge.
3. **Review, edit, apply.** Applied the real generated excerpt/metaDescription/tags to the draft via the actual UI (`admin-assistant-applied.png`); draft revision correctly advanced (`Draft r1` → `Draft r2`) while the **published** `Live r1` marker stayed unchanged — proving the apply call only ever touches the draft.
4. **Explicit publish.** `POST /api/admin/articles/{id}/publish` with the current revision; article became visible on `GET /api/public/articles/{slug}` (200, correct excerpt/metadata), in `/api/public/sitemap-entries`, and on the Astro SSR detail page — all on the next request, no rebuild.
5. **Unpublish.** `POST /api/admin/articles/{id}/unpublish`; the same three surfaces (public API, sitemap, Astro SSR) correctly returned `404`/excluded it on the next request.
6. **Restart persistence.** Backend process killed and restarted; `GET /healthz` and `/readyz` returned `200` immediately, and all previously seeded/published content was still present and correctly served — proving PostgreSQL + Cloudinary persistence survives an application restart, not just in-process state.
7. **Real 503.** Backend process stopped while the Astro frontend stayed up; `/` returned `503` with the honest `"Panduan belum dapat dimuat."` message (no fallback/fake content). Backend restarted; `/` returned `200` again on the next request.
8. **Category filter (native GET form, no client JS logic required).** Confirmed via direct `curl` against the live Astro SSR route (`GET /panduan?kategori=kuliner`): exactly 1 of 5 articles returned, matching the Kuliner category; unfiltered `GET /panduan` correctly returns all 5. The rendered `<select>`'s selected option is set server-side from the query string.
9. **SEO/initial HTML.** `curl` (no JS) of a published article detail confirmed, in the initial response: unique `<title>`, `<meta name="description">`, absolute `<link rel="canonical">`, complete OG tags including a real Cloudinary image URL. `GET /sitemap.xml` returned only published article URLs plus the three static pages, with real `lastmod` timestamps, no draft/localhost/staging/filter-parameter URLs.
10. **Draft isolation (API + ownership + CSRF) via real admin login.** Logged into the real admin UI in the browser with a privately bootstrapped `dev-admin` account; `GET /api/admin/editorial/articles` initially failed with a real bug (see §4), fixed, then correctly returned all 6 real drafts (5 published + 1 private draft) with live/draft revision badges matching the database.

## 4. Real bugs found only through real browser testing (not curl/Bruno)

Two further genuine bugs were caught only because a real Chromium instance was driven end-to-end; neither was visible via `curl` or the Bruno collection, both of which always attach an explicit `Origin` header that masked the issue.

1. **Admin frontend never sent `X-CSRF-Token` on GET requests.** `apps/admin/src/api.tsx`'s fetch wrapper only attached the CSRF header for non-GET/HEAD methods, but the backend's `require_csrf` dependency is applied router-wide to every `/api/admin/*` route including reads. Real effect: the entire admin UI was unusable past login — every list/detail GET returned `403 FORBIDDEN`. Fixed by sending the token on every request when available, matching the backend's intended contract.
2. **Backend `require_csrf` hard-required an `Origin` header, which real Chrome omits on same-origin GET fetches.** Real Chromium does not send an `Origin` header for simple same-origin `fetch()` GET requests (only for cross-origin or state-changing requests) — this is standard browser behavior, not a bug in Chrome. `apps/api/app/deps.py:require_csrf` treated a missing `Origin` as an automatic `403`, which broke every legitimate same-origin GET from the real admin UI even after fix (1) above. Confirmed by replaying the exact browser-captured cookie + CSRF token via `curl` with an explicit `Origin` header (succeeded, `200`) versus the real browser's request (failed, `403`, header genuinely absent per Chrome DevTools Protocol network capture). Fixed by falling back to a `Referer`-prefix check when `Origin` is absent, matching standard CSRF-defense practice; state-changing requests (which Chrome does send `Origin` for) are unaffected.

After both fixes and a cache-busted reload, the real admin UI correctly listed all 6 articles, opened the real structured block editor with real content (`admin-editor2.png`), and completed the full generate → review → apply flow described in §3.

## 5. Public frontend screenshots (real running application)

Captured with the automated browser against the actual live Astro SSR server (not the design mockups): `docs/verification-shots/desktop-home.png` (homepage, about 1103px wide), `admin-login.png`, `admin-dashboard-fixed.png`, `admin-editor2.png`, `admin-assistant.png`/`-generated.png`/`-result.png`/`-applied.png`. No secrets are visible in any image (verified by inspection).

## 6. Viewport limitation of the test browser

The browser tool reported a 390px viewport but kept drawing the real window of about 1103px, in two separate tabs. No phone or tablet screenshot of the running application was therefore taken on that day. The CSS came unchanged from design files that had been checked at 1440, 768, 390 and 360px.

## 7. JavaScript-disabled reading

Confirmed without any JavaScript execution: every `curl` call in §3 (items 8, 9, and the draft-404 check) hits the real server and renders complete HTML/content without a browser. The native `<select>`+`<button type="submit">` category filter form (`method="get"`, `action="/panduan"`) was inspected directly in the rendered HTML and functions as a standard HTML form — confirmed functionally via direct query-string `curl` requests rather than via a browser JS-disabled toggle. The application's query handling is entirely server-side regardless (no client JS filters the list), so this check is equivalent in outcome.

## 8. What had not been verified on that day

- Phone and tablet widths of the running application (see §6), and Lighthouse.
- The production deployment, which happened later the same day (see `docs/deployment.md`).
- The official `mcp` Python SDK's high-level `Client` convenience class (v2.3.0) was not used for a client-side smoke test; MCP protocol behavior (key gating on initialize/discovery, exact five-tool allowlist, Streamable HTTP session semantics) was instead verified directly via raw JSON-RPC calls against the real server (the same server the SDK's own `mcp.server` implementation processes) and via the Bruno `07-mcp` folder, which construct genuine protocol-level requests/session headers.

## 9. Post-delivery fix: critical data-loss bug reported by the owner (2026-10-07, later same day)

After initial delivery, the owner reported hands-on use of the real admin UI: articles could not be created/published properly, "every error replaces all input," the select styling looked unpolished, and the sidebar did not stay in place while scrolling. Each was reproduced and root-caused directly, not assumed:

**Critical: `Articles.tsx`'s `save()` silently wiped untouched fields on every save.** The function computed a diff (only fields that changed from the last-saved snapshot) and sent only that diff in the PATCH body. But every `WritingFields` schema field has an empty default (`title: str = Field(default='')`, `body: list[Block] = Field(default_factory=list)`, etc.), and `update_draft` does an unconditional `article.draft = draft_data` using the full `ArticlePatch.model_dump()` — so any field omitted from a given save's diff was overwritten with its empty default. Live evidence of the damage was found in the owner's own test database: a draft titled "random" with 0 body blocks and no category, created exactly by this mechanism. Root cause confirmed, then fixed by sending the complete current writing-fields snapshot on every save (matching the backend's actual full-replace contract) instead of a diff. **Verified by direct API replay matching the fixed frontend's exact payload shape**: edited only the title field, body (8 blocks)/category/excerpt/metaDescription all survived; a subsequent publish call then succeeded (`200`, real `publishedRevision` set) on a draft that had previously been impossible to publish because the diff-based bug had progressively emptied its required fields. The two corrupted test drafts were deleted.

This also explains "cannot publish" and "every error replaces all input" as the same root cause, not literally input-replacement-on-error: each *successful* save (not an error) was the thing destroying previously-saved data, which then made publish validation fail (missing body/category/etc.), which looked indistinguishable from data loss "on error" to the user experiencing it.

**Sidebar scroll.** `.admin-nav` had no `position` set inside a `display:grid` shell, so it scrolled away with the (much taller) editor panel instead of staying put. Fixed with `position:sticky; top:0; height:100vh; overflow-y:auto` on the nav, `align-items:start` on the grid shell.

**Select styling.** Base `select` elements used unstyled native browser chrome. Fixed with `appearance:none` plus a custom SVG chevron, hover/disabled states, matching the rest of the design system.

**Verification method for this fix:** `tsc -b` and `vite build` both clean (zero errors) after the change; the core data-loss fix was verified via direct HTTP replay of the exact payload shape the fixed React code now sends (the most reliable verification path available; the sidebar/select CSS changes are standard, broadly-supported properties verified correct by code review and a clean build, not independently screenshotted after the fix).

## 10. Checked since (2026-12-27)

| Check | Result |
|---|---|
| Production, 20 visits in a row to `/`, `/panduan` and an article | All 200, p75 time to first byte 0.07–0.08 s ([performance.md](performance.md)) |
| Lighthouse mobile on the same pages | [performance.md](performance.md) |
| Backend tests | 58 passed |
| Reader site tests | 35 passed |
| Bruno, with the CI test doubles | 88 requests, 148 tests, 123 assertions passed |
| axe-core 4 (WCAG 2.0 to 2.2 A and AA, plus best practices), ten reader pages at 360 and 1280px | No violations. Before: the site name's label did not match its text |
| The same on the editor: sign-in, lists, article, dialog (light), light and dark | No violations. Before: contrast, unnamed progress bar, two main landmarks |
| Reader pages at 320, 360, 390, 640 (1280 at 200% zoom) and 768px; editor at 320, 390 and 640px | No horizontal scroll |
| Keyboard: skip link, chips, table of contents, page change, toolbar, dialog | Focus lands on the new page; Escape closes the dialog and returns focus |
| Reader site against the API release before the tag pages | Everything works without counts and tag links; tag pages are 404 |
| Reader site with the API switched off | 503 on every page, feed and sitemap |
| Content-Security-Policy, browser crawl of the site and the editor | No violations |
| How-it-works page at 320, 360 and 1280px, with and without JavaScript | No horizontal scroll; the demo completes all three steps, and shows its text without JavaScript |

Not checked: real Gemini, real uploads and real error tracking with the December backend changes; screen readers.

## 11. Reader search and reader MCP (2026-12-27)

| Check | Result |
|---|---|
| Backend tests, on pgvector 0.8.7 and PostgreSQL 18 | 85 passed |
| Reader site tests | 45 passed |
| Bruno, with the CI test doubles | 90 requests, 151 tests, 126 assertions passed |
| Migration 0003 up, down to 0002, and up again on an empty database | Passed |
| `/panduan` and `/cari` (results, nothing found, invalid) at 360 and 1280px | No horizontal scroll |
| axe on `/panduan` and `/cari` (empty, results, nothing found, invalid) at 360 and 1280px | No violations |
| Search from the box on `/panduan`, then opening the first result | Lands on the matching section |
| Claude Code connecting to a local `/mcp-public/` | Connected |
| Editorial `/mcp/` with a valid key, on a host listed in `MCP_ALLOWED_HOSTS` | 200. It was 421 before the fix: the server ignored the setting and only accepted localhost |
| Quality on 60 questions, words only | [evals/search](../evals/search/README.md) |

Not checked: real Gemini embeddings, so neither the quality nor the threshold of search by meaning; the migration and pgvector on Neon; either MCP server on FastAPI Cloud.

## 12. Tests and CI (2026-12-27)

| Check | Result |
|---|---|
| `ruff check` and `ruff format --check` | No findings. Before: 146 findings, 47 files unformatted |
| `oxlint --deny-warnings`, whole repository | No findings. Before: 9 warnings, admin only |
| Backend tests | 116 passed (85 before) |
| Vitest, reader site and editor | 119 passed (45 before, reader site only) |
| Playwright with axe, 1280px | 14 passed. The first runs found four faults, now fixed: saves refused after a title change on a just-published article, an unlabelled field, a link whose label did not match its text, and a skipped heading level. A run in CI found a fifth: the API answered before its database commit, so the editor could load the old draft right after applying AI suggestions |
| Bruno 4.4.0 | 90 requests, 151 tests, 126 assertions passed |
| Known vulnerabilities in installed packages | JavaScript: 56 before, 3 moderate left (build time only). Python: 52 before, 1 left, in a Pillow function the app does not use, without a fixed release |
| gitleaks on all history | Nothing. Two false alarms are listed in `.gitleaksignore` |
| Smoke test against the live site | Passed |

Not checked: the editorial AI evaluation with real Gemini; the smoke test started by a Vercel deploy, which only works once the workflow is on `main`.

## 13. Draft history, preview and agent keys (2026-12-28)

| Check | Result |
|---|---|
| Backend tests | 130 passed (116 before) |
| Vitest, reader site and editor | 130 passed (119 before) |
| Playwright with axe, 1280px | 17 passed (14 before) |
| Bruno 4.4.0 | 103 requests, 169 tests, 147 assertions passed |
| Migration 0004 up, down to 0003, and up again on an empty database | Passed, and the models match the schema |
| Two saves at the same instant with the same revision | One is saved, the other gets 409. Before the row lock both answered 200 and one was lost |
| Autosave after someone else saved | Their version stays, the text on screen stays, and the editor asks to review |
| Preview page | 200 with `no-store`, `noindex, nofollow` and `no-referrer`; 404 with a changed token; the article address itself stays 404 |
| Revoked, expired and wrong agent keys | 401 |

Not checked: migration 0004 on Neon, preview links between the production API and Vercel, and a real agent moving from the shared key.
