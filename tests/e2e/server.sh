#!/usr/bin/env bash
# Starts the API for the browser tests on an isolated database, with test accounts, the sample articles and the fake AI client.
set -euo pipefail
cd "$(dirname "$0")/../../apps/api"

case "${DATABASE_URL:-}" in
  *_e2e) ;;
  *) echo "Set E2E_DATABASE_URL to a database whose name ends in _e2e; the tests write to it." >&2; exit 1 ;;
esac

uv run alembic upgrade head
uv run python -m scripts.bootstrap --if-missing --role admin --username "$E2E_USERNAME" --password "$E2E_PASSWORD"
uv run python -m scripts.seed
exec uv run python -m scripts.run_test_harness --port "$API_PORT"
