# Implementation status

Updated 2026-12-27. The site has been live since 2026-10-07: reader site on Vercel, API and editor on FastAPI Cloud, database on Neon ([deployment.md](deployment.md)).

## Released

| Area | State | Evidence |
|---|---|---|
| Reader site: home, list with category filter and pages, article, about, sitemap | Live | [performance.md](performance.md), [verification.md](verification.md) §3 |
| Draft and published snapshot separation | Live | [verification.md](verification.md) §3, Bruno `05-articles/15`–`19` |
| Editor: login, articles, categories, authors, media | Live | [verification.md](verification.md) §3, §4, §9 |
| AI metadata suggestions and claim review | Live | [verification.md](verification.md) §3, `test_editorial.py` |
| Editorial MCP server with five tools | Live | [verification.md](verification.md) §2, Bruno `07-mcp` |
| CDN caching, one retry, at most 8 s per page | Live since 2026-12-27 | [performance.md](performance.md) |
| Content-Security-Policy on the reader site, sitemap 503 | Live since 2026-12-27 | `tests/sitemap.test.mjs` |

## Merged, waiting for the next API deploy

The API on FastAPI Cloud is deployed by hand. Run migrations 0002, 0003 and 0004 first ([deployment.md](deployment.md#redeploy)).

- At most 3 SQL queries per public endpoint.
- Stable first publication date.
- Login limits, exact Referer check, and security headers on the editor.
- AI calls that no longer block other requests, with one deadline shorter than the lease.
- Reader search with words, the search index and the reader MCP (migration 0003). Search by meaning and the reader MCP are off by default.
- Article counts on the category chips, and tag pages. The reader site leaves both out until the API has them.
- The checked date of an article accepts today in every time zone.
- Updated Pillow, pyasn1 and OpenTelemetry (known vulnerabilities).
- Draft history, activity log, preview links, autosave and one MCP key per agent (migration 0004). Preview links also need `SITE_URL`.
- JSON request logs, AI usage numbers, optional error tracking, and the cleanup command.

## Known gaps

- Accessibility was checked with axe and the keyboard, not with a real screen reader.
- Live runs with real Gemini, real uploads and real error tracking have not been repeated since the December changes; tests use doubles.
- Search by meaning has not run with the real Gemini service: its threshold is a placeholder and there are no quality numbers ([evals/search](../evals/search/README.md)).
- The Neon region is unconfirmed ([deployment.md](deployment.md)).
- The contract says the AI token count includes the instructions and schema; the code counts the article text only.
- `apps/web/src/lib/server/contracts.ts` still holds hand-written types instead of the generated `contracts/api.d.ts`.
- The editorial AI evaluation has not run with the real Gemini service, so there are no quality numbers ([evals/editorial](../evals/editorial/README.md)).
- Draft versions are kept without a limit; nothing cleans them up. A preview link cannot be withdrawn before it expires.
