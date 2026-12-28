import json
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import EMBEDDING_DIMENSIONS, AdminSession, Article, EditorialRequest, GlobalLease, LoginThrottle, RequestThrottle, SearchQueryCache, ValidatedCache

NOW = datetime.now(UTC)
OLD = NOW - timedelta(days=200)


async def _count(db, model):
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def test_cleanup_removes_only_finished_and_expired_rows(db, engine, admin_principal_factory):
    from scripts.cleanup import run

    owner = admin_principal_factory(username='admin-cleanup')
    db.add(owner)
    await db.flush()
    article = Article(owner_id=owner.id, draft={})
    db.add(article)
    await db.flush()

    def request(status, created, expires=None):
        return EditorialRequest(
            id=uuid4(),
            principal_id=owner.id,
            article_id=article.id,
            idempotency_key=uuid4(),
            input_hash='h',
            revision_fingerprint='f',
            model='m',
            prompt_version='p',
            schema_version='1',
            status=status,
            created_at=created,
            expires_at=expires,
        )

    running = request('running', OLD, NOW + timedelta(seconds=30))
    crashed = request('running', OLD, OLD)
    keep = [running, request('succeeded', NOW), request('failed', NOW)]
    drop = [crashed, *(request(status, OLD) for status in ('succeeded', 'applied', 'failed', 'expired'))]
    db.add_all([*keep, *drop])
    db.add_all([AdminSession(token_hash=f'{i}', principal_id=owner.id, csrf_token='c', expires_at=NOW + timedelta(hours=h)) for i, h in enumerate((-1, -2, 1))])
    db.add_all([ValidatedCache(key=f'{i}', result={}, expires_at=NOW + timedelta(hours=h)) for i, h in enumerate((-1, 1))])
    db.add_all([LoginThrottle(key='a', failures=1, window_started_at=OLD), LoginThrottle(key='b', failures=1, window_started_at=NOW)])
    db.add_all([SearchQueryCache(key=f'{i}', embedding=[0.0] * EMBEDDING_DIMENSIONS, expires_at=NOW + timedelta(hours=h)) for i, h in enumerate((-1, 1))])
    db.add_all([RequestThrottle(key='a', hits=1, window_started_at=OLD), RequestThrottle(key='b', hits=1, window_started_at=NOW)])
    db.add(GlobalLease(resource='gemini', fence=1, owner_request_id=running.id, expires_at=NOW + timedelta(seconds=30)))
    await db.commit()

    expected = {'admin_sessions': 2, 'validated_cache': 1, 'login_throttles': 1, 'search_query_cache': 1, 'request_throttles': 1, 'editorial_requests': 5}
    assert await run(dry_run=True, retention_days=90, batch_size=2) == expected
    assert await _count(db, EditorialRequest) == 8
    assert await run(dry_run=False, retention_days=90, batch_size=2) == expected
    assert set((await db.execute(select(EditorialRequest.id))).scalars()) == {row.id for row in keep}
    assert [await _count(db, m) for m in (AdminSession, ValidatedCache, LoginThrottle, SearchQueryCache, RequestThrottle)] == [1] * 5
    assert await run(dry_run=False, retention_days=90, batch_size=2) == dict.fromkeys(expected, 0)


@pytest.fixture
def lines():
    captured = []

    class Capture(logging.Handler):
        def emit(self, record):
            captured.append(json.loads(record.getMessage()))

    handler = Capture()
    logging.getLogger('jelajah').addHandler(handler)
    yield captured
    logging.getLogger('jelajah').removeHandler(handler)


async def test_request_log_has_the_route_and_query_count_but_no_personal_data(http, lines, settings):
    secret_token = settings.api_content_token.get_secret_value()
    token = {'Authorization': f'Bearer {secret_token}'}
    response = await http.get('/api/public/articles/slug-yang-dicari?rahasia=1', headers={**token, 'X-Forwarded-For': '203.0.113.7'})
    entry = next(line for line in lines if line['event'] == 'http.request')
    assert entry['route'] == '/api/public/articles/{slug}'
    assert (entry['method'], entry['status'], entry['queries']) == ('GET', response.status_code, 1)
    assert entry['requestId'] == response.headers['X-Request-Id']
    assert entry['durationMs'] >= 0
    text = json.dumps(lines)
    for secret in ('slug-yang-dicari', 'rahasia', '203.0.113.7', secret_token):
        assert secret not in text


async def test_unexpected_errors_are_logged_by_type_only(http, lines):
    @http.app.get('/boom')
    async def boom():
        raise RuntimeError('isi rahasia')

    with pytest.raises(RuntimeError):
        await http.get('/boom')
    entry = next(line for line in lines if line['event'] == 'http.request')
    assert (entry['status'], entry['errorType'], entry['level']) == (500, 'RuntimeError', 'error')
    assert 'isi rahasia' not in json.dumps(lines)


async def test_error_tracking_sends_no_content(http, settings, monkeypatch):
    import sentry_sdk
    from sentry_sdk.transport import Transport

    from app.observability import configure_error_tracking

    sent = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            sent.append(envelope.get_event())

    @http.app.post('/boom')
    async def boom():
        local = 'variabel rahasia'
        raise RuntimeError(f'pesan rahasia {local}')

    original = sentry_sdk.init
    monkeypatch.setattr(sentry_sdk, 'init', lambda **options: original(**options, transport=Capture))
    monkeypatch.setattr(settings, 'sentry_dsn', settings.sentry_dsn.__class__('https://key@sentry.invalid/1'))
    configure_error_tracking(settings)
    try:
        with pytest.raises(RuntimeError):
            await http.post('/boom?q=rahasia', json={'isi': 'rahasia'}, headers={'X-CSRF-Token': 'rahasia', 'X-Forwarded-For': '203.0.113.7'})
    finally:
        original()
    assert 'RuntimeError' in [value['type'] for item in sent for value in item['exception']['values']]
    # Source lines around the error are kept, so look for the runtime values only.
    text = json.dumps([{k: v for k, v in item.items() if k != 'exception'} for item in sent] + [v['value'] for item in sent for v in item['exception']['values']])
    assert 'rahasia' not in text
    assert '203.0.113.7' not in text


def _alembic(url, *args):
    # The production server is never involved: the URL is a database created by the test.
    result = subprocess.run([sys.executable, '-m', 'alembic', *args], env={**os.environ, 'DATABASE_URL': url}, capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr[-2000:]


async def test_migrations_up_backfill_and_down(settings):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db import database_connection

    test_url = make_url(database_connection(settings.database_url.get_secret_value())[0])
    name = f'{test_url.database}_migrations'
    server = create_async_engine(test_url, isolation_level='AUTOCOMMIT')
    url = test_url.set(database=name)
    target = create_async_engine(url)
    try:
        async with server.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
        plain = url.render_as_string(hide_password=False)
        _alembic(plain, 'upgrade', '0001')
        async with target.begin() as conn:
            for statement in (
                "INSERT INTO principals (id, username, role, active) VALUES (gen_random_uuid(), 'm', 'admin', true)",
                "INSERT INTO categories (id, slug, data) VALUES (gen_random_uuid(), 'c', '{}')",
                "INSERT INTO authors (id, slug, data) VALUES (gen_random_uuid(), 'a', '{}')",
                "INSERT INTO media (id, public_id, asset_id, data, created_at) VALUES (gen_random_uuid(), 'p', 'a', '{}', now())",
                "INSERT INTO articles (id, owner_id, revision, slug, draft, created_at, updated_at) SELECT gen_random_uuid(), id, 1, s, '{}', now(), now() FROM principals, (VALUES ('terbit'), ('draf')) v(s)",
                (
                    'INSERT INTO published_snapshots (id, article_id, revision, slug, category_id, author_id, cover_media_id, data, published_at) '
                    "SELECT gen_random_uuid(), a.id, 1, a.slug, c.id, w.id, m.id, '{}', '2026-10-07T00:00:00Z' FROM articles a, categories c, authors w, media m WHERE a.slug = 'terbit'"
                ),
            ):
                await conn.execute(text(statement))
        await target.dispose()
        _alembic(plain, 'upgrade', 'head')
        async with target.connect() as conn:
            dates = dict((await conn.execute(text('SELECT slug, first_published_at FROM articles'))).all())
        await target.dispose()
        assert dates == {'terbit': datetime(2026, 10, 7, tzinfo=UTC), 'draf': None}
        _alembic(plain, 'check')
        _alembic(plain, 'downgrade', 'base')
        _alembic(plain, 'upgrade', 'head')
    finally:
        await target.dispose()
        async with server.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        await server.dispose()
