import uuid
from datetime import UTC, date, datetime

from sqlalchemy import Boolean, CheckConstraint, Computed, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, cast, text, type_coerce
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator, UserDefinedType


def now() -> datetime:
    return datetime.now(UTC)


# Fixed by the column type. Another size needs a migration and new vectors for every section.
EMBEDDING_DIMENSIONS = 768


class _VectorText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, _dialect):
        return None if value is None else '[' + ','.join(repr(float(x)) for x in value) + ']'

    def process_result_value(self, value, _dialect):
        return None if value is None else [float(x) for x in value[1:-1].split(',')]


class Vector(UserDefinedType):
    """pgvector column, sent and read as text ('[0.1,0.2]') so no extra driver package is needed."""

    cache_ok = True

    def __init__(self, dimensions: int):
        self.dimensions = dimensions

    def get_col_spec(self, **_kw) -> str:
        return f'vector({self.dimensions})'

    def bind_expression(self, bindvalue):
        return cast(type_coerce(bindvalue, _VectorText()), self)

    def column_expression(self, column):
        return type_coerce(cast(column, Text), _VectorText())


class Base(DeclarativeBase):
    pass


class Principal(Base):
    __tablename__ = 'principals'
    __table_args__ = (CheckConstraint("role IN ('admin','editor','service')"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    role: Mapped[str] = mapped_column(String(10))
    password_hash: Mapped[str | None] = mapped_column(String(512))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AdminSession(Base):
    __tablename__ = 'admin_sessions'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('principals.id', ondelete='CASCADE'), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LoginThrottle(Base):
    """Failed logins per username, address or known device. `key` is a keyed hash, so no address is stored."""

    __tablename__ = 'login_throttles'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class CategoryRecord(Base):
    __tablename__ = 'categories'
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    data: Mapped[dict] = mapped_column(JSONB)


class MediaRecord(Base):
    __tablename__ = 'media'
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    public_id: Mapped[str] = mapped_column(String(255), unique=True)
    asset_id: Mapped[str] = mapped_column(String(255), unique=True)
    data: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuthorRecord(Base):
    __tablename__ = 'authors'
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    avatar_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('media.id', ondelete='RESTRICT'))
    data: Mapped[dict] = mapped_column(JSONB)


class Article(Base):
    __tablename__ = 'articles'
    __table_args__ = (CheckConstraint('revision >= 1'),)
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('principals.id', ondelete='RESTRICT'), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    slug: Mapped[str | None] = mapped_column(String(120), unique=True)
    draft: Mapped[dict] = mapped_column(JSONB)
    category_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('categories.id', ondelete='RESTRICT'))
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('authors.id', ondelete='RESTRICT'))
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('media.id', ondelete='RESTRICT'))
    # Set once, by the first publish, and kept through unpublishing. Snapshots only know when they were made themselves.
    first_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('published_snapshots.id', use_alter=True, name='article_published_snapshot_fk', ondelete='RESTRICT'), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PublishedSnapshot(Base):
    __tablename__ = 'published_snapshots'
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    article_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('articles.id', ondelete='RESTRICT'), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    slug: Mapped[str] = mapped_column(String(120), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('categories.id', ondelete='RESTRICT'))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('authors.id', ondelete='RESTRICT'))
    cover_media_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('media.id', ondelete='RESTRICT'))
    data: Mapped[dict] = mapped_column(JSONB)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class MediaReference(Base):
    __tablename__ = 'media_references'
    __table_args__ = (CheckConstraint('(article_id IS NULL) <> (snapshot_id IS NULL)'),)
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    media_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('media.id', ondelete='RESTRICT'), index=True)
    article_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('articles.id', ondelete='CASCADE'), index=True)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('published_snapshots.id', ondelete='CASCADE'), index=True)


class DraftEvent(Base):
    """What happened to a draft, by whom, and the resulting content when it changed. Doubles as version history and activity log."""

    __tablename__ = 'draft_events'
    __table_args__ = (
        CheckConstraint("action IN ('baseline','created','saved','metadata_applied','restored','published','unpublished','deleted')"),
        Index('draft_events_version', 'article_id', 'revision', unique=True, postgresql_where=text('draft IS NOT NULL')),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    # Null once the article is deleted; its versions are deleted then, the log line stays.
    article_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('articles.id', ondelete='SET NULL'), index=True)
    article_title: Mapped[str] = mapped_column(String(120))
    principal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('principals.id', ondelete='RESTRICT'))
    action: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer)
    autosave: Mapped[bool] = mapped_column(Boolean, default=False)
    fields: Mapped[list[str]] = mapped_column(JSONB, default=list)
    restored_from: Mapped[int | None] = mapped_column(Integer)
    draft: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    # Differs from created_at only for merged autosaves: the first of them.
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class McpKey(Base):
    """One key of one agent (a service principal). Only the hash is stored; `hint` is the end of the key, to recognise it."""

    __tablename__ = 'mcp_keys'
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('principals.id', ondelete='RESTRICT'), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(4))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey('principals.id', ondelete='RESTRICT'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EditorialRequest(Base):
    __tablename__ = 'editorial_requests'
    __table_args__ = (UniqueConstraint('principal_id', 'idempotency_key'), CheckConstraint("status IN ('reserved','running','succeeded','failed','expired','applied')"))
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    principal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('principals.id', ondelete='RESTRICT'))
    article_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('articles.id', ondelete='CASCADE'))
    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID)
    input_hash: Mapped[str] = mapped_column(String(64))
    revision_fingerprint: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(80))
    schema_version: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12))
    result: Mapped[dict | None] = mapped_column(JSONB)
    provider_usage: Mapped[dict | None] = mapped_column(JSONB)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(60))
    quota_date: Mapped[date | None] = mapped_column(Date)
    lease_fence: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_payload: Mapped[dict | None] = mapped_column(JSONB)
    applied_response: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DailyQuota(Base):
    __tablename__ = 'daily_quotas'
    __table_args__ = (CheckConstraint('used >= 0 AND used <= limit_calls'),)
    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(Integer, default=0)
    limit_calls: Mapped[int] = mapped_column(Integer)


class GlobalLease(Base):
    __tablename__ = 'global_leases'
    resource: Mapped[str] = mapped_column(String(30), primary_key=True)
    owner_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID)
    fence: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ValidatedCache(Base):
    __tablename__ = 'validated_cache'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    result: Mapped[dict] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SearchChunk(Base):
    """One section of a published snapshot. Deleted with the snapshot, so unpublished text is never searchable."""

    __tablename__ = 'search_chunks'
    __table_args__ = (
        UniqueConstraint('snapshot_id', 'position'),
        CheckConstraint('(embedding IS NULL) = (model IS NULL) AND (embedding IS NULL) = (dimensions IS NULL)'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, default=uuid.uuid4)
    article_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('articles.id', ondelete='CASCADE'), index=True)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('published_snapshots.id', ondelete='CASCADE'))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(120))
    # Both empty for the text before the first heading.
    heading: Mapped[str] = mapped_column(Text)
    anchor: Mapped[str] = mapped_column(String(80))
    text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed("setweight(to_tsvector('indonesian', title || ' ' || heading), 'A') || to_tsvector('indonesian', text)", persisted=True))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    model: Mapped[str | None] = mapped_column(String(120))
    dimensions: Mapped[int | None] = mapped_column(Integer)


class SearchIndexState(Base):
    __tablename__ = 'search_index_states'
    __table_args__ = (CheckConstraint("status IN ('pending','ready','failed')"),)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('published_snapshots.id', ondelete='CASCADE'), primary_key=True)
    status: Mapped[str] = mapped_column(String(10))
    model: Mapped[str | None] = mapped_column(String(120))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(60))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SearchQueryCache(Base):
    """Vector of an earlier query. `key` is a keyed hash: the query itself is not stored."""

    __tablename__ = 'search_query_cache'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class RequestThrottle(Base):
    """Requests per visitor in the current window. `key` is a keyed hash, so no address is stored."""

    __tablename__ = 'request_throttles'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
