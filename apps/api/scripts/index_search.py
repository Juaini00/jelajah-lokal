"""Build or repair the search index of the published articles.

Usage:
    uv run --directory apps/api python -m scripts.index_search

Works on DATABASE_URL and can be run at any time, also repeatedly. It adds sections for articles published before the
index existed, then makes the missing vectors: `pending`, `failed`, or made by another model. Without
SEARCH_SEMANTIC_ENABLED=true and GEMINI_API_KEY only the first part runs. Exit code 1 means some vectors are still missing.
"""

import asyncio
import json

from app.config import get_settings
from app.db import engine
from app.services import search_index
from app.services.embeddings import get_embedder


async def run() -> dict:
    settings = get_settings()
    embedder = get_embedder(settings)
    added = await search_index.add_missing()
    embedded = await search_index.embed_pending(embedder, settings.search_embedding_model) if embedder else None
    return {'added': added, 'embedded': embedded, 'states': await search_index.status_counts()}


async def _main() -> int:
    try:
        result = await run()
    finally:
        await engine.dispose()
    print(json.dumps(result))
    return 1 if result['embedded'] and result['embedded']['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(_main()))
