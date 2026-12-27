from datetime import datetime, timedelta, timezone

import pytest

from app.models import Article, AuthorRecord, CategoryRecord
from app.schemas import ArticlePatch
from app.services import content
from tests.test_public_queries import _publish


@pytest.fixture
async def articles(db, admin_principal_factory):
    owner = admin_principal_factory(username='admin-dates')
    category = CategoryRecord(slug='uji-tanggal', data={'name': 'Tanggal', 'description': '', 'order': 1})
    author = AuthorRecord(slug='uji-tanggal', data={'name': 'Penulis', 'bio': ''})
    db.add_all([owner, category, author])
    await db.flush()
    old = await _publish(db, owner, slug='panduan-lama', category=category, author=author)
    new = await _publish(db, owner, slug='panduan-baru', category=category, author=author)
    return owner, old, new


async def _edit_and_publish(db, owner, article_id):
    draft = content.draft_dto(await content.load_owned_article(db, owner, article_id), None)
    fields = draft.model_dump(exclude={'documentId', 'createdAt', 'updatedAt', 'publishedAt', 'publishedRevision'})
    saved = await content.update_draft(db, owner, article_id, ArticlePatch(**{**fields, 'title': 'Judul yang sudah dirapikan'}))
    return await content.publish(db, owner, article_id, saved.revision)


async def test_republishing_keeps_the_first_date_and_the_order(db, articles):
    owner, old, _ = articles
    before = await content.public_article_detail(db, 'panduan-lama')
    assert before.updatedAt == before.publishedAt
    await _edit_and_publish(db, owner, old.documentId)
    after = await content.public_article_detail(db, 'panduan-lama')
    assert after.title == 'Judul yang sudah dirapikan'
    assert after.publishedAt == before.publishedAt
    assert after.updatedAt > before.updatedAt
    listed = await content.public_list_articles(db, page=1, page_size=9, category_slug=None, featured=None)
    assert [card.slug for card in listed.data] == ['panduan-baru', 'panduan-lama']


async def test_unpublish_then_publish_keeps_the_first_date(db, articles):
    owner, old, _ = articles
    before = await content.public_article_detail(db, 'panduan-lama')
    await content.unpublish(db, owner, old.documentId, old.revision)
    await content.publish(db, owner, old.documentId, old.revision)
    assert (await content.public_article_detail(db, 'panduan-lama')).publishedAt == before.publishedAt


async def test_article_published_by_the_previous_release_after_the_migration(db, articles):
    """Between the migration and the API deploy, the old code publishes without setting the new column."""
    owner, old, _ = articles
    article = await db.get(Article, old.documentId)
    snapshot = await content.get_snapshot(db, article)
    article.first_published_at = None
    snapshot.published_at = datetime.now(timezone.utc) - timedelta(days=30)
    await db.flush()
    assert (await content.public_article_detail(db, 'panduan-lama')).publishedAt == snapshot.published_at
    await _edit_and_publish(db, owner, old.documentId)
    assert (await content.public_article_detail(db, 'panduan-lama')).publishedAt == snapshot.published_at
