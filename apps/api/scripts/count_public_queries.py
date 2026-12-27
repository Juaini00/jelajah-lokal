"""Count SQL SELECTs per public endpoint, in process, with a SQLAlchemy event listener.

Read-only. Refuses to run when ENVIRONMENT is production or staging.

Usage:
    uv run --directory apps/api python -m scripts.count_public_queries
"""

import asyncio

import httpx
from sqlalchemy import event

from app.config import get_settings
from app.db import engine
from app.main import create_app


async def main() -> None:
    settings = get_settings()
    if settings.environment in ('production', 'staging'):
        raise SystemExit('Run this against a local or test database only.')

    selects = 0

    def record(_conn, _cursor, statement, *_args) -> None:
        nonlocal selects
        if statement.lstrip().upper().startswith(('SELECT', 'WITH')):
            selects += 1

    event.listen(engine.sync_engine, 'before_cursor_execute', record)
    headers = {'Authorization': f'Bearer {settings.api_content_token.get_secret_value()}'}
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url='http://local', headers=headers) as client:
        listing = (await client.get('/api/public/articles')).json()
        paths = ['articles?pageSize=9', 'articles?pageSize=7', 'articles?featured=true&pageSize=1', 'articles?pageSize=6', 'categories', 'sitemap-entries']
        if listing['data']:
            first = listing['data'][0]
            paths += [f'articles?category={first["category"]["slug"]}&pageSize=4', f'articles/{first["slug"]}']
        print(f'published articles: {listing["meta"]["total"]}')
        for path in paths:
            selects = 0
            response = await client.get(f'/api/public/{path}')
            print(f'{selects:>3} SELECT  {response.status_code}  /api/public/{path}')
    await engine.dispose()


if __name__ == '__main__':
    asyncio.run(main())
