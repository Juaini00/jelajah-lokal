import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db import Session
from app.errors import AppError
from app.models import Article, DraftEvent, MediaRecord, PublishedSnapshot
from app.schemas import ArticleCreate, ArticlePatch, CategoryInput
from app.services import content, history

BODY = [{'type': 'paragraph', 'children': [{'type': 'text', 'text': 'Isi pertama.'}]}]


@pytest.fixture
async def editor(db, admin_principal_factory):
    principal = admin_principal_factory(username='penulis')
    db.add(principal)
    await db.commit()
    return principal


async def _save(db, principal, article_id, revision, *, autosave=False, **values):
    return await content.update_draft(db, principal, article_id, ArticlePatch(revision=revision, autosave=autosave, **values))


async def test_two_saves_at_once_never_overwrite_each_other(db, editor):
    article = await content.create_draft(db, editor, ArticleCreate(title='Asli'))
    await db.commit()

    async def save(title):
        async with Session() as own:
            try:
                await _save(own, editor, article.documentId, 1, title=title)
                await asyncio.sleep(0.1)
                await own.commit()
                return 'saved'
            except AppError as exc:
                return exc.code

    assert sorted(await asyncio.gather(save('Satu'), save('Dua'))) == ['ARTICLE_CHANGED', 'saved']


async def test_history_tells_who_changed_what(db, editor):
    article = await content.create_draft(db, editor, ArticleCreate(title='Judul'))
    await _save(db, editor, article.documentId, 1, title='Judul', excerpt='Baru', body=BODY)
    events = await history.events(db, article.documentId)
    assert [(e.action, e.revision, e.fields, e.actor.name, e.actor.kind) for e in events] == [
        ('saved', 2, ['body', 'excerpt'], 'penulis', 'user'),
        ('created', 1, [], 'penulis', 'user'),
    ]
    assert (await history.version(db, article.documentId, 1)).content.excerpt == ''
    with pytest.raises(AppError, match='VERSION_NOT_FOUND'):
        await history.version(db, article.documentId, 9)


async def test_a_draft_from_before_the_history_is_kept_when_it_first_changes(db, editor):
    article = await content.create_draft(db, editor, ArticleCreate(title='Sebelum'))
    await db.execute(DraftEvent.__table__.delete())
    await _save(db, editor, article.documentId, 1, title='Sesudah')
    events = await history.events(db, article.documentId)
    assert [(e.action, e.actor and e.actor.name) for e in events] == [('saved', 'penulis'), ('baseline', None)]
    assert (await history.version(db, article.documentId, 1)).content.title == 'Sebelum'


async def test_autosaves_of_one_session_are_one_version(db, editor, admin_principal_factory):
    article = await content.create_draft(db, editor, ArticleCreate(title='A'))
    await _save(db, editor, article.documentId, 1, autosave=True, title='AB')
    await _save(db, editor, article.documentId, 2, autosave=True, title='AB', excerpt='x')
    events = await history.events(db, article.documentId)
    assert [(e.revision, e.fields) for e in events] == [(3, ['title', 'excerpt']), (1, [])]

    # A deliberate save, another person and a new session each start a new version.
    await _save(db, editor, article.documentId, 3, title='ABC')
    await _save(db, editor, article.documentId, 4, autosave=True, title='ABCD')
    other = admin_principal_factory(username='lain')
    db.add(other)
    await db.flush()
    await _save(db, other, article.documentId, 5, autosave=True, title='ABCDE')
    await db.execute(update(DraftEvent).where(DraftEvent.revision == 6).values(started_at=DraftEvent.started_at - timedelta(minutes=11)))
    db.expire_all()
    await db.refresh(other)
    await _save(db, other, article.documentId, 6, autosave=True, title='ABCDEF')
    assert [e.revision for e in await history.events(db, article.documentId)] == [7, 6, 5, 4, 3, 1]


async def test_restoring_makes_a_new_draft_and_publishes_nothing(db, editor):
    category = await content.create_category(db, CategoryInput(name='Pantai', slug='pantai'))
    media = MediaRecord(public_id='p', asset_id='a', data={})
    db.add(media)
    await db.flush()
    image = {'type': 'image', 'mediaDocumentId': str(media.id), 'alt': 'Foto'}
    article = await content.create_draft(db, editor, ArticleCreate(title='Lama', slug='lama', body=[*BODY, image], categoryDocumentId=category.documentId))
    await _save(db, editor, article.documentId, 1, title='Baru', slug='baru')
    await content.delete_category(db, category.documentId)
    await db.delete(media)
    await db.flush()

    with pytest.raises(AppError, match='ARTICLE_CHANGED'):
        await content.restore_draft(db, editor, article.documentId, 1, 1)
    restored = await content.restore_draft(db, editor, article.documentId, 2, 1)
    assert (restored.article.title, restored.article.slug, restored.article.revision, restored.article.publishedAt) == ('Lama', 'baru', 3, None)
    assert restored.dropped == ['categoryDocumentId', 'body']
    assert [b.type for b in restored.article.body] == ['paragraph']
    assert await db.scalar(select(PublishedSnapshot.id)) is None
    # Nothing is lost: the version it replaced is still there.
    assert (await history.version(db, article.documentId, 2)).content.title == 'Baru'
    assert (await history.events(db, article.documentId))[0].restoredFrom == 1


async def test_deleting_a_draft_deletes_its_text_from_the_history(db, editor):
    article = await content.create_draft(db, editor, ArticleCreate(title='Rahasia', body=BODY))
    await _save(db, editor, article.documentId, 1, title='Rahasia', excerpt='x')
    await content.delete_draft(db, editor, article.documentId)
    await db.commit()
    assert await db.scalar(select(Article.id)) is None
    assert (await db.execute(select(DraftEvent.id).where(DraftEvent.draft.is_not(None)))).all() == []
    events = await history.events(db)
    last = events[0]
    assert (last.action, last.articleDocumentId, last.articleTitle, last.hasVersion) == ('deleted', None, 'Rahasia', False)


async def test_an_editor_cannot_restore_the_draft_of_someone_else(db, editor, admin_principal_factory):
    article = await content.create_draft(db, editor, ArticleCreate(title='Judul'))
    other = admin_principal_factory(username='editor-lain', role='editor')
    db.add(other)
    await db.flush()
    with pytest.raises(AppError, match='FORBIDDEN'):
        await content.restore_draft(db, other, article.documentId, 1, 1)
