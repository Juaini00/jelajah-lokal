# Performance

Measured numbers only. Each table states when, from where and how it was taken, so later phases can repeat it.

## Phase 4, local (2026-12-27)

Lighthouse mobile on a local production build with 15 articles and real photos from Cloudinary, 2 runs per page with the same result unless a range is shown. SEO is left out: a local address is always `noindex`, and that was the only failed SEO check.

| Page | Performance | Accessibility | Best Practices | LCP | CLS | Transfer |
|---|---|---|---|---|---|---|
| `/` | 98–99 | 100 | 100 | 2.3 s | 0.022 | 373 kB |
| `/panduan` | 98–99 | 100 | 100 | 2.2–2.3 s | 0.000 | 380 kB |
| article | 99 | 100 | 100 | 2.1 s | 0.000 | 195 kB |
| `/kategori/kuliner` | 99 | 100 | 100 | 1.9–2.0 s | 0.000 | 172 kB |

- Two fonts are preloaded, and local fallback fonts are scaled to the size of the web fonts. Together they removed the layout shift that cost the home page points in the baseline (up to 0.220).
- A page loads the six or seven font files it uses, about 14 kB each for Manrope.
- On an emulated Pixel 7 the photos arrive 867–940 px wide for 961–966 device pixels, 32–88 kB each. The first photo loads first; the others are lazy.

## Phase 1, live site (2026-12-27, commit `09886e8`)

The reader site had been deployed; the API still ran the previous release, so its query changes are not in these numbers. Same test point and `curl` method as the baseline, 20 requests per page in a row, 10:30 UTC.

| Page | Status | TTFB p50 | TTFB p75 | TTFB max | `x-vercel-cache` |
|---|---|---|---|---|---|
| `/` | 20 × 200 | 0.07 s | 0.08 s | 0.27 s | 20 HIT |
| `/panduan` | 20 × 200 | 0.07 s | 0.08 s | 0.26 s | 20 HIT |
| article | 20 × 200 | 0.07 s | 0.07 s | 0.30 s | 19 HIT, 1 MISS |

The target was a p75 below 0.3 s from the cache. Requests that missed the cache while the API was awake took 0.22–0.30 s.

Lighthouse mobile, 2 runs per page (Performance / Accessibility / Best Practices / SEO):

| Page | Run 1 | Run 2 | CLS |
|---|---|---|---|
| `/` | 94 / 100 / 100 / 100 | 99 / 100 / 100 / 100 | 0, 0.057 |
| `/panduan` | 99 / 98 / 100 / 100 | 100 / 98 / 100 / 100 | 0 |
| article | 100 / 100 / 100 / 100 | 100 / 100 / 100 / 100 | 0.04 |

## Phase 1, local (2026-12-27)

| Measure | Before | After |
|---|---|---|
| Queries, `articles?pageSize=9` | 16 | 2 |
| Queries, `articles?pageSize=7` | 13 | 2 |
| Queries, `articles?category=…&pageSize=4` | 8 | 3 |
| Queries, `articles/{slug}` | 4, plus one per body image | 1, or 2 with any number of body images |
| Queries per page: `/`, `/panduan`, article | 19, 17, 23 | 5, 3, 6 |
| Page fetches for hover then click | 2 | 1 |
| Requests to the API before giving up on a temporary failure | 1 | 2, within 8 s per page |

Same methods as the baseline below. `tests/test_public_queries.py` fails if any public endpoint needs more than 3 queries.

- **Combined endpoints were not added.** A page needs at most 6 queries, and most of its API calls run in parallel.
- **No index was added.** With 10 published articles there is nothing for one to improve.

### First visit after idle, live with Phase 1 (2026-12-27)

Same method as the idle table in the baseline: no request from us for at least 15 minutes, then three `curl` requests in a row.

| Time (UTC) | Page | Idle before | Status | 1st TTFB | 2nd TTFB | 3rd TTFB |
|---|---|---|---|---|---|---|
| 10:59 | `/` | about 18 min | 3 × 200 | 2.19 s (MISS) | 0.22 s (HIT) | 0.09 s (HIT) |
| 11:24 | `/panduan` | about 18 min | 3 × 200 | 1.86 s (MISS) | 0.25 s (HIT) | 0.09 s (HIT) |
| 11:40 | article | about 15 min | 3 × 200 | 1.85 s (MISS) | 0.25 s (HIT) | 0.09 s (HIT) |

The cache does not remove the cold start: a page that nobody opened for six minutes is no longer in it, so the first visitor after a quiet period still waits about 2 s. It does make every following request fast.

## Baseline (Phase 0, 2026-12-27, commit `b83bd61`)

### Test point

A cloud container on the US East coast. Vercel answered from `iad1` and ran the function in `iad1`; FastAPI Cloud answered through Cloudflare `IAD`. **These numbers do not represent a reader in Indonesia**, whose requests also cross the Pacific. Compare later phases only with numbers from the same kind of test point.

### Response times of the live site

Method: `curl`, a new connection per request, 10 sequential requests per page, 06:58 UTC. TTFB includes DNS, TCP and TLS.

| Page | Status | TTFB p50 | TTFB p75 | TTFB max | Total p50 | `x-vercel-cache` |
|---|---|---|---|---|---|---|
| `/` | 10 × 200 | 0.15 s | 0.16 s | 0.22 s | 0.15 s | MISS |
| `/panduan` | 10 × 200 | 0.17 s | 0.17 s | 0.22 s | 0.17 s | MISS |
| `/panduan/duduk-sebentar-di-antara-batu-granit-dan-air-yang-tenang` | 10 × 200 | 0.17 s | 0.17 s | 0.33 s | 0.17 s | MISS |

`/healthz` on the API took 0.08–0.13 s and `/readyz`, which runs `SELECT 1`, took 0.08–0.14 s (5 requests each).

### First request after idle

Method: no request from us for at least 15 minutes, then three `curl` requests in a row to one page.

| Time (UTC) | Page | Idle before | Status | 1st TTFB | 2nd TTFB | 3rd TTFB |
|---|---|---|---|---|---|---|
| 06:58 | `/` | unknown (our first request) | 200 | 2.07 s | – | – |
| 07:17 | `/` | about 17 min | 3 × 200 | 1.67 s | 0.34 s | 0.19 s |
| 07:35 | `/panduan` | about 18 min | 3 × 200 | 1.69 s | 0.35 s | 0.20 s |
| 07:53 | article | about 18 min | 3 × 200 | 1.80 s | 0.36 s | 0.21 s |

The first request after idle costs about 1.5 s more than a warm one, every time. That matches a cold start. FastAPI Cloud scales to zero by default, Neon suspends after 5 minutes on the free plan, and the Vercel function can also start cold; these probes do not separate the three. No probe returned 503, so the 503 seen on 2026-12-25 was not reproduced. All first requests stayed well below the 5 s API timeout.

### Lighthouse mobile

Lighthouse 13.9.1, default mobile emulation, simulated throttling, headless Chromium, 3 runs per page. Values are the median, with the range where runs differed. TBT stands in for INP, which needs real interactions.

| Page | Performance | Accessibility | Best Practices | SEO | LCP | CLS | TBT | Transfer |
|---|---|---|---|---|---|---|---|---|
| `/` | 88 (86–99) | 100 | 100 | 100 | 2.16 s | 0.218 (0.051–0.220) | 0 ms (0–167) | 615 kB |
| `/panduan` | 100 | 98 | 100 | 100 | 1.87 s | 0.001 | 0 ms | 594 kB |
| article | 100 | 100 | 100 | 100 | 0.93 s | 0.041 | 0 ms | 337 kB |

- The home page loses points only on layout shift. Lighthouse attributes it to web fonts loading late, which moves the featured section.
- `/panduan` loses accessibility points because card titles are `h3` directly under the `h1`.

### SQL queries per public endpoint

Method: `uv run --directory apps/api python -m scripts.count_public_queries` against local PostgreSQL 18.3 with 10 published articles (the seed plus copies with their own cover images). Counts `SELECT` statements only.

| Endpoint | Queries | Used by |
|---|---|---|
| `articles?pageSize=9` | 16 | `/panduan` |
| `articles?pageSize=7` | 13 | `/` |
| `articles?featured=true&pageSize=1` | 5 | `/` |
| `articles?pageSize=6` | 11 | article page |
| `articles?category=…&pageSize=4` | 8 | article page |
| `articles/{slug}` | 4, plus one per image in the body | article page |
| `categories` | 1 | `/`, `/panduan` |
| `sitemap-entries` | 1 | `/sitemap.xml` |

Page totals: `/` 19, `/panduan` 17, article 23. Exact counts for lists vary by a query or two because SQLAlchemy's identity map can drop a category or author between cards and load it again.

### Prefetch

Local production build, Chromium, hover then click one article link: the browser fetched the page twice (once with `sec-purpose: prefetch`, once for the navigation), because `no-store` stops it from reusing the first copy.

### Database distance

`docs/deployment.md` says the database is in `ap-southeast-1` and that requests therefore take seconds. The live timings contradict this. One round trip between `us-east-1` and Singapore takes roughly 0.2 s, and `/panduan` makes 17 queries, 16 of them one after another, so it could not finish in 0.17 s. The database is almost certainly close to the API today. The Neon console is the only place that can confirm its region.

### Checks on the same commit

| Check | Result |
|---|---|
| `pnpm check`, `pnpm build` | Pass (Node 22.24.0; the repository pins 24.19.0) |
| `pytest` | 10 passed |
| Alembic upgrade, downgrade to base, upgrade | Pass |
| OpenAPI export and `api.d.ts` | Match the code |
| Bruno, as CI runs it | 70 of 86 requests pass. Uploads fail without Cloudinary credentials, and later requests depend on them |
| Bruno, with the Cloudinary upload replaced by a local double | 86 of 86 requests, 145 tests, 120 assertions |
| `ruff check` / `ruff format --check` | 118 findings / 28 files unformatted (not part of CI) |
| GitHub Actions on `main` | The five latest runs fail |
