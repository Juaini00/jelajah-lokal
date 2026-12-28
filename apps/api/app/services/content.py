import math
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Integer, case, func, select, true
from sqlalchemy import delete as sa_delete
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError
from app.models import Article, AuthorRecord, CategoryRecord, MediaRecord, MediaReference, Principal, PublishedSnapshot
from app.schemas import (
    ArticleCreate,
    ArticleDraft,
    ArticlePatch,
    Author,
    AuthorInput,
    Category,
    CategoryInput,
    Cover,
    Media,
    PageMeta,
    PublicArticleCard,
    PublicArticleDetail,
    PublicArticleList,
    PublicCategory,
    PublicCategoryList,
    PublicName,
    PublicSitemapList,
    PublicTag,
    PublicTagList,
    RestoredDraft,
    SitemapEntry,
    WritingFields,
    body_text,
    meaningful_words,
)
from app.services import history, search_index

TITLE_MIN, TITLE_MAX = 10, 120
EXCERPT_MIN = 50
META_MIN = 70
BODY_MIN_WORDS = 150


def now() -> datetime:
    return datetime.now(UTC)


def media_dto(row: MediaRecord) -> Media:
    data = row.data
    return Media(documentId=row.id, publicId=row.public_id, assetId=row.asset_id, createdAt=row.created_at, **data)


def category_dto(row: CategoryRecord) -> Category:
    return Category(documentId=row.id, slug=row.slug, **row.data)


def author_dto(row: AuthorRecord) -> Author:
    return Author(documentId=row.id, slug=row.slug, avatarMediaDocumentId=row.avatar_media_id, **row.data)


def draft_dto(article: Article, snapshot: PublishedSnapshot | None) -> ArticleDraft:
    data = dict(article.draft)
    data.update(
        documentId=article.id,
        revision=article.revision,
        createdAt=article.created_at,
        updatedAt=article.updated_at,
        publishedAt=snapshot.published_at if snapshot else None,
        publishedRevision=snapshot.revision if snapshot else None,
    )
    return ArticleDraft.model_validate(data)


def collect_media_ids(cover_media_id: UUID | None, body: list[dict]) -> set[UUID]:
    ids: set[UUID] = set()
    if cover_media_id:
        ids.add(cover_media_id)
    for block in body:
        if block.get('type') == 'image':
            ids.add(UUID(str(block['mediaDocumentId'])))
    return ids


async def sync_media_references(db: AsyncSession, *, article_id: UUID | None, snapshot_id: UUID | None, media_ids: set[UUID]) -> None:
    column = MediaReference.article_id if article_id else MediaReference.snapshot_id
    owner = article_id or snapshot_id
    rows = (await db.execute(select(MediaReference).where(column == owner))).scalars().all()
    existing = {r.media_id for r in rows}
    to_remove = existing - media_ids
    for row in rows:
        if row.media_id in to_remove:
            await db.delete(row)
    for media_id in media_ids - existing:
        db.add(MediaReference(media_id=media_id, article_id=article_id, snapshot_id=snapshot_id))


async def load_owned_article(db: AsyncSession, principal: Principal, article_id: UUID, *, lock: bool = False) -> Article:
    """`lock` before any change: two saves based on the same revision would otherwise both pass the revision check."""
    stmt = select(Article).where(Article.id == article_id)
    if lock:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    article = (await db.execute(stmt)).scalar_one_or_none()
    if article is None:
        raise AppError('ARTICLE_NOT_FOUND')
    if principal.role == 'editor' and article.owner_id != principal.id:
        raise AppError('FORBIDDEN')
    return article


async def get_snapshot(db: AsyncSession, article: Article) -> PublishedSnapshot | None:
    if not article.published_snapshot_id:
        return None
    return (await db.execute(select(PublishedSnapshot).where(PublishedSnapshot.id == article.published_snapshot_id))).scalar_one_or_none()


async def list_drafts(db: AsyncSession, principal: Principal, *, limit: int | None = None) -> list[ArticleDraft]:
    stmt = select(Article).order_by(Article.updated_at.desc())
    if principal.role == 'editor':
        stmt = stmt.where(Article.owner_id == principal.id)
    if limit:
        stmt = stmt.limit(limit)
    articles = (await db.execute(stmt)).scalars().all()
    snapshot_ids = [a.published_snapshot_id for a in articles if a.published_snapshot_id]
    snapshots = {}
    if snapshot_ids:
        rows = (await db.execute(select(PublishedSnapshot).where(PublishedSnapshot.id.in_(snapshot_ids)))).scalars().all()
        snapshots = {row.id: row for row in rows}
    return [draft_dto(a, snapshots.get(a.published_snapshot_id)) for a in articles]


async def create_draft(db: AsyncSession, principal: Principal, payload: ArticleCreate) -> ArticleDraft:
    draft_data = payload.model_dump(mode='json')
    article = Article(
        owner_id=principal.id,
        revision=1,
        slug=draft_data['slug'] or None,
        draft=draft_data,
        category_id=payload.categoryDocumentId,
        author_id=payload.authorDocumentId,
        cover_media_id=payload.coverMediaDocumentId,
    )
    db.add(article)
    await db.flush()
    media_ids = collect_media_ids(payload.coverMediaDocumentId, draft_data['body'])
    if media_ids:
        await sync_media_references(db, article_id=article.id, snapshot_id=None, media_ids=media_ids)
    await history.record(db, article, principal, 'created')
    return draft_dto(article, None)


async def update_draft(db: AsyncSession, principal: Principal, article_id: UUID, payload: ArticlePatch) -> ArticleDraft:
    article = await load_owned_article(db, principal, article_id, lock=True)
    if article.revision != payload.revision:
        raise AppError('ARTICLE_CHANGED')
    snapshot = await get_snapshot(db, article)
    if snapshot is not None and payload.slug and payload.slug != snapshot.slug:
        raise AppError('PUBLISHED_SLUG_IMMUTABLE', fields=[{'field': 'slug', 'message': 'Slug artikel yang pernah terbit tidak dapat diubah.'}])
    before, before_at = article.draft, article.updated_at
    await _replace_draft(db, article, payload)
    # article.draft is replaced, never changed in place, so the old one is still intact here.
    await history.record(db, article, principal, 'saved', before=before, before_at=before_at, autosave=payload.autosave)
    return draft_dto(article, snapshot)


async def _replace_draft(db: AsyncSession, article: Article, values: WritingFields) -> None:
    draft_data = values.model_dump(mode='json', include=set(WritingFields.model_fields))
    article.slug = draft_data['slug'] or None
    article.draft = draft_data
    article.category_id = values.categoryDocumentId
    article.author_id = values.authorDocumentId
    article.cover_media_id = values.coverMediaDocumentId
    article.revision += 1
    article.updated_at = now()
    media_ids = collect_media_ids(values.coverMediaDocumentId, draft_data['body'])
    await sync_media_references(db, article_id=article.id, snapshot_id=None, media_ids=media_ids)
    await db.flush()


async def restore_draft(db: AsyncSession, principal: Principal, article_id: UUID, revision: int, from_revision: int) -> RestoredDraft:
    """An old version becomes the newest draft. The published version is not touched."""
    article = await load_owned_article(db, principal, article_id, lock=True)
    if article.revision != revision:
        raise AppError('ARTICLE_CHANGED')
    values = (await history.version(db, article_id, from_revision)).content
    # The address belongs to the article, not to its text: a live one cannot change and an old one may be taken by now.
    values.slug = article.slug or ''
    dropped = await _drop_missing_references(db, values)
    before, before_at = article.draft, article.updated_at
    await _replace_draft(db, article, values)
    await history.record(db, article, principal, 'restored', before=before, before_at=before_at, restored_from=from_revision)
    return RestoredDraft(article=draft_dto(article, await get_snapshot(db, article)), dropped=dropped)


async def _drop_missing_references(db: AsyncSession, values: WritingFields) -> list[str]:
    """Only the current draft and the published version protect a photo, category or author from being deleted."""
    dropped = []
    for field, model in (('categoryDocumentId', CategoryRecord), ('authorDocumentId', AuthorRecord), ('coverMediaDocumentId', MediaRecord)):
        value = getattr(values, field)
        if value and await db.scalar(select(model.id).where(model.id == value)) is None:
            setattr(values, field, None)
            dropped.append(field)
    images = {block.mediaDocumentId for block in values.body if block.type == 'image'}
    if images:
        missing = images - set((await db.execute(select(MediaRecord.id).where(MediaRecord.id.in_(images)))).scalars())
        if missing:
            values.body = [block for block in values.body if block.type != 'image' or block.mediaDocumentId not in missing]
            dropped.append('body')
    return dropped


async def delete_draft(db: AsyncSession, principal: Principal, article_id: UUID) -> None:
    article = await load_owned_article(db, principal, article_id, lock=True)
    if article.published_snapshot_id is not None:
        raise AppError('ARTICLE_PUBLISHED')
    # Snapshots left behind by earlier unpublishes would block the delete (RESTRICT FK).
    await db.execute(sa_delete(PublishedSnapshot).where(PublishedSnapshot.article_id == article.id))
    await history.forget_versions(db, article.id)
    await history.record(db, article, principal, 'deleted')
    await db.delete(article)
    # Flush inside the request: a refused delete is then answered as such.
    await db.flush()


def publish_issues(draft: dict, category_id, author_id, cover_media_id) -> list[dict]:
    """Every unmet publish requirement as `{field, message}`, in editor reading order."""
    title = draft.get('title') or ''
    excerpt = draft.get('excerpt') or ''
    meta = draft.get('metaDescription') or ''
    words = meaningful_words(body_text(draft.get('body') or []))
    issues: list[tuple[str, bool, str]] = [
        ('title', TITLE_MIN <= len(title) <= TITLE_MAX, f'Judul harus {TITLE_MIN}–{TITLE_MAX} karakter (saat ini {len(title)}).'),
        ('slug', bool(draft.get('slug')), 'Slug wajib diisi.'),
        ('categoryDocumentId', category_id is not None, 'Pilih kategori.'),
        ('authorDocumentId', author_id is not None, 'Pilih penulis publik.'),
        ('body', words >= BODY_MIN_WORDS, f'Isi artikel minimal {BODY_MIN_WORDS} kata bermakna (saat ini {words}).'),
        ('excerpt', EXCERPT_MIN <= len(excerpt) <= 240, f'Ringkasan harus {EXCERPT_MIN}–240 karakter (saat ini {len(excerpt)}).'),
        ('metaDescription', META_MIN <= len(meta) <= 160, f'Deskripsi SEO harus {META_MIN}–160 karakter (saat ini {len(meta)}).'),
        ('coverMediaDocumentId', cover_media_id is not None, 'Pilih gambar sampul.'),
        ('coverAlt', bool(draft.get('coverAlt')), 'Isi deskripsi alternatif gambar sampul.'),
        ('informationCheckedAt', not draft.get('operationalClaims') or bool(draft.get('informationCheckedAt')), 'Artikel memuat klaim operasional; isi tanggal informasi diperiksa.'),
    ]
    return [{'field': field, 'message': message} for field, ok, message in issues if not ok]


async def publish(db: AsyncSession, principal: Principal, article_id: UUID, revision: int) -> ArticleDraft:
    article = await load_owned_article(db, principal, article_id, lock=True)
    if article.revision != revision:
        raise AppError('ARTICLE_CHANGED')
    issues = publish_issues(article.draft, article.category_id, article.author_id, article.cover_media_id)
    if issues:
        raise AppError('PUBLISH_VALIDATION_FAILED', fields=issues)
    data = dict(article.draft)
    moment = now()
    data['updatedAt'] = moment.isoformat()
    data['readingTimeMinutes'] = reading_time(data['body'])
    old_snapshot = await get_snapshot(db, article)
    if article.first_published_at is None:
        # Published before the column existed (or by the previous release): the live snapshot has the oldest known date.
        article.first_published_at = old_snapshot.published_at if old_snapshot else moment
    snapshot = PublishedSnapshot(
        article_id=article.id,
        revision=article.revision,
        slug=article.slug,
        category_id=article.category_id,
        author_id=article.author_id,
        cover_media_id=article.cover_media_id,
        data=data,
        published_at=moment,
    )
    db.add(snapshot)
    await db.flush()
    article.published_snapshot_id = snapshot.id
    article.updated_at = moment
    media_ids = collect_media_ids(article.cover_media_id, data['body'])
    await sync_media_references(db, article_id=None, snapshot_id=snapshot.id, media_ids=media_ids)
    await db.flush()
    await search_index.add_snapshot(db, snapshot, replaces=old_snapshot)
    if old_snapshot is not None:
        # Takes the old search sections with it (cascade), as unpublish does.
        await db.delete(old_snapshot)
    await history.record(db, article, principal, 'published')
    return draft_dto(article, snapshot)


async def unpublish(db: AsyncSession, principal: Principal, article_id: UUID, revision: int) -> ArticleDraft:
    article = await load_owned_article(db, principal, article_id, lock=True)
    if article.revision != revision:
        raise AppError('ARTICLE_CHANGED')
    old_snapshot_id = article.published_snapshot_id
    article.published_snapshot_id = None
    article.updated_at = now()
    await db.flush()
    if old_snapshot_id:
        # Unpublished snapshots are dead data; their media references and search sections cascade with them.
        await db.execute(sa_delete(PublishedSnapshot).where(PublishedSnapshot.id == old_snapshot_id))
        await history.record(db, article, principal, 'unpublished')
    return draft_dto(article, None)


# Categories


async def list_categories(db: AsyncSession) -> list[Category]:
    rows = (await db.execute(select(CategoryRecord).order_by(CategoryRecord.data['order'].astext.cast(Integer)))).scalars().all()
    return [category_dto(r) for r in rows]


async def create_category(db: AsyncSession, payload: CategoryInput) -> Category:
    row = CategoryRecord(slug=payload.slug, data={'name': payload.name, 'description': payload.description, 'order': payload.order})
    db.add(row)
    await db.flush()
    return category_dto(row)


async def get_category(db: AsyncSession, category_id: UUID) -> CategoryRecord:
    row = (await db.execute(select(CategoryRecord).where(CategoryRecord.id == category_id))).scalar_one_or_none()
    if row is None:
        raise AppError('CATEGORY_NOT_FOUND')
    return row


async def update_category(db: AsyncSession, category_id: UUID, payload: CategoryInput) -> Category:
    row = await get_category(db, category_id)
    row.slug = payload.slug
    row.data = {'name': payload.name, 'description': payload.description, 'order': payload.order}
    await db.flush()
    return category_dto(row)


async def delete_category(db: AsyncSession, category_id: UUID) -> None:
    row = await get_category(db, category_id)
    await db.delete(row)
    await db.flush()


# Authors


async def list_authors(db: AsyncSession) -> list[Author]:
    rows = (await db.execute(select(AuthorRecord))).scalars().all()
    return [author_dto(r) for r in rows]


async def create_author(db: AsyncSession, payload: AuthorInput) -> Author:
    row = AuthorRecord(slug=payload.slug, avatar_media_id=payload.avatarMediaDocumentId, data={'name': payload.name, 'bio': payload.bio})
    db.add(row)
    await db.flush()
    return author_dto(row)


async def get_author(db: AsyncSession, author_id: UUID) -> AuthorRecord:
    row = (await db.execute(select(AuthorRecord).where(AuthorRecord.id == author_id))).scalar_one_or_none()
    if row is None:
        raise AppError('NOT_FOUND')
    return row


async def update_author(db: AsyncSession, author_id: UUID, payload: AuthorInput) -> Author:
    row = await get_author(db, author_id)
    row.slug = payload.slug
    row.avatar_media_id = payload.avatarMediaDocumentId
    row.data = {'name': payload.name, 'bio': payload.bio}
    await db.flush()
    return author_dto(row)


async def delete_author(db: AsyncSession, author_id: UUID) -> None:
    row = await get_author(db, author_id)
    await db.delete(row)
    await db.flush()


# Public reads


def reading_time(body: list[dict]) -> int:
    words = meaningful_words(body_text(body))
    return max(1, math.ceil(words / 200))


# Everything a card needs except the body. Snapshots published before the reading time was stored keep the body so
# it can still be computed; they stop needing it the next time they are published.
_CARD_DATA = case((PublishedSnapshot.data.has_key('readingTimeMinutes'), PublishedSnapshot.data.op('-', return_type=JSONB)('body')), else_=PublishedSnapshot.data)


# Public date and order: the first publication, so correcting a typo does not move an old article to the top.
_FIRST_PUBLISHED = func.coalesce(Article.first_published_at, PublishedSnapshot.published_at)


def _join_relations(stmt):
    return (
        stmt.join(PublishedSnapshot, Article.published_snapshot_id == PublishedSnapshot.id)
        .join(CategoryRecord, PublishedSnapshot.category_id == CategoryRecord.id)
        .join(AuthorRecord, PublishedSnapshot.author_id == AuthorRecord.id)
        .join(MediaRecord, PublishedSnapshot.cover_media_id == MediaRecord.id)
    )


# A tag page needs at least this many published articles; a page for one article only repeats that article.
MIN_TAG_ARTICLES = 2


def _published_tags():
    """One row per tag of every live article, with the slug its page would have."""
    names = func.jsonb_array_elements_text(PublishedSnapshot.data['tags']).table_valued('value').render_derived(name='tag')
    slug = func.trim(func.regexp_replace(func.lower(names.c.value), '[^a-z0-9]+', '-', 'g'), '-')
    return (
        select(PublishedSnapshot.id.label('snapshot_id'), names.c.value.label('name'), slug.label('slug'))
        .select_from(Article)
        .join(PublishedSnapshot, Article.published_snapshot_id == PublishedSnapshot.id)
        .join(names, true())
        .subquery()
    )


async def public_tags(db: AsyncSession) -> PublicTagList:
    used = _published_tags()
    count = func.count(used.c.snapshot_id.distinct())
    stmt = select(func.min(used.c.name), used.c.slug, count).where(used.c.slug != '').group_by(used.c.slug).having(count >= MIN_TAG_ARTICLES).order_by(count.desc(), used.c.slug)
    return PublicTagList(data=[PublicTag(name=name, slug=slug, articleCount=total) for name, slug, total in (await db.execute(stmt)).all()])


async def _linked_tags(db: AsyncSession, snapshot_id: UUID, tags: list[str]) -> list[PublicName]:
    if not tags:
        return []
    used = _published_tags()
    own = select(used.c.slug).where(used.c.snapshot_id == snapshot_id)
    shared = select(used.c.slug).where(used.c.slug.in_(own), used.c.slug != '').group_by(used.c.slug).having(func.count(used.c.snapshot_id.distinct()) >= MIN_TAG_ARTICLES)
    rows = (await db.execute(select(used.c.name, used.c.slug).where(used.c.snapshot_id == snapshot_id, used.c.slug.in_(shared)))).all()
    slugs = {name: slug for name, slug in rows}
    return [PublicName(name=tag, slug=slugs[tag]) for tag in tags if tag in slugs]


async def public_list_articles(db: AsyncSession, *, page: int, page_size: int, category_slug: str | None, featured: bool | None, tag_slug: str | None = None) -> PublicArticleList:
    if category_slug and tag_slug:
        raise AppError('INVALID_REQUEST', status=400)
    filters = []
    if tag_slug:
        used = _published_tags()
        snapshot_ids = (await db.execute(select(used.c.snapshot_id).where(used.c.slug == tag_slug).distinct())).scalars().all()
        if len(snapshot_ids) < MIN_TAG_ARTICLES:
            raise AppError('TAG_NOT_FOUND')
        filters.append(PublishedSnapshot.id.in_(snapshot_ids))
    if category_slug:
        category_id = (await db.execute(select(CategoryRecord.id).where(CategoryRecord.slug == category_slug))).scalar_one_or_none()
        if category_id is None:
            raise AppError('CATEGORY_NOT_FOUND')
        filters.append(PublishedSnapshot.category_id == category_id)
    if featured is not None:
        filters.append(PublishedSnapshot.data['featured'].astext == ('true' if featured else 'false'))
    count = select(func.count()).select_from(Article).join(PublishedSnapshot, Article.published_snapshot_id == PublishedSnapshot.id).where(*filters)
    total = (await db.execute(count)).scalar_one()
    stmt = (
        _join_relations(select(Article.id, PublishedSnapshot.slug, _FIRST_PUBLISHED, _CARD_DATA, CategoryRecord, AuthorRecord, MediaRecord))
        .where(*filters)
        .order_by(_FIRST_PUBLISHED.desc(), Article.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    cards = [_card(*row) for row in (await db.execute(stmt)).all()]
    page_count = max(1, math.ceil(total / page_size))
    return PublicArticleList(data=cards, meta=PageMeta(page=page, pageSize=page_size, pageCount=page_count, total=total))


def _card(article_id: UUID, slug: str, published_at: datetime, data: dict, category: CategoryRecord, author: AuthorRecord, media: MediaRecord) -> PublicArticleCard:
    return PublicArticleCard(
        documentId=article_id,
        slug=slug,
        title=data['title'],
        excerpt=data['excerpt'],
        category=PublicName(name=category.data['name'], slug=category.slug),
        author=PublicName(name=author.data['name'], slug=author.slug),
        cover=Cover(url=media.data['url'], alt=data['coverAlt'], width=media.data['width'], height=media.data['height']),
        publishedAt=published_at,
        readingTimeMinutes=data.get('readingTimeMinutes') or reading_time(data['body']),
        featured=bool(data['featured']),
    )


async def public_body(db: AsyncSession, blocks: list[dict]) -> list[dict]:
    """The body as the reader site gets it: every image block with its photo."""
    media_ids = collect_media_ids(None, blocks)
    media_map: dict[UUID, MediaRecord] = {}
    if media_ids:
        media_map = {m.id: m for m in (await db.execute(select(MediaRecord).where(MediaRecord.id.in_(media_ids)))).scalars()}
    body = []
    for block in blocks:
        if block.get('type') == 'image':
            m = media_map.get(UUID(str(block['mediaDocumentId'])))
            cover = Cover(url=m.data['url'], alt=block['alt'], width=m.data['width'], height=m.data['height']) if m else Cover(url='', alt=block['alt'], width=0, height=0)
            body.append({**block, 'media': cover.model_dump()})
        else:
            body.append(block)
    return body


async def public_article_detail(db: AsyncSession, slug: str) -> PublicArticleDetail:
    stmt = _join_relations(select(Article.id, _FIRST_PUBLISHED, PublishedSnapshot, CategoryRecord, AuthorRecord, MediaRecord)).where(PublishedSnapshot.slug == slug)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise AppError('ARTICLE_NOT_FOUND')
    article_id, published_at, snapshot, category, author, cover_media = row
    data = snapshot.data
    body = await public_body(db, data['body'])
    card = _card(article_id, snapshot.slug, published_at, data, category, author, cover_media)
    return PublicArticleDetail(
        **card.model_dump(),
        body=body,
        metaDescription=data['metaDescription'],
        tags=data['tags'],
        linkedTags=await _linked_tags(db, snapshot.id, data['tags']),
        sourceLinks=data['sourceLinks'],
        informationCheckedAt=data.get('informationCheckedAt'),
        coverCaption=data['coverCaption'],
        imageCredit=data['imageCredit'],
        imageSourceUrl=data['imageSourceUrl'],
        regionLabel=data['regionLabel'],
        updatedAt=data['updatedAt'],
    )


async def public_categories(db: AsyncSession) -> PublicCategoryList:
    # Follow the published snapshot, not the draft: moving a draft to another category must not change the public list.
    used = select(PublishedSnapshot.category_id, func.count().label('total')).join(Article, Article.published_snapshot_id == PublishedSnapshot.id).group_by(PublishedSnapshot.category_id).subquery()
    stmt = select(CategoryRecord, used.c.total).join(used, used.c.category_id == CategoryRecord.id).order_by(CategoryRecord.data['order'].astext.cast(Integer), CategoryRecord.slug)
    rows = (await db.execute(stmt)).all()
    return PublicCategoryList(data=[PublicCategory(name=r.data['name'], slug=r.slug, description=r.data['description'], articleCount=total) for r, total in rows])


async def public_sitemap(db: AsyncSession) -> PublicSitemapList:
    stmt = select(PublishedSnapshot.slug, PublishedSnapshot.data['updatedAt'].astext).join(Article, Article.published_snapshot_id == PublishedSnapshot.id)
    rows = (await db.execute(stmt)).all()
    return PublicSitemapList(data=[SitemapEntry(slug=slug, updatedAt=updated_at) for slug, updated_at in rows])
