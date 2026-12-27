"""Reader search over published sections: PostgreSQL full text and vectors, combined with Reciprocal Rank Fusion."""

import hashlib
import hmac
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import Session
from app.errors import AppError
from app.models import DailyQuota, RequestThrottle, SearchQueryCache
from app.observability import log_event
from app.schemas import PublicName, PublicSearch, SearchHit, SearchMeta, SearchSection
from app.services.embeddings import QUERY_TIMEOUT_S, Embedder, query_input
from app.services.gemini import GeminiError

QUERY_MIN, QUERY_MAX = 2, 80
MAX_HITS = 5
RRF_K = 60
QUOTA_PROVIDER = 'gemini-search'
VISITOR_LIMIT = 10
WINDOW = timedelta(minutes=1)

# Below both thresholds a section is not shown at all: an empty result is better than a forced one.
# Chosen on the "dev" half of evals/search/queries.json and measured on the other half; see evals/search/README.md.
MIN_TEXT_SCORE = 0.35
# Not chosen yet: no real vectors were available. Keep SEARCH_SEMANTIC_ENABLED off until evaluate_search has been run with --embed.
MIN_SIMILARITY = 0.6

# Words that say nothing about the subject. PostgreSQL has an Indonesian stemmer but no Indonesian stop word list.
STOP_WORDS = frozenset(
    ['ada', 'adalah', 'agar', 'akan', 'aku', 'anda', 'apa', 'apakah', 'atau', 'bagaimana', 'bagi', 'bagus', 'bahwa', 'banyak', 'beberapa', 'bisa', 'boleh', 'buat', 'bukan', 'cara', 'cari', 'cocok', 'dalam', 'dan', 'dapat', 'dari', 'dengan', 'di', 'dimana', 'dong', 'enak', 'gimana', 'hal', 'hanya', 'harus', 'ingin', 'ini', 'itu', 'jadi', 'jangan', 'jika', 'juga', 'kah', 'kalau', 'kami', 'kamu', 'kapan', 'karena', 'ke', 'kenapa', 'kita', 'ku', 'lagi', 'lah', 'lain', 'lebih', 'mana', 'mau', 'mengapa', 'mereka', 'nggak', 'nih', 'nya', 'oleh', 'orang', 'pada', 'paling', 'para', 'per', 'perlu', 'pernah', 'punya', 'saat', 'saja', 'sambil', 'sampai', 'sangat', 'saya', 'sebagai', 'sebuah', 'sedang', 'sekitar', 'semua', 'seperti', 'serta', 'siapa', 'sih', 'suatu', 'sudah', 'supaya', 'tapi', 'tentang', 'tetap', 'tidak', 'untuk', 'yang', 'yg']
)

_RANK = text("""
WITH terms AS (
    SELECT DISTINCT unnest(tsvector_to_array(to_tsvector('indonesian', :words))) AS term
), vocabulary AS (
    SELECT word, ndoc FROM ts_stat('SELECT tsv FROM search_chunks')
), sections AS (
    SELECT count(*) AS total FROM search_chunks
), matched AS (
    -- The word itself, or the most similar known word for a typo. A word nobody wrote about keeps its full weight below,
    -- so a query that is mostly about something else scores low.
    SELECT terms.term, best.word, coalesce(best.closeness, 0) AS closeness,
           ln(1 + (sections.total - coalesce(best.ndoc, 0) + 0.5) / (coalesce(best.ndoc, 0) + 0.5)) AS weight
    FROM terms CROSS JOIN sections LEFT JOIN LATERAL (
        SELECT word, ndoc, CASE WHEN word = terms.term THEN 1 ELSE similarity(word, terms.term) END AS closeness
        FROM vocabulary
        WHERE word = terms.term OR (length(terms.term) >= 4 AND similarity(word, terms.term) >= :min_closeness)
        ORDER BY closeness DESC, ndoc DESC, word LIMIT 1
    ) best ON true
), text_scores AS (
    SELECT chunk.id, sum(matched.weight * matched.closeness) / (SELECT sum(weight) FROM matched) AS score,
           -- Only for the order: a word in the title or heading says more about the section than one in passing.
           coalesce(sum(matched.weight * matched.closeness) FILTER (WHERE chunk.tsv @@ (quote_literal(matched.word) || '\\:A')::tsquery), 0)
               / (SELECT sum(weight) FROM matched) AS title_score
    FROM search_chunks chunk JOIN matched ON matched.word IS NOT NULL AND chunk.tsv @@ quote_literal(matched.word)::tsquery
    GROUP BY chunk.id
), scored AS (
    SELECT chunk.id, coalesce(text_scores.score, 0)::float AS text_score,
           (coalesce(text_scores.score, 0) + coalesce(text_scores.title_score, 0))::float AS text_order,
           CASE WHEN chunk.model = :model THEN 1 - (chunk.embedding <=> CAST(CAST(:vector AS text) AS vector)) END AS similarity
    FROM search_chunks chunk LEFT JOIN text_scores ON text_scores.id = chunk.id
)
SELECT snapshot.slug, chunk.title, chunk.heading, chunk.anchor, chunk.text, scored.text_score, scored.text_order, scored.similarity,
       category.slug AS category_slug, category.data->>'name' AS category_name,
       ts_headline('indonesian', chunk.text,
                   coalesce((SELECT string_agg(quote_literal(word), ' | ') FROM matched WHERE word IS NOT NULL), quote_literal('-'))::tsquery,
                   'StartSel="", StopSel="", MaxWords=34, MinWords=18, ShortWord=0') AS snippet
FROM scored
JOIN search_chunks chunk ON chunk.id = scored.id
-- Deleting a snapshot already removes its sections; this join keeps unpublished text out even if that ever fails.
JOIN articles article ON article.published_snapshot_id = chunk.snapshot_id
JOIN published_snapshots snapshot ON snapshot.id = chunk.snapshot_id
JOIN categories category ON category.id = snapshot.category_id
WHERE scored.text_score >= :min_text OR scored.similarity >= :min_similarity
ORDER BY snapshot.slug, chunk.position
""")
MIN_CLOSENESS = 0.45


def normalize(query: str) -> str:
    # Control characters would reach the page title and the provider; PostgreSQL refuses NUL.
    clean = ' '.join(re.sub(r'[\x00-\x1f\x7f]', ' ', query).split())
    if not QUERY_MIN <= len(clean) <= QUERY_MAX:
        raise AppError('INVALID_REQUEST', fields=[{'field': 'q', 'message': f'Isi {QUERY_MIN}–{QUERY_MAX} karakter.'}])
    return clean


def keyed_hash(settings: Settings, value: str) -> str:
    return hmac.new(settings.admin_session_secret.get_secret_value().encode(), value.encode(), hashlib.sha256).hexdigest()


async def throttle(key: str, limit: int) -> None:
    """Fixed one-minute window, counted before any work is done."""
    now = datetime.now(UTC)
    expired = RequestThrottle.window_started_at <= now - WINDOW
    stmt = insert(RequestThrottle).values(key=key, hits=1, window_started_at=now)
    stmt = stmt.on_conflict_do_update(
        index_elements=[RequestThrottle.key],
        set_={'hits': case((expired, 1), else_=RequestThrottle.hits + 1), 'window_started_at': case((expired, now), else_=RequestThrottle.window_started_at)},
    ).returning(RequestThrottle.hits, RequestThrottle.window_started_at)
    async with Session() as db, db.begin():
        hits, started = (await db.execute(stmt)).one()
    if hits > limit:
        raise AppError('SEARCH_RATE_LIMITED', headers={'Retry-After': str(max(1, int((started + WINDOW - now).total_seconds()) + 1))})


async def limit_visitor(settings: Settings, visitor: str) -> None:
    await throttle(keyed_hash(settings, f'search:visitor:{visitor}'), VISITOR_LIMIT)


async def _reserve_embedding(settings: Settings) -> bool:
    """Take one call from today's search allowance. The editorial quota is another row and is never touched."""
    today = datetime.now(UTC).date()
    limit = settings.search_daily_limit
    stmt = insert(DailyQuota).values(provider=QUOTA_PROVIDER, day=today, used=1, limit_calls=limit)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DailyQuota.provider, DailyQuota.day],
        set_={'used': DailyQuota.used + 1, 'limit_calls': limit},
        where=DailyQuota.used < limit,
    ).returning(DailyQuota.used)
    async with Session() as db, db.begin():
        return (await db.execute(stmt)).scalar_one_or_none() is not None


async def query_vector(settings: Settings, embedder: Embedder | None, query: str) -> list[float] | None:
    """The query's vector, or None when search has to do without: off, allowance used up, or the provider failed."""
    if embedder is None:
        return None
    model = settings.search_embedding_model
    key = keyed_hash(settings, f'search:query:{model}:{query.casefold()}')
    now = datetime.now(UTC)
    async with Session() as db:
        cached = await db.get(SearchQueryCache, key)
    if cached is not None and cached.expires_at > now:
        return cached.embedding
    if not await _reserve_embedding(settings):
        log_event('warning', 'search.embedding.skipped', errorCode='DAILY_LIMIT')
        return None
    try:
        vector = (await embedder.embed([query_input(query)], timeout=QUERY_TIMEOUT_S))[0]
    except GeminiError as exc:
        log_event('warning', 'search.embedding.failed', errorCode=type(exc).__name__)
        return None
    expires_at = now + timedelta(days=settings.search_cache_ttl_days)
    stmt = insert(SearchQueryCache).values(key=key, embedding=vector, expires_at=expires_at)
    async with Session() as db, db.begin():
        await db.execute(stmt.on_conflict_do_update(index_elements=[SearchQueryCache.key], set_={'embedding': stmt.excluded.embedding, 'expires_at': expires_at}))
    return vector


async def rank(db: AsyncSession, query: str, vector: list[float] | None, model: str, *, min_text: float = MIN_TEXT_SCORE, min_similarity: float = MIN_SIMILARITY) -> list[SearchHit]:
    """Sections that pass a threshold, fused by rank; the best one stands for its article."""
    words = ' '.join(word for word in re.findall(r"[^\W_]+(?:['’-][^\W_]+)*", query.casefold()) if word not in STOP_WORDS)
    params = {
        'words': words,
        'vector': None if vector is None else '[' + ','.join(map(repr, vector)) + ']',
        'model': model,
        'min_text': min_text,
        'min_similarity': min_similarity,
        'min_closeness': MIN_CLOSENESS,
    }
    rows = (await db.execute(_RANK, params)).all()
    fused = dict.fromkeys(range(len(rows)), 0.0)
    for gate, minimum, order in (('text_score', min_text, 'text_order'), ('similarity', min_similarity, 'similarity')):
        passing = [i for i, row in enumerate(rows) if (getattr(row, gate) or 0) >= minimum]
        for place, i in enumerate(sorted(passing, key=lambda i: -getattr(rows[i], order)), start=1):
            fused[i] += 1 / (RRF_K + place)
    hits: dict[str, SearchHit] = {}
    for i in sorted(fused, key=lambda i: -fused[i]):
        row = rows[i]
        if row.slug not in hits:
            hits[row.slug] = SearchHit(
                slug=row.slug,
                title=row.title,
                category=PublicName(name=row.category_name, slug=row.category_slug),
                section=SearchSection(heading=row.heading, anchor=row.anchor) if row.heading else None,
                snippet=_snippet(row.snippet, row.text),
            )
    return list(hits.values())[:MAX_HITS]


def _snippet(part: str, full: str) -> str:
    part, full = ' '.join(part.split()), ' '.join(full.split())
    if not part:
        return ''
    return f'{"" if full.startswith(part) else "… "}{part}{"" if full.endswith(part) else " …"}'


async def search(db: AsyncSession, settings: Settings, embedder: Embedder | None, query: str) -> PublicSearch:
    query = normalize(query)
    vector = await query_vector(settings, embedder, query)
    hits = await rank(db, query, vector, settings.search_embedding_model)
    return PublicSearch(data=hits, meta=SearchMeta(query=query, mode='text' if vector is None else 'hybrid'))
