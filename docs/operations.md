# Operations

Runbooks for day-to-day operation of Jelajah Lokal: backup/restore, migration rollback, logging, and kill-switches. Environment variables are listed in `.env.example`, hosts in `docs/deployment.md`. Unless a section says it was tested, it describes a procedure, not a result.

## Backup

### Local development (Docker Compose PostgreSQL)

```bash
docker compose -f infra/compose.yaml --env-file .env exec postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --file=/tmp/jelajah-backup.dump
docker compose -f infra/compose.yaml --env-file .env cp postgres:/tmp/jelajah-backup.dump ./backup-$(date +%Y%m%dT%H%M%S).dump
```

Store the resulting `.dump` file outside the repository (it is not git-ignored by default — do not commit it; it may contain private session/editorial data).

### Production (Neon)

Use `DATABASE_DIRECT_URL` (the non-pooled Neon connection) for backup/restore and migration operations, never `DATABASE_URL` (the pooled application connection):

```bash
pg_dump "$DATABASE_DIRECT_URL" --format=custom --file=jelajah-prod-$(date +%Y%m%dT%H%M%S).dump
```

Neon also retains automatic point-in-time recovery on its own schedule; a manual `pg_dump` is an additional, operator-controlled snapshot before risky operations (migrations, bulk edits), not a replacement for Neon's built-in recovery.

## Restore

```bash
pg_restore --clean --if-exists --no-owner -d "$DATABASE_DIRECT_URL" jelajah-prod-<timestamp>.dump
```

`--clean --if-exists` drops and recreates existing objects before restoring, so this is destructive to the target database's current state — confirm the target connection string before running it, and never run a restore against a database that still has traffic you intend to keep. After restoring, run migrations forward if the dump predates the current schema:

```bash
uv run --directory apps/api alembic upgrade head
```

## Move the database to another Neon region

A Neon project cannot change region, so this creates a new project next to the API (`us-east-1`) and copies the data. **First confirm the current region in the Neon console**; skip all of this if the project is already in a US East region. Only the owner can run these steps. Expect the editor to be read-only for the duration; readers are not affected.

The copy, restore, freeze and verification commands below were rehearsed on local PostgreSQL 18.3. They have not been run against Neon.

Prepare a shell without saving secrets in its history. `OLD_DIRECT_URL` and `NEW_DIRECT_URL` are the **direct** URLs (host without `-pooler`).

```bash
read -rs OLD_DIRECT_URL && export OLD_DIRECT_URL
read -rs NEW_DIRECT_URL && export NEW_DIRECT_URL
```

1. **Create the new project** in the Neon console: AWS US East (N. Virginia), the same PostgreSQL major version as the old one. Your local `pg_dump` must be that version or newer (`pg_dump --version`).
2. **Freeze writes** on the old database, then turn MCP off. Changing that variable also redeploys the API, so its pooled connections pick the freeze up. Reads keep working; saving, publishing and logging in return 503.
   ```bash
   psql "$OLD_DIRECT_URL" -c "ALTER DATABASE <old_db_name> SET default_transaction_read_only = on"
   uv run --directory apps/api fastapi cloud env set MCP_ENABLED false
   ```
   Check that saving a draft in the editor now fails before continuing.
3. **Back up** the old database and keep the file outside the repository.
   ```bash
   pg_dump "$OLD_DIRECT_URL" --format=custom --no-owner --no-privileges --file="$HOME/jelajah-move.dump"
   ```
4. **Restore** into the new, empty database.
   ```bash
   pg_restore --no-owner --no-privileges --exit-on-error -d "$NEW_DIRECT_URL" "$HOME/jelajah-move.dump"
   ```
5. **Compare** every table: row counts and a checksum. The script only reads and never prints a connection string. Do not continue unless it ends with "All tables match."
   ```bash
   SOURCE_DATABASE_URL="$OLD_DIRECT_URL" TARGET_DATABASE_URL="$NEW_DIRECT_URL" \
     uv run --directory apps/api python -m scripts.verify_database
   ```
6. **Run Alembic** on the new database. It should have nothing to do.
   ```bash
   DATABASE_URL="$NEW_DIRECT_URL" uv run --directory apps/api alembic upgrade head
   ```
7. **Switch the API.** Note the current values first; you need them to go back. `DATABASE_URL` takes the new **pooled** URL, `DATABASE_DIRECT_URL` the new direct one. The second command redeploys.
   ```bash
   uv run --directory apps/api fastapi cloud env set DATABASE_DIRECT_URL --value-stdin --secret --no-redeploy
   uv run --directory apps/api fastapi cloud env set DATABASE_URL --value-stdin --secret
   ```
8. **Verify** `/readyz`, the home page, one article, an editor login, and saving a draft. Set `MCP_ENABLED` back to `true`. Repeat the timings in `docs/performance.md`.

**Going back.** The old database is untouched. Set both variables to the old values and lift the freeze. Anything saved in the new database since the switch is missing from the old one, so go back before editing resumes, or copy those edits by hand.

```bash
psql "$OLD_DIRECT_URL" -c "SET default_transaction_read_only = off" -c "ALTER DATABASE <old_db_name> RESET default_transaction_read_only"
```

Keep the old project, still frozen, for at least 7 stable days. Then take one last backup before deleting it.

## Search index

`uv run --directory apps/api python -m scripts.index_search` prints how many articles are `pending`, `ready` or `failed`, after adding missing sections and retrying missing vectors. Run it once after the first deploy with search, after switching search by meaning on, after changing `SEARCH_EMBEDDING_MODEL`, and when the log shows `search.index.failed`. Exit code 1 means some vectors are still missing; search keeps working with words.

`search.embedding.skipped` with `DAILY_LIMIT` means `SEARCH_DAILY_LIMIT` was reached and the rest of the day (UTC) uses words only.

## Migration rollback

Alembic migrations are reversible only to the extent each revision implements `downgrade()`. Before rolling back:

1. Confirm the target revision: `uv run --directory apps/api alembic history`
2. Take a fresh backup (see above) — a rollback that also loses data appended after the forward migration is possible and must be an explicit, informed decision.
3. Downgrade one revision: `uv run --directory apps/api alembic downgrade -1`, or to a specific revision: `uv run --directory apps/api alembic downgrade <revision>`

If a migration is not safely reversible (e.g. a destructive column drop), the correct rollback is restoring the pre-migration backup, not `alembic downgrade`. Decide which applies per-migration; do not assume all migrations are symmetric.

## Deployment rollback

Not rehearsed yet; both paths rebuild from a known commit.

- **Reader site (Vercel):** choose Instant Rollback on the production deployment ([Vercel docs](https://vercel.com/docs/instant-rollback)); the Hobby plan offers only the previous one, and later pushes stay offline until you promote a deployment again. Or revert the commit on `main`, which redeploys.
- **API and editor (FastAPI Cloud):** check out the last good commit, build the admin, and deploy again as in "Redeploy" in `docs/deployment.md`. Leave the database at the newer migration unless that migration says otherwise; 0002, 0003 and 0004 are compatible with the previous release. A release from before 0004 refuses to start when MCP is on and `MCP_API_KEY` is empty, and it knows no agent keys, so set the shared key again first.

## Logging

- Backend: structured application logs go to stdout/stderr (container/process logs); there is no separate log file by default in local development. Never log credential values, full `Authorization`/`X-CSRF-Token`/`X-MCP-API-Key` header values, Cloudinary secrets, Gemini API keys, or raw session cookies. `seed/prepare_assets.py` already follows this pattern (provider exception bodies are suppressed before printing).
- Errors returned to clients use the shared envelope `{error:{code,message,requestId,retryable}}`; `requestId` is the correlation key for matching a client-visible error to server logs — log it alongside the full internal exception server-side.
- Local Postgres container logs: `docker compose -f infra/compose.yaml --env-file .env logs -f postgres`

### Request log

Each API request writes one JSON line: `requestId`, `method`, `route` (the template, not the path), `status`, `durationMs`, `queries`, and `errorCode` or `errorType` when there is one. Bodies, query strings, headers and addresses are never logged, and Uvicorn's own access log is turned off because it prints the address. Successful `/healthz` checks are skipped.

### Error tracking (off by default)

Set `SENTRY_DSN` to send unexpected API errors to Sentry or a compatible service. Only the error type, stack trace and route are sent; messages, headers, bodies, query strings, local variables and addresses are removed (`app/observability.py`). Remove the variable to turn it off. No account has been created, and delivery to a real project has not been tested. The reader site logs its API failures as JSON in the Vercel function logs and has no error tracking.

### AI usage

The Editorial Assistant page shows requests, cache answers, failures, tokens and response time for the last 7 and 30 days. Tokens and response time exist only for requests made after migration 0002 was released.

## Cleaning up old rows

```bash
uv run --directory apps/api python -m scripts.cleanup --dry-run   # count only
uv run --directory apps/api python -m scripts.cleanup             # delete, in batches of 500
```

It removes expired sessions, expired AI cache entries, finished login windows, and editorial requests older than 90 days (`--retention-days`, at least 30). Requests that still hold their lease are kept. It uses `DATABASE_URL`, so check which database that is first. Run it monthly by hand, or from a machine you trust that already holds the database URL, for example with cron:

```cron
0 3 1 * * cd /path/to/jelajah-lokal && uv run --directory apps/api python -m scripts.cleanup >> cleanup.log 2>&1
```

Nothing schedules it today. It has only been run against local PostgreSQL.

## Move from the shared MCP key to agent keys

Each agent gets its own key, so the activity log shows which agent changed a draft and one key can be withdrawn alone. Both kinds work side by side, so no agent has to stop.

1. Run migration 0004 and deploy the API. Leave `MCP_API_KEY` as it is; agents that use it keep working.
2. In the editor, open "Kunci agen" as an admin and create a key for each agent. The key is shown once. Only its hash is stored.
3. Put the key in that agent's own secret store, in place of the shared one. The header stays `X-MCP-API-Key`.
4. Let the agent call one tool, for example `read_usage`. Its row on "Kunci agen" must then show a time under "Terakhir dipakai".
5. When every agent has moved, clear `MCP_API_KEY` and redeploy. The old key then answers 401.

Suggestions an agent asked for with the shared key belong to that old identity. The agent cannot apply them with its new key and has to ask for new ones.

To go back, set `MCP_API_KEY` again and redeploy. A key expires after at most 365 days: create a new one, switch the agent, then revoke the old one.

## Kill-switches

| Switch | Effect | How |
| --- | --- | --- |
| `AI_ENABLED=false` | Disables Gemini-backed editorial generation/apply; manual draft/publish CMS workflow remains fully usable | Set in `.env` (or provider secret store) and restart the API process |
| `SEARCH_SEMANTIC_ENABLED=false` | Search uses words only; no query or article text goes to Gemini | Set in the provider secret store and restart the API process |
| `MCP_PUBLIC_ENABLED=false` | Removes the reader MCP at `/mcp-public` | Same |
| `MCP_ENABLED=false` | Disables the `/mcp` Streamable HTTP endpoint entirely | Set in `.env` (or provider secret store) and restart the API process |
| Revoke an agent key | That agent is refused from its next request; others keep working | Editor, "Kunci agen", "Cabut" (admin only) |
| Empty `MCP_API_KEY` | Ends access with the older shared key; agent keys keep working | Clear it in the secret store and restart the API process |
| Rotate `ADMIN_SESSION_SECRET` | Forgets known login devices and resets the login limits. It also ends all open preview links. It does **not** end sessions: those are random tokens stored in `admin_sessions` | Generate a new value, update the secret store, restart the API process |
| End all sessions | Every admin and editor must log in again | `DELETE FROM admin_sessions` on the application database |
| Clear the login limit | Lets a blocked username or address try again at once | `DELETE FROM login_throttles` on the application database |
| Revoke a single session | Logs out one principal without affecting others | `POST /api/admin/logout` as that principal, or an operator-run database update against that session row if the account is compromised and the holder cannot log out themselves |

`AI_MOCK_MODE` exists in `.env.example` for forward compatibility but the current backend implementation explicitly rejects `AI_MOCK_MODE=true` at config load as a runtime fallback — it is not a production or staging kill-switch; isolated tests use explicit dependency doubles instead. Do not rely on it operationally until/unless that changes.

## Health checks

- `GET /healthz` — process liveness only (`{"status":"ok"}`), no database dependency
- `GET /readyz` — actual database connectivity check; returns 503 if the database is unreachable

Use `/readyz`, not `/healthz`, for deployment readiness gates and load-balancer health checks that should fail over on database outage.

## Demo video

`/cara-dibuat` and `/en/how-it-works` show a video as soon as these three files exist in `apps/web/src/assets/demo/`, and nothing before that:

- `how-it-works.mp4`: 60 to 90 seconds, H.264, 1280 × 720, ideally under 15 MB because it is stored in Git.
- `how-it-works.id.vtt` and `how-it-works.en.vtt`: captions in WebVTT format.

Record with a local copy (`pnpm local:dev`), never with the production editor, and check that no key, address or private draft is visible.
