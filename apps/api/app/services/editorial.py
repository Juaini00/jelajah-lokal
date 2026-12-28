import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Float, case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import Session
from app.errors import AppError
from app.models import Article, DailyQuota, EditorialRequest, GlobalLease, Principal, ValidatedCache
from app.schemas import (
    ApplyInput,
    ApplyResponse,
    EditorialReview,
    GeneratedMetadata,
    GenerateInput,
    GenerateResponse,
    QuotaDTO,
    ReviewResponse,
    UsagePeriod,
    UsageResponse,
    UsageStats,
    body_text,
    meaningful_words,
)
from app.services import history
from app.services.content import load_owned_article
from app.services.gemini import (
    COUNT_TIMEOUT_MS,
    GeminiClient,
    GeminiProviderError,
    GeminiRateLimited,
    GeminiTimeout,
    Generation,
)

PROVIDER = 'gemini'
SCHEMA_VERSION = '1'
REVIEW_SCHEMA_VERSION = 'review-1'
MIN_WORDS = 100
PRECHECK_CHARS = 7000
LEASE_RESOURCE = 'gemini'
# Must stay longer than _provider_budget: 5 s token count + at most 30 s generation, leaving time to store the result.
LEASE = timedelta(seconds=60)
STATS_DAYS = (7, 30)


def today_utc() -> date:
    return datetime.now(UTC).date()


def resets_at() -> datetime:
    today = today_utc()
    return datetime(today.year, today.month, today.day, tzinfo=UTC) + timedelta(days=1)


def revision_fingerprint(article: Article) -> str:
    return hashlib.sha256(f'{article.id}:{article.revision}'.encode()).hexdigest()


def input_hash(text: str, model: str, prompt_version: str, schema_version: str) -> str:
    normalized = ' '.join(text.split())
    payload = f'{normalized}|{model}|id|{prompt_version}|{schema_version}'
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _squash(value: str) -> str:
    return ' '.join(value.split()).casefold()


def ground_review(raw: dict, text: str) -> EditorialReview:
    """Keep only claims quoted verbatim from the article (the model may not invent sentences), then validate."""
    haystack = _squash(text)
    claims = [c for c in raw.get('claims') or [] if isinstance(c, dict) and isinstance(c.get('quote'), str) and 3 <= len(c['quote'].strip()) <= 300 and _squash(c['quote']) in haystack]
    gaps = [g for g in raw.get('gaps') or [] if isinstance(g, dict)]
    return EditorialReview.model_validate({'summary': raw.get('summary'), 'claims': claims[:6], 'gaps': gaps[:4]})


@dataclass(frozen=True)
class Task:
    """One kind of AI call; all kinds share quota, the global lease, idempotency and the validated cache."""

    schema_version: str
    prompt_version: Callable[[Settings], str]
    call: Callable[[GeminiClient, str], Awaitable[Generation]]
    validate: Callable[[dict, str], BaseModel]


METADATA = Task(SCHEMA_VERSION, lambda s: s.ai_prompt_version, lambda c, t: c.generate_metadata(t), lambda raw, _: GeneratedMetadata.model_validate(raw))
REVIEW = Task(REVIEW_SCHEMA_VERSION, lambda s: s.ai_review_prompt_version, lambda c, t: c.generate_review(t), ground_review)


async def usage(db: AsyncSession, settings: Settings) -> UsageResponse:
    today = today_utc()
    quota = (await db.execute(select(DailyQuota).where(DailyQuota.provider == PROVIDER, DailyQuota.day == today))).scalar_one_or_none()
    used = quota.used if quota else 0
    limit_calls = quota.limit_calls if quota else settings.ai_daily_limit
    lease = (await db.execute(select(GlobalLease).where(GlobalLease.resource == LEASE_RESOURCE))).scalar_one_or_none()
    # Same condition the reservation uses: a finished request releases ownership before the lease would expire.
    busy = bool(lease and lease.owner_request_id is not None and lease.expires_at and lease.expires_at > datetime.now(UTC))
    return UsageResponse(
        provider='gemini',
        enabled=settings.ai_enabled and bool(settings.gemini_model) and bool(settings.gemini_api_key.get_secret_value()),
        used=used,
        limit=limit_calls,
        remaining=max(0, limit_calls - used),
        resetsAt=resets_at(),
        busy=busy,
    )


def _require_enabled(settings: Settings) -> None:
    if not (settings.ai_enabled and settings.gemini_model and settings.gemini_api_key.get_secret_value()):
        raise AppError('AI_NOT_CONFIGURED')


async def generate(db: AsyncSession, settings: Settings, client: GeminiClient, principal: Principal, payload: GenerateInput) -> GenerateResponse:
    request_id, article_id, fingerprint, result, cache_hit, quota = await _run(db, settings, client, principal, payload, METADATA)
    return GenerateResponse(requestId=request_id, articleDocumentId=article_id, revisionFingerprint=fingerprint, result=result, cacheHit=cache_hit, quota=quota)


async def review(db: AsyncSession, settings: Settings, client: GeminiClient, principal: Principal, payload: GenerateInput) -> ReviewResponse:
    """Read-only editorial check: flags verifiable claims and missing practical info. Never mutates the draft."""
    request_id, article_id, fingerprint, result, cache_hit, quota = await _run(db, settings, client, principal, payload, REVIEW)
    return ReviewResponse(requestId=request_id, articleDocumentId=article_id, revisionFingerprint=fingerprint, result=result, cacheHit=cache_hit, quota=quota)


async def _quota(db: AsyncSession, settings: Settings) -> QuotaDTO:
    current = await usage(db, settings)
    return QuotaDTO(used=current.used, limit=current.limit, remaining=current.remaining)


async def stats(db: AsyncSession) -> UsageStats:
    """AI use over the last 7 and 30 days, for everyone: the quota is shared too."""
    now = datetime.now(UTC)
    usage = EditorialRequest.provider_usage
    # Only requests that reserved quota went to the provider; the rest were answered from the cache.
    called = EditorialRequest.quota_date.is_not(None)
    periods = []
    for days in STATS_DAYS:
        row = (
            await db.execute(
                select(
                    func.count().label('requests'),
                    func.count(case((called, 1))).label('provider_calls'),
                    func.count(case((EditorialRequest.cache_hit, 1))).label('cache_hits'),
                    func.count(case((called & EditorialRequest.status.in_(('failed', 'expired')), 1))).label('failures'),
                    func.coalesce(func.sum(usage['inputTokens'].astext.cast(Float)), 0).label('input_tokens'),
                    func.coalesce(func.sum(usage['outputTokens'].astext.cast(Float)), 0).label('output_tokens'),
                    func.avg(usage['latencyMs'].astext.cast(Float)).label('latency'),
                ).where(EditorialRequest.created_at > now - timedelta(days=days))
            )
        ).one()
        periods.append(
            UsagePeriod(
                days=days,
                requests=row.requests,
                providerCalls=row.provider_calls,
                cacheHits=row.cache_hits,
                cacheHitRate=row.cache_hits / row.requests if row.requests else None,
                failures=row.failures,
                failureRate=row.failures / row.provider_calls if row.provider_calls else None,
                inputTokens=int(row.input_tokens),
                outputTokens=int(row.output_tokens),
                averageLatencyMs=round(row.latency) if row.latency is not None else None,
            )
        )
    return UsageStats(periods=periods)


def _provider_budget(settings: Settings) -> float:
    """Seconds for the token count and the generation together."""
    return (COUNT_TIMEOUT_MS + settings.ai_timeout_ms) / 1000


async def _run(db: AsyncSession, settings: Settings, client: GeminiClient, principal: Principal, payload: GenerateInput, task: Task):
    _require_enabled(settings)
    article = await load_owned_article(db, principal, payload.articleDocumentId)
    text = body_text(article.draft.get('body') or [])
    if meaningful_words(text) < MIN_WORDS:
        raise AppError('INPUT_TOO_SHORT')
    if len(text) > PRECHECK_CHARS:
        raise AppError('INPUT_TOO_LONG')

    existing = (await db.execute(select(EditorialRequest).where(EditorialRequest.principal_id == principal.id, EditorialRequest.idempotency_key == payload.idempotencyKey))).scalar_one_or_none()
    fingerprint = revision_fingerprint(article)

    if existing is not None:
        if existing.article_id != article.id or existing.schema_version != task.schema_version:
            raise AppError('IDEMPOTENCY_CONFLICT')
        if existing.status in ('reserved', 'running'):
            if existing.expires_at and existing.expires_at > datetime.now(UTC):
                raise AppError('AI_BUSY')
            raise AppError('AI_REQUEST_EXPIRED')
        if existing.status in ('failed', 'expired'):
            raise AppError('AI_REQUEST_EXPIRED')
        if existing.status in ('succeeded', 'applied'):
            return existing.id, article.id, existing.revision_fingerprint, task.validate(existing.result, text), existing.cache_hit, await _quota(db, settings)
        raise AppError('IDEMPOTENCY_CONFLICT')

    prompt_version = task.prompt_version(settings)
    cache_key = input_hash(text, settings.gemini_model, prompt_version, task.schema_version)
    cached = (await db.execute(select(ValidatedCache).where(ValidatedCache.key == cache_key))).scalar_one_or_none()
    now = datetime.now(UTC)
    if cached is not None and cached.expires_at > now:
        request = EditorialRequest(
            principal_id=principal.id,
            article_id=article.id,
            idempotency_key=payload.idempotencyKey,
            input_hash=cache_key,
            revision_fingerprint=fingerprint,
            model=settings.gemini_model,
            prompt_version=prompt_version,
            schema_version=task.schema_version,
            status='succeeded',
            result=cached.result,
            cache_hit=True,
            completed_at=now,
        )
        db.add(request)
        await db.flush()
        return request.id, article.id, fingerprint, task.validate(cached.result, text), True, await _quota(db, settings)

    # Reserve lease + quota in a short, independent transaction.
    async with Session() as reserve_db, reserve_db.begin():
        # Two first-ever requests may race to create this row.
        await reserve_db.execute(insert(GlobalLease).values(resource=LEASE_RESOURCE, fence=0).on_conflict_do_nothing())
        lease = (await reserve_db.execute(select(GlobalLease).where(GlobalLease.resource == LEASE_RESOURCE).with_for_update())).scalar_one()
        if lease.owner_request_id is not None and lease.expires_at and lease.expires_at > datetime.now(UTC):
            raise AppError('AI_BUSY')
        quota_row = (await reserve_db.execute(select(DailyQuota).where(DailyQuota.provider == PROVIDER, DailyQuota.day == today_utc()).with_for_update())).scalar_one_or_none()
        if quota_row is None:
            quota_row = DailyQuota(provider=PROVIDER, day=today_utc(), used=0, limit_calls=settings.ai_daily_limit)
            reserve_db.add(quota_row)
            await reserve_db.flush()
        if quota_row.used >= quota_row.limit_calls:
            raise AppError('DAILY_QUOTA_EXCEEDED')
        quota_row.used += 1
        request = EditorialRequest(
            principal_id=principal.id,
            article_id=article.id,
            idempotency_key=payload.idempotencyKey,
            input_hash=cache_key,
            revision_fingerprint=fingerprint,
            model=settings.gemini_model,
            prompt_version=prompt_version,
            schema_version=task.schema_version,
            status='running',
            quota_date=today_utc(),
        )
        reserve_db.add(request)
        await reserve_db.flush()
        lease.fence += 1
        lease.owner_request_id = request.id
        lease.expires_at = datetime.now(UTC) + LEASE
        request.lease_fence = lease.fence
        request.expires_at = lease.expires_at
        request_id = request.id
        fence = lease.fence

    # End the caller's read transaction too: no connection may wait for the provider.
    await db.commit()

    started = time.monotonic()
    generation: Generation | None = None
    failure: str | None = None
    try:
        async with asyncio.timeout(_provider_budget(settings)):
            if await client.count_tokens(text) > settings.ai_max_input_tokens:
                raise AppError('INPUT_TOO_LONG')
            generation = await task.call(client, text)
        validated = task.validate(generation.data, text)
    except AppError as exc:
        failure = exc.code
    except (GeminiTimeout, TimeoutError):
        failure = 'AI_TIMEOUT'
    except GeminiRateLimited:
        failure = 'PROVIDER_RATE_LIMITED'
    except GeminiProviderError:
        failure = 'AI_PROVIDER_ERROR'
    except Exception:  # noqa: BLE001 - whatever happened, the lease must be released
        failure = 'INVALID_AI_OUTPUT'
    provider_usage = {
        'model': settings.gemini_model,
        'inputTokens': generation.input_tokens if generation else None,
        'outputTokens': generation.output_tokens if generation else None,
        'latencyMs': round((time.monotonic() - started) * 1000),
    }
    result = None if failure else validated.model_dump(mode='json')
    if not await _finish(request_id, fence, provider_usage, failure, result, cache_key, settings.ai_cache_ttl_days):
        raise AppError('AI_TIMEOUT')
    if failure:
        raise AppError(failure)
    return request_id, article.id, fingerprint, validated, False, await _quota(db, settings)


async def _finish(request_id: UUID, fence: int, provider_usage: dict, failure: str | None, result: dict | None, cache_key: str, cache_days: int) -> bool:
    """Store the outcome and release the lease. False when the lease expired and another request took over: nothing is kept then."""
    async with Session() as db, db.begin():
        now = datetime.now(UTC)
        # Locked, so a new request cannot take the lease between this check and the commit.
        lease = (await db.execute(select(GlobalLease).where(GlobalLease.resource == LEASE_RESOURCE).with_for_update())).scalar_one()
        owned = lease.fence == fence
        row = (await db.execute(select(EditorialRequest).where(EditorialRequest.id == request_id))).scalar_one_or_none()
        if row is not None:
            row.status = 'expired' if not owned else 'failed' if failure else 'succeeded'
            row.error_code = failure if owned else 'AI_TIMEOUT'
            row.result = result if owned else None
            row.provider_usage = provider_usage
            row.completed_at = now
        if not owned:
            return False
        lease.owner_request_id = None
        if result is not None:
            entry = {'result': result, 'expires_at': now + timedelta(days=cache_days)}
            await db.execute(insert(ValidatedCache).values(key=cache_key, **entry).on_conflict_do_update(index_elements=[ValidatedCache.key], set_=entry))
        return True


async def apply(db: AsyncSession, principal: Principal, payload: ApplyInput):
    request = (await db.execute(select(EditorialRequest).where(EditorialRequest.id == payload.requestId).with_for_update())).scalar_one_or_none()
    if request is None or request.principal_id != principal.id:
        raise AppError('ARTICLE_NOT_FOUND')
    if request.status == 'applied':
        replay_payload = {f: getattr(payload.values, f) for f in payload.selectedFields}
        if request.applied_payload != replay_payload or set(payload.selectedFields) != set((request.applied_response or {}).get('selectedFields', [])):
            raise AppError('IDEMPOTENCY_CONFLICT')
        return ApplyResponse(
            requestId=request.id,
            articleDocumentId=request.article_id,
            applied=True,
            draftRevision=request.applied_response['draftRevision'],
            selectedFields=request.applied_response['selectedFields'],
        )
    if request.status != 'succeeded' or request.schema_version != SCHEMA_VERSION:
        # Review results are advisory only and can never be applied to a draft.
        raise AppError('IDEMPOTENCY_CONFLICT')
    article = await load_owned_article(db, principal, request.article_id, lock=True)
    if revision_fingerprint(article) != request.revision_fingerprint:
        raise AppError('ARTICLE_CHANGED')
    before, before_at = article.draft, article.updated_at
    draft = dict(before)
    values = payload.values
    for field in payload.selectedFields:
        draft[field] = getattr(values, field)
    article.draft = draft
    article.revision += 1
    article.updated_at = datetime.now(UTC)
    request.status = 'applied'
    request.applied_payload = {f: getattr(values, f) for f in payload.selectedFields}
    request.applied_response = {'draftRevision': article.revision, 'selectedFields': payload.selectedFields}
    request.applied_at = datetime.now(UTC)
    await db.flush()
    await history.record(db, article, principal, 'metadata_applied', before=before, before_at=before_at)
    return ApplyResponse(
        requestId=request.id,
        articleDocumentId=article.id,
        applied=True,
        draftRevision=article.revision,
        selectedFields=payload.selectedFields,
    )
