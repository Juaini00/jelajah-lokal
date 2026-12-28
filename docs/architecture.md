# Architecture

## Scope and source precedence

Jelajah Lokal is an Indonesian editorial travel-guide application: Astro SSR for readers, React for the private editor, FastAPI for content/authentication/editorial/MCP, PostgreSQL for persistence, Cloudinary for raster media, and the official Google Gemini SDK for metadata suggestions. There is no Strapi runtime, reader chatbot, public registration, autonomous publication, or paid-provider fallback.

The owner's updated FastAPI architecture in PRD sections 9 and 29.1 supersedes historical Strapi terminology. `contracts/implementation.md` freezes the API/body/authentication boundary. Generated `contracts/api.d.ts` comes from the backend OpenAPI document; it is not an independent schema. Engineering documents are English; application copy is Indonesian. Actual execution evidence belongs in `verification.md`, not in architectural claims.

## Concrete legacy-to-FastAPI mapping

| Legacy PRD concept | Current implementation boundary |
| --- | --- |
| Strapi Content Manager | React admin under `/admin/`; authenticated `/api/admin/articles`, categories, authors, and media routes |
| Document Service / stable document IDs | Shared SQLAlchemy content services and UUID `documentId`; camelCase REST DTOs validated by Pydantic |
| Draft & Publish / native publish button | Mutable saved draft plus structural published snapshot; explicit revision-checked `POST .../publish` and `.../unpublish` |
| Strapi administrator/editor roles | Private principals with Argon2 password hashes; revocable server-side sessions; admin-all/editor-owned article permissions |
| Plugin Editorial Assistant | React review interface and `/api/admin/editorial/{articles,usage,generate,apply}` calling shared editorial services |
| Media Library | Authenticated multipart uploads, Cloudinary SDK, persisted media metadata and reference-protected deletion |
| Strapi frontend API token | Separate `API_CONTENT_TOKEN`, accepted only by the published-only `/api/public/*` read API |
| Plugin/service automation | Official MCP Streamable HTTP `/mcp`, protected on every protocol request, using the same service layer |

No native-Strapi claims or compatibility aliases are needed: callers use the FastAPI contract directly.

## Request flow and ownership

```text
Reader -> Astro server -> published-only FastAPI API -> PostgreSQL
Reader browser -> Cloudinary HTTPS delivery
Editor -> FastAPI-served /admin/ -> cookie-authenticated REST -> shared services
Authorized MCP client -> /mcp -> principal of its key -> shared services
Editorial services -> persisted reservation/lease -> Gemini -> validated result
```

Astro holds the content read token on the server only. Its initial HTML contains titles, canonical/OG/Twitter metadata and escaped JSON-LD. All content routes are SSR; API outages produce genuine 503 pages instead of seed-fixture fallbacks. Public routes are `/`, `/panduan`, `/panduan/{slug}`, `/tentang`, `/sitemap.xml`, `/robots.txt`, and `/healthz`. Category filtering uses a native GET form and pagination preserves the category. Drafts never enter the dynamic sitemap.

### Reader-site caching and retries

Until 2026-12-27 every page was `no-store`, so each visit depended on the API and the database being awake. Complete public pages are now cached by the Vercel CDN: fresh for 60 seconds, then served stale for up to 5 minutes while Vercel refreshes them in the background. A page opts in only after it has rendered complete content (`Astro.locals.cacheable`, applied in `src/lib/server/cache.ts`), so errors, invalid queries and pages with a missing section stay `no-store`.

- **Withdrawing an article** relies on this lifetime, not on a purge. An unpublished article disappears from the CDN within 6 minutes. A browser that already loaded it can reuse its own copy for 30 seconds more. Purging by tag would be faster, but the backend would have to hold a Vercel access token and a failed purge would still need the lifetime as a fallback.
- **A visit after a longer quiet period still reaches the API.** The CDN cache is also separate per region, so it does not hide a cold start from the first visitor in a region.
- **The 30-second browser lifetime** lets a click reuse the page that was prefetched on hover. With `no-store` or `max-age=0`, Chromium fetched the page twice.
- **Retries:** Astro repeats a failed `GET` once, after 150–300 ms, for network errors, timeouts, 502, 503 and 504 only. All API calls of one page share an 8-second budget, far below Vercel's 300-second default function limit. Each failed attempt is logged with its number, duration and error code, never with the token.

### Categories, tags and canonical addresses

- **Categories have their own pages** (`/kategori/{slug}`) instead of a filter whose canonical address was `/panduan`. A category is a real subject with a description, so it is worth indexing, and the chips are plain links that work without JavaScript. Old `?kategori=` links redirect permanently.
- **A tag has a page only when at least two published articles use it.** With one article the page would repeat that article. The API decides this, so articles, tag pages and the sitemap cannot disagree. Tags are matched by slug, so "Pasar Pagi" and "pasar pagi" are one tag.
- **Every page of a list is canonical to itself.** Page 2 shows other articles than page 1, so pointing it at page 1 hid them from search engines.

The production admin is served by FastAPI so cookie mutations remain same-origin. A separate Vite development server uses its API proxy; it is not a production hosting boundary. Public author profiles are independent of private login identities.

## Structural publication isolation

An article has a mutable draft revision and a separately stored published representation. The published snapshot contains title, slug, blocks, excerpt, SEO, tags, source information, public timestamps, and resolved category/author/cover values. It is not just a `publishedAt` flag over mutable draft fields. Later edits to draft, taxonomy, author, media associations, or AI metadata cannot leak into the live representation.

Draft creation permits incomplete writing. Save accepts the expected revision and rejects stale writes with `409 ARTICLE_CHANGED`. Publish locks/validates the complete current draft and atomically replaces the snapshot; required relations, safe cover, alt text, >=150 meaningful words, and field limits must pass. Published slugs cannot change in P0. Operational claims require a genuinely checked date; sample content must not fabricate one. The article keeps the date of its first publish (`first_published_at`); readers see it as the publication date and lists sort by it, while each publish moves `updatedAt`. Unpublishing and publishing again keeps the first date, because the guide was already public then. Dates set by migration 0002 come from the snapshot that was live at that time. Earlier snapshots were deleted on each republish, so for those guides the real first date may be older. Unpublish removes the snapshot from the API at once and from cached reader pages within the limit described above. Draft-only/nonexistent slugs return the same public 404. Only unpublished articles may be deleted. Relations referenced by either a draft or a snapshot remain protected from deletion.

## Draft history, activity and preview

- **Every change adds one row** to `draft_events`, in the same transaction: who (person or agent), when, what, and the full draft if its content changed. Full versions instead of differences: a draft takes about 2–4 KB, so restoring stays one simple read. There is no automatic cleanup.
- **Autosaves by one person within 10 minutes become one version**, so a writing session does not bury the versions made on purpose. Content that existed before migration 0004 is kept as a "before history" version at the first change.
- **Restoring writes an old version as a new draft revision** of the same article. It never publishes, keeps the current address, and leaves out a category, author or photo that no longer exists (the editor is told). It needs the current revision, like every save.
- **Deleting an article deletes its versions**, because the text should be gone. The activity log keeps the line with title, person and time.
- **Saves lock the article row** before comparing revisions. Without the lock, two saves in the same instant both succeeded and one was lost.
- **Autosave** runs 5 seconds after the last key press and at least every 30 seconds while typing. It sends the revision it started from. If someone else saved in between, it stops, keeps the text on screen, and asks the person to review. It never publishes.
- **Preview links** open `/pratinjau/{token}` on the reader site, drawn by the same component as a published guide. The token holds the article ID and an expiry one hour ahead, signed with a key derived from `ADMIN_SESSION_SECRET`; nothing is stored. The page is `noindex`, `no-store` and `no-referrer`. Anyone with the link can read the draft, including later saves, until it expires. One link cannot be revoked; changing `ADMIN_SESSION_SECRET` ends all of them. The link appears in the reader host's request logs.

## Rich-block API (body schema version 1)

`body` is a structured `Block[]`, not arbitrary HTML. Text inlines are `{type:"text",text,bold?,italic?}`; links are `{type:"link",url,children:TextInline[]}`. Blocks are paragraph, heading (level 2 or 3), quote, ordered/unordered list (`items:Inline[][]`), and image (`mediaDocumentId`, `alt`, optional `caption`). Public detail image blocks additionally resolve safe media values for rendering.

Only HTTP(S) links without credentials are allowed. No executable markup, raw HTML, arbitrary upload URL, or browser-supplied Cloudinary credential is accepted. Body text is limited to 20,000 Unicode code points. Frontend text rendering and metadata/JSON-LD escaping are still necessary: schema validation is not permission to inject HTML. Source links contain a label, URL and nullable real access date. The complete DTOs and field lengths are in the frozen contract and backend OpenAPI.

Public articles support `page` (1–1000), `pageSize` (1–12), category slug and featured filter; unknown query parameters are rejected with 400. Lists sort by publication time descending, then document ID. Public DTOs omit ownership, private account data, draft revisions and editorial history. The error envelope is `{error:{code,message,requestId,retryable}}`; malformed mutations return 422 and revision conflicts 409.

## Authentication and authorization boundaries

| Credential | Accepted use | Explicitly not accepted |
| --- | --- | --- |
| `API_CONTENT_TOKEN` bearer token | Published public API, from Astro's server | Private drafts, admin mutations, media uploads, editorial requests, MCP |
| Opaque HttpOnly session cookie | Private REST with current principal/role permissions | MCP identity or browser-stored long-lived credentials |
| Session-bound `X-CSRF-Token` | Every `/api/admin/articles`, `/api/admin/categories`, `/api/admin/authors`, `/api/admin/media` and `/api/admin/editorial/*` request — enforced router-wide, including plain `GET` reads, not only mutations — plus `POST /api/admin/logout`, all with an approved `Origin` | Replacement for session authentication; `POST /api/admin/login` and `GET /api/admin/session` (no session/CSRF token exists yet or is only being read) |
| Agent key (or the older shared `MCP_API_KEY`) in `X-MCP-API-Key` | Every `/mcp` request, including initialize/discovery | REST login/publication, caller-selected roles |
| Signed preview token in a link | Reading one saved draft on the reader site, for one hour | Any other draft, any change |
| None | `/mcp-public` when switched on: published guides, read only | Drafts, any editorial tool |
| Cloudinary/Gemini/database/session secrets | Backend or provider secret stores | Public-prefixed env values, frontend bundles, logs or screenshots |

Login is limited to 5 failures per 15 minutes per username and per address, counted in PostgreSQL (`login_throttles`) under keyed hashes, so no address or username is stored there. The attempt is counted before the password is checked, so parallel attempts cannot slip past. A browser that has signed in before carries a signed device cookie and is counted on its own: someone who keeps failing with the owner's username cannot lock that browser out. A new browser can be blocked while such an attack lasts, and at most 15 minutes after it. The address is used only when `CLIENT_IP_HEADER` names a header the hosting proxy always overwrites; otherwise all visitors would share the proxy's address, so only the username limit applies.

Login requires an explicitly allowed origin; `GET /api/admin/session` only requires the session cookie, since it is how a client first learns its `csrfToken`. Every other `/api/admin/*` request — including plain `GET` list/detail reads under articles, categories, authors, media, and editorial, not only `POST`/`PATCH`/`DELETE` mutations — requires both an allowed exact origin and the session-bound `X-CSRF-Token`, enforced as a router-level dependency rather than per-mutation. Production/staging use HTTPS, `Secure`, `HttpOnly`, `SameSite=Strict` cookies and enforced expiry. Logout revokes the database session. Private bootstrap creates named admin/editor accounts; there is no seeded default administrator or public registration. Admin can access all articles; editors only their owned articles, with permitted taxonomy/media management. Permissions are checked by services as well as routes, including request ownership at apply time.

**Decision, 2026-12-28:** at the owner's request, keys per agent replace the one shared key of PRD section 9.5.

MCP exposes exactly `list_drafts`, `read_draft`, `generate_metadata`, `apply_metadata`, and `read_usage`. It has no publish, unpublish, delete, SQL, filesystem, environment, schema or secret tools. The key is checked on every request, before protocol/tool handling. Each agent has its own key and its own principal, so the activity log names it and its editorial requests are its own. The database holds only a SHA-256 hash (the keys are 256 random bits, so a slow password hash adds nothing), a short hint, the expiry (at most 365 days), the last use and the revocation time. Revoking works from the next request. All agents have the same rights: the five tools on every draft. `MCP_API_KEY` is the older shared key. It still works while it is set, with one identity for all its clients; leave it empty to accept agent keys only ([how to move](operations.md#move-from-the-shared-mcp-key-to-agent-keys)).

## Persistent AI workflow and failure semantics

Generation reads saved draft state, not unsaved DOM content. Requests accept only article ID plus idempotency key. It generates excerpt, SEO description and suggested tags—not travel facts or article bodies—and never saves/publishes the article. Review permits editing and selecting individual fields before a separate apply action.

Guards persist in PostgreSQL: principal-scoped unique editorial request keys; provider/UTC-day quota rows; a singleton global lease; and validated cache entries keyed by normalized complete input, model, Indonesian language, prompt version and schema. Defaults bound generation to 20/day, one global generation, 2,000 full-input tokens, 500 output tokens, 5-second token-count timeout, 30-second generation timeout, 60-second lease and seven-day cache TTL. Before reservation, validate at least 100 meaningful words and the 7,000-character precheck; the official token-count call includes instructions/schema. Never silently truncate.

Acquire the lease and reserve quota atomically, commit the running request before HTTP, and release using ownership/fencing so an old worker cannot release a new lease, store its result or fill the cache. No database transaction remains open during provider HTTP. A slot remains consumed when a call may have happened, including timeout, invalid response or crash. SDK/application generation retries and repair calls are disabled. Provider failures are classified by exception type and HTTP status, never by message text. Blocking work (Argon2, image decoding, the Cloudinary SDK) runs in worker threads and Gemini uses the async client, so one slow call does not hold up other requests. Repeating a key cannot cause another provider call; incompatible reuse conflicts. An expired/unknown request is not automatically replayed. A new explicit action/key is required after ambiguous failure.

Cache hits consume no slot, but still require current permissions and a request owned by the current principal. Output must pass structure, lengths, safety and completeness checks; invalid/truncated output is rejected. Apply resolves article/fingerprint from the stored request, locks request plus draft, rechecks permissions and revision, and updates only selected metadata. Identical apply replay succeeds without a second write; incompatible replay or changed draft conflicts. Publication remains manual. `AI_ENABLED=false` leaves manual CMS/publication usable. `AI_MOCK_MODE` is not a runtime fallback; isolated tests inject explicit doubles and do not prove real Gemini integration.

## Reader search

**Decision, 2026-12-27.** PRD section 4 keeps embeddings and RAG out of the first version. The owner asked for search by meaning, so embeddings are now in scope, for finding articles only. RAG stays out: nothing on the site writes an answer.

- **Where vectors live: pgvector in the same PostgreSQL.** Unpublishing and removing the index happen in one transaction, which a separate vector service cannot offer. Neon supports pgvector 0.8.7 and pg_trgm on PostgreSQL 18 ([list](https://neon.com/docs/extensions/pg-extensions), read 2026-12-27). There is no vector index: with a few hundred sections an exact scan is fast and never misses a neighbour. Reconsider above roughly 10,000 sections.
- **Model: `gemini-embedding-2` with 768 dimensions.** Stable, no shutdown date announced, 8,192 input tokens, free tier available ([models](https://ai.google.dev/gemini-api/docs/embeddings), [deprecations](https://ai.google.dev/gemini-api/docs/deprecations)). `gemini-embedding-001` is older and shuts down in May 2028. Every row stores its model, and a query only compares vectors of the same model.
- **What is indexed:** each H2/H3 section of a published snapshot, long ones split between blocks, plus the text before the first heading. Sections titled "Catatan sumber…" are left out: they list what the article does not contain ("no ticket prices"), so they would be offered as the answer to exactly those questions.
- **Publishing never waits for Gemini.** Sections are written in the publish transaction with state `pending`; vectors follow after the commit. A failure sets `failed` and is retried by the next publish or by `scripts.index_search`. A section whose text did not change keeps its vector.
- **Ranking:** word search uses PostgreSQL's Indonesian stemmer. The score is the share of the query's words found in a section, rare words counting more, and an unknown word is matched to the most similar known one (typos). Vector search uses cosine similarity. A section must pass one of the two thresholds; those that do are ordered with Reciprocal Rank Fusion. Thresholds and results: [evals/search](../evals/search/README.md).
- **Privacy and limits:** the query is sent to Gemini without any visitor data, and is never stored or logged; the cache key is a keyed hash. On Gemini's free tier Google may use the text to improve its products, which is why the search box says so and why the feature is off by default. The reader site sends the API a keyed hash of the visitor's address that changes daily; 10 searches per minute per hash, and 200 query embeddings per day for everyone (`gemini-search` in `daily_quotas`, never the editorial quota). After that, search uses words only. Vercel's own request logs are outside this application and may hold request URLs, including the query.

**Reader MCP.** `/mcp-public/` is a second server with its own tool list, not a mode of the editorial one, so no setting can expose an editorial tool without a key. It offers `search_guides` and `read_guide`, both through the same services as the public API. It is stateless, takes at most 16 KB per request, stops a tool after 10 seconds, returns at most 24,000 characters of a guide, and allows 120 requests per minute in total and 30 per address. It is off unless `MCP_PUBLIC_ENABLED=true`.

## PostgreSQL/Neon portability

Local development uses an app-only persistent Docker PostgreSQL 18 service (the pgvector image, pinned by digest) on loopback port 55438. Tests use a separate PostgreSQL database/server and must never target the development or production database. SQLAlchemy/Alembic preserve portable PostgreSQL schema and short request-scoped transactions. Database lease/quota rows do not depend on session locks, which would be unsafe behind transaction pooling.

Production `DATABASE_URL` is the Neon pooled application connection; `DATABASE_DIRECT_URL` is the direct migration/backup connection. Require TLS and preserve certificate verification when translating provider URLs for asyncpg. Explicit pool size/overflow limits must fit the approved Neon and FastAPI Cloud instance limits: maximum potential connections are approximately `instances × workers × (DB_POOL_SIZE + DB_MAX_OVERFLOW)`, plus migrations/backup/admin headroom. Defaults are five pooled plus five overflow per process, not a promise that autoscaling can open unlimited connections. Cold starts/reconnects may delay readiness; do not mask them with fixture data or mutate quota to compensate. See deployment and operations for the actual configuration/procedures.

## Cloudinary and content provenance

Persist media ID, owned public ID, asset ID, HTTPS delivery URL, dimensions, format, credit, source URL and license. Runtime uploads accept only real JPEG/PNG/WebP files <=5 MB, verified with Pillow rather than filename/MIME alone. No SVG or arbitrary-URL fetching endpoint exists. Deletion rejects draft/published references.

Seed preparation operates only on approved photography and stable owned IDs under `jelajah-lokal`; it checks ownership before reusing assets and never overwrites unrelated account assets. `seed/assets-manifest.json` and `docs/content-sources.md` retain provenance/license evidence. Uploading to Cloudinary does not transfer copyright or erase Pexels attribution/license obligations. Seed articles are disclosed illustrative content, not verified operational advice. Seed through shared publish validation, preserve user edits, and do not spend AI quota on bulk seed metadata.
