"""Version history and activity log of drafts. Every change is recorded in the transaction that makes it."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.errors import AppError
from app.models import Article, DraftEvent, Principal
from app.schemas import Actor, DraftEventDTO, DraftVersion, WritingFields

# Autosaves of one writing session become one version, or a long session would bury the versions worth going back to.
MERGE_WINDOW = timedelta(minutes=10)
LIMIT = 200
AGENT_PREFIX = 'agent:'
SHARED_KEY_PRINCIPAL = 'mcp-service'


def actor(principal: Principal) -> Actor:
    if principal.role != 'service':
        return Actor(name=principal.username, kind='user')
    return Actor(name='kunci bersama' if principal.username == SHARED_KEY_PRINCIPAL else principal.username.removeprefix(AGENT_PREFIX), kind='agent')


async def record(
    db: AsyncSession,
    article: Article,
    principal: Principal,
    action: str,
    *,
    before: dict | None = None,
    before_at: datetime | None = None,
    autosave: bool = False,
    restored_from: int | None = None,
) -> None:
    """Call after changing the article. `before` is the draft it replaced, when the content changed."""
    moment = datetime.now(UTC)
    changed = before is not None
    fields = [key for key in article.draft if article.draft[key] != before.get(key)] if changed else []
    if changed:
        known = select(DraftEvent.id).where(DraftEvent.article_id == article.id, DraftEvent.revision == article.revision - 1, DraftEvent.draft.is_not(None))
        if await db.scalar(known) is None:
            # Last changed by a release without history: keep what this change replaces.
            db.add(
                DraftEvent(
                    article_id=article.id,
                    article_title=before.get('title') or '',
                    action='baseline',
                    revision=article.revision - 1,
                    fields=[],
                    draft=before,
                    started_at=before_at or moment,
                    created_at=before_at or moment,
                )
            )
        if autosave:
            latest = await db.scalar(select(DraftEvent).where(DraftEvent.article_id == article.id).order_by(DraftEvent.created_at.desc(), DraftEvent.revision.desc()).limit(1))
            if latest and latest.action == 'saved' and latest.autosave and latest.principal_id == principal.id and latest.started_at > moment - MERGE_WINDOW:
                latest.article_title = article.draft['title']
                latest.revision = article.revision
                latest.fields = [key for key in article.draft if key in latest.fields or key in fields]
                latest.draft = article.draft
                latest.created_at = moment
                await db.flush()
                return
    db.add(
        DraftEvent(
            article_id=None if action == 'deleted' else article.id,
            article_title=article.draft['title'],
            principal_id=principal.id,
            action=action,
            revision=article.revision,
            autosave=autosave,
            fields=fields,
            restored_from=restored_from,
            draft=article.draft if changed or action == 'created' else None,
            started_at=moment,
            created_at=moment,
        )
    )
    await db.flush()


async def forget_versions(db: AsyncSession, article_id: UUID) -> None:
    """Deleting a draft is permanent for its text too; only what happened stays."""
    await db.execute(update(DraftEvent).where(DraftEvent.article_id == article_id).values(draft=None))


def _dto(event: DraftEvent, principal: Principal | None, has_version: bool) -> DraftEventDTO:
    return DraftEventDTO(
        id=event.id,
        articleDocumentId=event.article_id,
        articleTitle=event.article_title,
        action=event.action,
        actor=actor(principal) if principal else None,
        revision=event.revision,
        autosave=event.autosave,
        fields=event.fields,
        restoredFrom=event.restored_from,
        hasVersion=has_version,
        startedAt=event.started_at,
        createdAt=event.created_at,
    )


async def events(db: AsyncSession, article_id: UUID | None = None) -> list[DraftEventDTO]:
    """Newest first, of one article or of all."""
    stmt = select(DraftEvent, Principal, DraftEvent.draft.is_not(None)).outerjoin(Principal, DraftEvent.principal_id == Principal.id)
    if article_id:
        stmt = stmt.where(DraftEvent.article_id == article_id)
    # A list never needs the content of every version.
    stmt = stmt.options(defer(DraftEvent.draft)).order_by(DraftEvent.created_at.desc(), DraftEvent.revision.desc()).limit(LIMIT)
    return [_dto(*row) for row in (await db.execute(stmt)).all()]


async def version(db: AsyncSession, article_id: UUID, revision: int) -> DraftVersion:
    event = await db.scalar(select(DraftEvent).where(DraftEvent.article_id == article_id, DraftEvent.revision == revision, DraftEvent.draft.is_not(None)))
    if event is None:
        raise AppError('VERSION_NOT_FOUND')
    return DraftVersion(revision=event.revision, savedAt=event.created_at, content=WritingFields.model_validate(event.draft))
