import asyncio
import json
import time
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.errors import AppError
from app.models import DailyQuota, EditorialRequest, GlobalLease, ValidatedCache
from app.schemas import ArticleCreate, GenerateInput
from app.services import content, editorial, gemini
from app.testing import FakeGeminiClient

BODY = [{'type': 'paragraph', 'children': [{'type': 'text', 'text': 'Kata bermakna ' * 120}]}]


@pytest.fixture
async def draft(db, ai_enabled, admin_principal_factory):
    owner = admin_principal_factory(username='admin-ai-limits')
    db.add(owner)
    await db.flush()
    article = await content.create_draft(db, owner, ArticleCreate(title='Judul uji', body=BODY))
    await db.commit()
    return owner, article


def _payload(article):
    return GenerateInput(articleDocumentId=article.documentId, idempotencyKey=uuid4())


async def _request(db, key):
    db.expire_all()
    return (await db.execute(select(EditorialRequest).where(EditorialRequest.idempotency_key == key))).scalar_one()


async def test_health_check_answers_while_the_provider_and_argon2_are_busy(http, db, draft, settings):
    class Slow(FakeGeminiClient):
        async def generate_metadata(self, text):
            await asyncio.sleep(2)
            return await super().generate_metadata(text)

    owner, article = draft
    call = asyncio.create_task(editorial.generate(db, settings, Slow(), owner, _payload(article)))
    logins = [asyncio.create_task(http.post('/api/admin/login', json={'username': f'x{i}', 'password': 'y'}, headers={'Origin': 'http://127.0.0.1:8000'})) for i in range(3)]
    slowest = 0.0
    while not call.done():
        started = time.perf_counter()
        assert (await http.get('/healthz')).status_code == 200
        slowest = max(slowest, time.perf_counter() - started)
        await asyncio.sleep(0.02)
    await asyncio.gather(call, *logins)
    assert slowest < 0.2


async def test_upload_runs_outside_the_event_loop(db, settings, monkeypatch):
    import io
    import threading

    import cloudinary.uploader
    from PIL import Image

    from app.services import media
    from app.testing import fake_upload

    seen = []

    def upload(body, **options):
        seen.append(threading.current_thread() is threading.main_thread())
        return fake_upload(body, **options)

    monkeypatch.setattr(cloudinary.uploader, 'upload', upload)
    image = io.BytesIO()
    Image.new('RGB', (8, 8)).save(image, 'PNG')
    await media.upload_media(db, settings, content=image.getvalue(), credit='', source_url='', license_='')
    assert seen == [False]


async def test_lease_outlives_the_whole_provider_budget(db, draft, settings):
    from app.db import Session

    owner, article = draft
    leases = []

    class Peek(FakeGeminiClient):
        async def generate_metadata(self, text):
            async with Session() as other:
                leases.append((await other.execute(select(GlobalLease.expires_at))).scalar_one())
            return await super().generate_metadata(text)

    started = datetime.now(UTC)
    await editorial.generate(db, settings, Peek(), owner, _payload(article))
    assert leases[0] - started > timedelta(milliseconds=settings.ai_timeout_ms + gemini.COUNT_TIMEOUT_MS)


async def test_whole_call_has_one_deadline(db, draft, settings, monkeypatch):
    owner, article = draft
    monkeypatch.setattr(editorial, '_provider_budget', lambda _settings: 0.1)

    class Stuck(FakeGeminiClient):
        async def count_tokens(self, text):
            await asyncio.sleep(5)

    payload = _payload(article)
    with pytest.raises(AppError) as exc:
        await editorial.generate(db, settings, Stuck(), owner, payload)
    assert exc.value.code == 'AI_TIMEOUT'
    assert (await _request(db, payload.idempotencyKey)).status == 'failed'
    assert (await editorial.usage(db, settings)).busy is False


async def test_no_transaction_is_open_during_the_provider_call(db, draft, settings):
    owner, article = draft
    states = []

    class Peek(FakeGeminiClient):
        async def generate_metadata(self, text):
            states.append(db.in_transaction())
            return await super().generate_metadata(text)

    await editorial.generate(db, settings, Peek(), owner, _payload(article))
    assert states == [False]


async def test_a_late_worker_cannot_store_its_result(db, draft, settings):
    owner, article = draft

    class TakenOver(FakeGeminiClient):
        async def generate_metadata(self, text):
            from app.db import Session

            async with Session() as other, other.begin():
                lease = (await other.execute(select(GlobalLease))).scalar_one()
                lease.fence += 1
                lease.owner_request_id = uuid4()
                lease.expires_at = datetime.now(UTC) + timedelta(seconds=60)
            return await super().generate_metadata(text)

    payload = _payload(article)
    with pytest.raises(AppError) as exc:
        await editorial.generate(db, settings, TakenOver(), owner, payload)
    assert exc.value.code == 'AI_TIMEOUT'
    row = await _request(db, payload.idempotencyKey)
    assert (row.status, row.result) == ('expired', None)
    assert (await db.execute(select(ValidatedCache))).first() is None
    assert (await editorial.usage(db, settings)).busy is True


async def test_two_requests_at_once_reach_the_provider_once(engine, draft, settings):
    from app.db import Session

    owner, article = draft
    calls = []

    class Counting(FakeGeminiClient):
        async def generate_metadata(self, text):
            calls.append(1)
            await asyncio.sleep(0.2)
            return await super().generate_metadata(text)

    async def run():
        async with Session() as session:
            return await editorial.generate(session, settings, Counting(), owner, _payload(article))

    results = await asyncio.gather(run(), run(), return_exceptions=True)
    assert len(calls) == 1
    assert [r.code for r in results if isinstance(r, AppError)] == ['AI_BUSY']


async def test_usage_is_recorded_and_summarised(db, draft, settings):
    owner, article = draft
    first = _payload(article)
    await editorial.generate(db, settings, FakeGeminiClient(), owner, first)
    await editorial.generate(db, settings, FakeGeminiClient(), owner, _payload(article))
    await db.commit()

    class Broken(FakeGeminiClient):
        async def generate_review(self, text):
            raise gemini.GeminiRateLimited('no')

    with pytest.raises(AppError):
        await editorial.review(db, settings, Broken(), owner, _payload(article))
    usage = (await _request(db, first.idempotencyKey)).provider_usage
    assert usage['model'] == 'gemini-test'
    assert (usage['inputTokens'], usage['outputTokens']) == (240, 40)
    assert usage['latencyMs'] >= 0

    stats = await editorial.stats(db)
    assert [p.days for p in stats.periods] == [7, 30]
    week = stats.periods[0]
    assert (week.requests, week.providerCalls, week.cacheHits, week.failures) == (3, 2, 1, 1)
    assert week.cacheHitRate == pytest.approx(1 / 3)
    assert week.failureRate == pytest.approx(0.5)
    assert (week.inputTokens, week.outputTokens) == (240, 40)


async def test_stats_without_requests_have_no_rates(db):
    week = (await editorial.stats(db)).periods[0]
    assert (week.requests, week.cacheHitRate, week.failureRate, week.averageLatencyMs) == (0, None, None, None)


def _real_client(settings, handler):
    from google.genai import types

    transport = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return gemini.RealGeminiClient(settings, types.HttpOptions(httpx_async_client=transport))


def _error(status, message):
    return lambda _request: httpx.Response(status, json={'error': {'code': status, 'message': message, 'status': 'X'}})


def _raise(exc_type):
    def handler(request):
        raise exc_type('boom', request=request)

    return handler


@pytest.mark.parametrize(
    'handler,expected',
    [
        (_raise(httpx.ReadTimeout), gemini.GeminiTimeout),
        (_raise(httpx.ConnectTimeout), gemini.GeminiTimeout),
        (_error(504, 'deadline'), gemini.GeminiTimeout),
        (_error(429, 'quota'), gemini.GeminiRateLimited),
        # The message contains "rate" (generateContent) but this is a configuration problem, not a limit.
        (_error(404, 'model is not supported for generateContent'), gemini.GeminiProviderError),
        (_error(503, 'overloaded'), gemini.GeminiProviderError),
        (_raise(httpx.ConnectError), gemini.GeminiProviderError),
    ],
)
async def test_provider_errors_are_mapped_by_type_and_status(ai_enabled, handler, expected):
    client = _real_client(ai_enabled, handler)
    for call in (client.count_tokens, client.generate_metadata):
        with pytest.raises(gemini.GeminiError) as exc:
            await call('teks')
        assert type(exc.value) is expected


async def test_real_client_returns_usage(ai_enabled):
    def handler(request):
        if 'countTokens' in str(request.url):
            return httpx.Response(200, json={'totalTokens': 12})
        text = json.dumps({'excerpt': 'a', 'metaDescription': 'b', 'suggestedTags': []})
        return httpx.Response(200, json={'candidates': [{'content': {'parts': [{'text': text}]}}], 'usageMetadata': {'promptTokenCount': 30, 'candidatesTokenCount': 7, 'thoughtsTokenCount': 5}})

    client = _real_client(ai_enabled, handler)
    assert await client.count_tokens('teks') == 12
    result = await client.generate_metadata('teks')
    assert result.data['excerpt'] == 'a'
    assert (result.input_tokens, result.output_tokens) == (30, 12)


async def test_the_quota_starts_again_on_the_next_utc_day(db, draft, settings, monkeypatch):
    owner, article = draft
    monkeypatch.setattr(settings, 'ai_daily_limit', 1)
    monkeypatch.setattr(editorial, 'today_utc', lambda: date(2026, 12, 31))
    await editorial.generate(db, settings, FakeGeminiClient(), owner, _payload(article))
    with pytest.raises(AppError, match='DAILY_QUOTA_EXCEEDED'):
        # A review is not in the cache, so it needs quota.
        await editorial.review(db, settings, FakeGeminiClient(), owner, _payload(article))
    usage = await editorial.usage(db, settings)
    assert (usage.used, usage.remaining, usage.resetsAt) == (1, 0, datetime(2027, 1, 1, tzinfo=UTC))
    await db.commit()

    monkeypatch.setattr(editorial, 'today_utc', lambda: date(2027, 1, 1))
    assert (await editorial.usage(db, settings)).remaining == 1
    assert (await editorial.review(db, settings, FakeGeminiClient(), owner, _payload(article))).quota.used == 1
    days = (await db.execute(select(DailyQuota.day, DailyQuota.used).order_by(DailyQuota.day))).all()
    assert [tuple(row) for row in days] == [(date(2026, 12, 31), 1), (date(2027, 1, 1), 1)]
