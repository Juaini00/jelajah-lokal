"""Signed, temporary links that show a saved draft on the reader site."""

import base64
import binascii
import hashlib
import hmac
import struct
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import AppError
from app.models import Article, AuthorRecord, CategoryRecord, MediaRecord
from app.schemas import Cover, DraftPreview, PreviewLink, PublicName
from app.services import content

LIFETIME = timedelta(hours=1)
_PAYLOAD = struct.Struct('>16sQ')


def _signature(settings: Settings, payload: bytes) -> bytes:
    return hmac.new(settings.admin_session_secret.get_secret_value().encode(), b'draft-preview:' + payload, hashlib.sha256).digest()


def create_link(settings: Settings, article_id: UUID) -> PreviewLink:
    if settings.environment in ('staging', 'production') and not settings.site_url.startswith('https://'):
        raise AppError('PREVIEW_NOT_CONFIGURED')
    expires_at = (datetime.now(UTC) + LIFETIME).replace(microsecond=0)
    payload = _PAYLOAD.pack(article_id.bytes, int(expires_at.timestamp()))
    token = base64.urlsafe_b64encode(payload + _signature(settings, payload)).decode().rstrip('=')
    return PreviewLink(url=f'{settings.site_url.rstrip("/")}/pratinjau/{token}', expiresAt=expires_at)


def _read_token(settings: Settings, token: str) -> tuple[UUID, datetime]:
    try:
        raw = base64.b64decode(token + '=' * (-len(token) % 4), altchars=b'-_', validate=True)
        payload, signature = raw[: _PAYLOAD.size], raw[_PAYLOAD.size :]
        if not hmac.compare_digest(signature, _signature(settings, payload)):
            raise AppError('PREVIEW_NOT_FOUND')
        article_id, expires = _PAYLOAD.unpack(payload)
    except (binascii.Error, UnicodeEncodeError, ValueError, struct.error) as exc:
        raise AppError('PREVIEW_NOT_FOUND') from exc
    expires_at = datetime.fromtimestamp(expires, UTC)
    if expires_at <= datetime.now(UTC):
        raise AppError('PREVIEW_NOT_FOUND')
    return UUID(bytes=article_id), expires_at


async def load(db: AsyncSession, settings: Settings, token: str) -> DraftPreview:
    article_id, expires_at = _read_token(settings, token)
    row = (
        await db.execute(
            select(Article, CategoryRecord, AuthorRecord, MediaRecord)
            .outerjoin(CategoryRecord, Article.category_id == CategoryRecord.id)
            .outerjoin(AuthorRecord, Article.author_id == AuthorRecord.id)
            .outerjoin(MediaRecord, Article.cover_media_id == MediaRecord.id)
            .where(Article.id == article_id)
        )
    ).first()
    if row is None:
        raise AppError('PREVIEW_NOT_FOUND')
    article, category, author, media = row
    draft = article.draft
    copied = ('slug', 'title', 'excerpt', 'metaDescription', 'tags', 'sourceLinks', 'informationCheckedAt', 'operationalClaims', 'coverCaption', 'imageCredit', 'imageSourceUrl', 'regionLabel')
    return DraftPreview(
        **{key: draft[key] for key in copied},
        category=PublicName(name=category.data['name'], slug=category.slug) if category else None,
        author=PublicName(name=author.data['name'], slug=author.slug) if author else None,
        cover=Cover(url=media.data['url'], alt=draft['coverAlt'], width=media.data['width'], height=media.data['height']) if media else None,
        publishedAt=article.first_published_at,
        readingTimeMinutes=content.reading_time(draft['body']),
        body=await content.public_body(db, draft['body']),
        updatedAt=article.updated_at,
        revision=article.revision,
        expiresAt=expires_at,
    )
