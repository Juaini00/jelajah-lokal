"""Delete expired sessions, AI and search cache entries and request counters, and old finished editorial requests.

Usage:
    uv run --directory apps/api python -m scripts.cleanup --dry-run
    uv run --directory apps/api python -m scripts.cleanup [--retention-days 90] [--batch-size 500]

Works on DATABASE_URL. `--dry-run` only counts. Deletes happen in small committed batches, so a run can be stopped and
started again at any time. A request that still holds its lease is never deleted.
"""

import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, func, or_, select

from app.db import Session, engine
from app.models import AdminSession, EditorialRequest, LoginThrottle, RequestThrottle, SearchQueryCache, ValidatedCache
from app.services.auth import WINDOW
from app.services.editorial import STATS_DAYS
from app.services.search import WINDOW as SEARCH_WINDOW


def _targets(retention_days: int):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=retention_days)
    finished = EditorialRequest.status.in_(('succeeded', 'applied', 'failed', 'expired'))
    # A crash leaves the status at "running" for good; the lease end tells whether anything can still be working on it.
    abandoned = EditorialRequest.expires_at < cutoff
    return (
        (AdminSession, AdminSession.token_hash, AdminSession.expires_at < now),
        (ValidatedCache, ValidatedCache.key, ValidatedCache.expires_at < now),
        (LoginThrottle, LoginThrottle.key, LoginThrottle.window_started_at < now - WINDOW),
        (SearchQueryCache, SearchQueryCache.key, SearchQueryCache.expires_at < now),
        (RequestThrottle, RequestThrottle.key, RequestThrottle.window_started_at < now - SEARCH_WINDOW),
        (EditorialRequest, EditorialRequest.id, and_(EditorialRequest.created_at < cutoff, or_(finished, abandoned))),
    )


async def run(*, dry_run: bool, retention_days: int, batch_size: int) -> dict[str, int]:
    counts = {}
    for model, key, condition in _targets(retention_days):
        total = 0
        async with Session() as db:
            if dry_run:
                total = (await db.execute(select(func.count()).select_from(model).where(condition))).scalar_one()
            else:
                while True:
                    batch = select(key).where(condition).limit(batch_size).with_for_update(skip_locked=True).scalar_subquery()
                    deleted = (await db.execute(delete(model).where(key.in_(batch)).returning(key), execution_options={'synchronize_session': False})).all()
                    await db.commit()
                    total += len(deleted)
                    if len(deleted) < batch_size:
                        break
        counts[model.__tablename__] = total
    return counts


async def _main(args: argparse.Namespace) -> None:
    try:
        counts = await run(dry_run=args.dry_run, retention_days=args.retention_days, batch_size=args.batch_size)
    finally:
        await engine.dispose()
    print(json.dumps({'dryRun': args.dry_run, 'rows': counts}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true', help='Count what would be deleted, delete nothing.')
    parser.add_argument('--retention-days', type=int, default=90, help='Keep finished editorial requests this long (default 90).')
    parser.add_argument('--batch-size', type=int, default=500)
    args = parser.parse_args()
    if args.retention_days < max(STATS_DAYS):
        parser.error(f'--retention-days must be at least {max(STATS_DAYS)}: the admin statistics cover that period')
    if args.batch_size < 1:
        parser.error('--batch-size must be at least 1')
    asyncio.run(_main(args))


if __name__ == '__main__':
    main()
