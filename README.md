# Jelajah Lokal

[![CI](https://github.com/Juaini00/jelajah-lokal/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Juaini00/jelajah-lokal/actions/workflows/ci.yml)

An Indonesian travel guide with its own newsroom tool, where AI can suggest metadata but only a person can publish.

**Live:** [jelajah-lokal.vercel.app](https://jelajah-lokal.vercel.app/) · **How it works, with a demo you can try:** [English](https://jelajah-lokal.vercel.app/en/how-it-works) · [Indonesia](https://jelajah-lokal.vercel.app/cara-dibuat)

![Home page of the reader site](docs/images/site.jpg)

| Editor | AI suggestion |
|---|---|
| ![Article editor with a publish checklist and the AI assistant](docs/images/editor.png) | ![Suggested summary, SEO description and tags, each with a checkbox](docs/images/ai-suggestion.png) |

Screenshots come from a local copy with the sample articles. The suggestion shown is a stored Gemini answer from 7 October 2026.

## How it fits together

```mermaid
flowchart LR
  reader([Reader]) --> astro[Astro on Vercel]
  astro -- published only --> api[FastAPI]
  editor([Editor]) -- write and publish --> api
  agent([MCP agent]) -- read and suggest --> api
  api --> pg[(PostgreSQL)]
  api --> cloudinary[Cloudinary]
  api --> gemini[Gemini]
  cloudinary -. photos .-> reader
```

## What is interesting here

- **Drafts cannot leak.** Publishing stores a fixed snapshot, and the public API reads only snapshots. Editing a draft, or accepting an AI suggestion, never changes the live page.
- **AI only suggests.** It proposes a summary, a description and tags. The editor picks the fields. There is a daily quota, one AI call at a time, safe retries, and a refusal when the draft changed in the meantime.
- **Agents get narrow permissions.** The [MCP server](docs/development.md#connect-an-ai-agent-mcp) has exactly five tools. None of them can publish, delete, run SQL or touch files.
- **Search does not force a result.** It looks for words and, when switched on, for meaning (pgvector and Gemini embeddings), and says so when nothing fits. [60 test questions](evals/search/README.md) measure it, failures included.
- **It stays up when a part fails.** Successful pages are cached at the CDN. When the API is down and nothing is cached, readers get an honest 503, never placeholder content.
- **Claims are measured.** Speed before and after is in [docs/performance.md](docs/performance.md), and real bugs with their causes are in [docs/verification.md](docs/verification.md).

Built with Astro, React, Tiptap, FastAPI, SQLAlchemy, PostgreSQL, Gemini and the Model Context Protocol SDK.

## Run it locally

You need Node 24.19, pnpm 10.33, [uv](https://docs.astral.sh/uv/) and Docker. Gemini and Cloudinary keys are optional; without them everything works except AI suggestions and photo uploads.

```bash
git clone https://github.com/Juaini00/jelajah-lokal.git
cd jelajah-lokal
pnpm install
pnpm local:setup   # secrets, database, admin account, sample articles
pnpm local:dev     # site on 127.0.0.1:4321, editor on 127.0.0.1:8000/admin/
```

Every step by hand: [docs/development.md](docs/development.md).

## Tests

| What | Command | Size on 27 December 2026 |
|---|---|---|
| Backend, on a real PostgreSQL | `uv run --directory apps/api pytest` | 116 tests |
| API from the outside (Bruno) | `pnpm api:acceptance` ([setup](docs/development.md#api-acceptance-tests-bruno)) | 151 tests in 90 requests |
| Functions of the reader site and the editor (Vitest) | `pnpm test` | 119 tests |
| Reading, editing and publishing in a browser, with axe (Playwright) | `pnpm test:e2e` ([setup](tests/README.md#browser-tests)) | 14 tests |
| Editorial AI, by hand with real Gemini | [evals/editorial](evals/editorial/README.md) | 8 cases, not run yet |
| Types and style | `pnpm check`, `pnpm lint`, `ruff check` | |

CI runs all but the AI evaluation, with a fake Gemini client, so no provider key is needed. It also checks the exported API contract, secrets and known vulnerabilities, and reads the live site after each deploy.

## Limits

- The first visit after a long quiet period waits about 2 seconds for the backend to wake up.
- There are few articles, and most are short. The first ones are illustrative, not visit reports.
- The editor has no draft preview, revision history or autosave.
- Search by meaning is built but not yet tested with the real Gemini service, so it is off.
- All editorial MCP clients share one key and one identity.

## More

[Architecture](docs/architecture.md) · [API contract](contracts/implementation.md) · [Operations](docs/operations.md) · [Deployment](docs/deployment.md) · [Status](docs/implementation-status.md) · [Demo script](docs/demo-script.md) · [Photo sources](docs/content-sources.md)

Made by [Juaini](https://github.com/Juaini00) ([LinkedIn](https://www.linkedin.com/in/juaini-i)). [MIT license](LICENSE).
