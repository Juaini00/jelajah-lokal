"""Compare two databases table by table: row counts and a checksum of the contents.

Read-only: every query runs in a READ ONLY transaction. Connection strings are read from the
environment and never printed, not even when a connection fails.

Usage (SOURCE is the old database, TARGET the new one; use direct, non-pooled URLs):
    SOURCE_DATABASE_URL=... TARGET_DATABASE_URL=... \\
        uv run --directory apps/api python -m scripts.verify_database

Exits 0 when every table matches, 1 when something differs, 2 when a database cannot be read.
"""

import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import database_connection
from app.models import Base

TABLES = [*sorted(Base.metadata.tables), 'alembic_version']


async def fingerprint(url: str) -> dict[str, tuple[int, str]]:
    parsed, connect_args = database_connection(url)
    engine = create_async_engine(parsed, connect_args=connect_args, poolclass=NullPool, hide_parameters=True)
    result = {}
    try:
        async with engine.connect() as conn:
            await conn.execute(text('SET TRANSACTION READ ONLY'))
            await conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            for table in TABLES:
                # Table names come from the application models, never from input.
                query = f"""SELECT count(*), md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text COLLATE "C"), '')) FROM "{table}" t"""
                count, checksum = (await conn.execute(text(query))).one()
                result[table] = (count, checksum)
    finally:
        await engine.dispose()
    return result


async def main() -> int:
    results = []
    for name in ('SOURCE_DATABASE_URL', 'TARGET_DATABASE_URL'):
        url = os.environ.get(name)
        if not url:
            print(f'{name} is not set.', file=sys.stderr)
            return 2
        try:
            results.append(await fingerprint(url))
        except Exception as exc:  # noqa: BLE001 - only the type is reported
            # Driver messages can contain the host or user, so report only the error type.
            print(f'Could not read {name}: {type(exc).__name__}', file=sys.stderr)
            return 2
    source, target = results
    matches = True
    print(f'{"table":<22}{"source":>8}{"target":>8}  contents')
    for table in TABLES:
        same = source[table] == target[table]
        matches &= same
        print(f'{table:<22}{source[table][0]:>8}{target[table][0]:>8}  {"same" if same else "DIFFERENT"}')
    print('All tables match.' if matches else 'The databases differ.')
    return 0 if matches else 1


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
