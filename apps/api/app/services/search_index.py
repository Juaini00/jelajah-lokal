"""Search index of published snapshots: sections are written with the publish, vectors are added afterwards."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Session
from app.models import EMBEDDING_DIMENSIONS, Article, PublishedSnapshot, SearchChunk, SearchIndexState
from app.observability import log_event
from app.schemas import inline_text
from app.services.embeddings import DOCUMENT_TIMEOUT_S, Embedder, document_input
from app.services.gemini import GeminiError

# A long section is split between blocks, so its vector still stands for one subject. All parts share the anchor.
MAX_SECTION_CHARS = 1200
EMBED_BATCH = 50
# Closing notes about the article itself. They list what the article does NOT contain ("tidak ada harga tiket, jam buka"),
# so both search methods would offer them as an answer to exactly those questions.
SKIPPED_ANCHOR = 'catatan-sumber'


@dataclass
class Section:
    heading: str
    anchor: str
    text: str


def _anchor(text: str, used: dict[str, int]) -> str:
    """Must match outline() in apps/web/src/lib/article.ts; both are tested against contracts/anchor-cases.json."""
    plain = re.sub(r'[\u0300-\u036f]', '', unicodedata.normalize('NFKD', text)).lower()
    base = re.sub(r'[^a-z0-9]+', '-', plain).strip('-')[:60] or 'bagian'
    used[base] = used.get(base, 0) + 1
    return f'{base}-{used[base]}' if used[base] > 1 else base


def split_sections(body: list[dict], excerpt: str = '') -> list[Section]:
    """Sections by H2/H3. The excerpt opens the part before the first heading: readers see it there too."""
    used: dict[str, int] = {}
    groups: list[tuple[str, str, list[str]]] = [('', '', [excerpt.strip()] if excerpt.strip() else [])]
    for block in body:
        if block['type'] == 'image':
            continue
        if block['type'] == 'heading':
            heading = inline_text(block['children']).strip()
            if heading:
                groups.append((heading, _anchor(heading, used), []))
            continue
        lines = block['items'] if block['type'] == 'list' else [block['children']]
        text = '\n'.join(filter(None, (inline_text(line).strip() for line in lines)))
        if text:
            groups[-1][2].append(text)
    sections = []
    for heading, anchor, blocks in groups:
        if anchor.startswith(SKIPPED_ANCHOR):
            continue
        part: list[str] = []
        for text in blocks:
            if part and sum(map(len, part)) + len(text) > MAX_SECTION_CHARS:
                sections.append(Section(heading, anchor, '\n'.join(part)))
                part = []
            part.append(text)
        # A heading directly followed by a smaller heading has no text of its own, but its words still count.
        if part or heading:
            sections.append(Section(heading, anchor, '\n'.join(part)))
    return sections


async def add_snapshot(db: AsyncSession, snapshot: PublishedSnapshot, *, replaces: PublishedSnapshot | None = None) -> None:
    """Write the sections of a snapshot in the caller's transaction. Unchanged sections keep their vector."""
    known: dict[str, SearchChunk] = {}
    if replaces is not None:
        rows = (await db.execute(select(SearchChunk).where(SearchChunk.snapshot_id == replaces.id, SearchChunk.embedding.is_not(None)))).scalars()
        known = {row.content_hash: row for row in rows}
    models = set()
    title = snapshot.data['title']
    for position, section in enumerate(split_sections(snapshot.data['body'], snapshot.data.get('excerpt') or '')):
        digest = hashlib.sha256(document_input(title, section.heading, section.text).encode()).hexdigest()
        old = known.get(digest)
        models.add(old.model if old else None)
        db.add(
            SearchChunk(
                article_id=snapshot.article_id,
                snapshot_id=snapshot.id,
                position=position,
                title=title,
                heading=section.heading,
                anchor=section.anchor,
                text=section.text,
                content_hash=digest,
                embedding=old.embedding if old else None,
                model=old.model if old else None,
                dimensions=old.dimensions if old else None,
            )
        )
    complete = len(models) == 1 and None not in models
    db.add(SearchIndexState(snapshot_id=snapshot.id, status='ready' if complete else 'pending', model=models.pop() if complete else None, attempts=0))
    await db.flush()


async def add_missing() -> int:
    """Sections for live snapshots published before the index existed."""
    async with Session() as db, db.begin():
        stmt = (
            select(PublishedSnapshot)
            .join(Article, Article.published_snapshot_id == PublishedSnapshot.id)
            .where(~select(SearchIndexState.snapshot_id).where(SearchIndexState.snapshot_id == PublishedSnapshot.id).exists())
            # An unpublish at the same moment waits, then removes what was added here.
            .with_for_update(of=PublishedSnapshot, skip_locked=True)
        )
        snapshots = (await db.execute(stmt)).scalars().all()
        for snapshot in snapshots:
            await add_snapshot(db, snapshot)
    return len(snapshots)


async def embed_pending(embedder: Embedder, model: str) -> dict[str, int]:
    """Make the missing vectors of every snapshot that is not ready for `model`, earlier failures included.

    Never raises for a provider failure: it is stored per snapshot and the next publish or `scripts.index_search` retries.
    """
    counts = {'ready': 0, 'failed': 0}
    async with Session() as db:
        stmt = select(SearchIndexState.snapshot_id).where(or_(SearchIndexState.status != 'ready', SearchIndexState.model.is_distinct_from(model)))
        snapshot_ids = (await db.execute(stmt.order_by(SearchIndexState.updated_at))).scalars().all()
    for snapshot_id in snapshot_ids:
        try:
            await _embed_snapshot(snapshot_id, embedder, model)
            counts['ready'] += 1
        except GeminiError as exc:
            counts['failed'] += 1
            await _set_state(snapshot_id, status='failed', model=None, error_code=type(exc).__name__)
            log_event('error', 'search.index.failed', snapshotId=str(snapshot_id), errorCode=type(exc).__name__)
    return counts


async def _embed_snapshot(snapshot_id: UUID, embedder: Embedder, model: str) -> None:
    async with Session() as db:
        stmt = select(SearchChunk.id, SearchChunk.title, SearchChunk.heading, SearchChunk.text)
        stmt = stmt.where(SearchChunk.snapshot_id == snapshot_id, SearchChunk.model.is_distinct_from(model)).order_by(SearchChunk.position)
        rows = (await db.execute(stmt)).all()
    # No transaction is open during the provider calls.
    for start in range(0, len(rows), EMBED_BATCH):
        batch = rows[start : start + EMBED_BATCH]
        vectors = await embedder.embed([document_input(row.title, row.heading, row.text) for row in batch], timeout=DOCUMENT_TIMEOUT_S)
        async with Session() as db, db.begin():
            for row, vector in zip(batch, vectors, strict=True):
                # Matches nothing if the article was unpublished or republished in the meantime.
                await db.execute(update(SearchChunk).where(SearchChunk.id == row.id).values(embedding=vector, model=model, dimensions=EMBEDDING_DIMENSIONS))
    await _set_state(snapshot_id, status='ready', model=model, error_code=None)


async def _set_state(snapshot_id: UUID, *, status: str, model: str | None, error_code: str | None) -> None:
    async with Session() as db, db.begin():
        values = {'status': status, 'model': model, 'error_code': error_code, 'attempts': SearchIndexState.attempts + 1, 'updated_at': datetime.now(timezone.utc)}
        await db.execute(update(SearchIndexState).where(SearchIndexState.snapshot_id == snapshot_id).values(**values))


async def status_counts() -> dict[str, int]:
    async with Session() as db:
        rows = (await db.execute(select(SearchIndexState.status, func.count()).group_by(SearchIndexState.status))).all()
    return {'pending': 0, 'ready': 0, 'failed': 0, **dict(rows)}
