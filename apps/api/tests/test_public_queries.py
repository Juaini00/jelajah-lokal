from contextlib import contextmanager

import pytest
from sqlalchemy import event, select

from app.errors import AppError
from app.models import AuthorRecord, CategoryRecord, MediaRecord, PublishedSnapshot
from app.schemas import ArticleCreate, ArticlePatch
from app.services import content

MAX_QUERIES = 3


def _media(key: str) -> MediaRecord:
    data = {'url': f'https://res.cloudinary.com/x/image/upload/{key}.jpg', 'width': 10, 'height': 10, 'format': 'jpg', 'credit': '', 'sourceUrl': '', 'license': ''}
    return MediaRecord(public_id=f'uji/{key}', asset_id=f'uji-{key}', data=data)


async def _publish(db, owner, *, slug: str, category, author, words: int = 160, featured: bool = False, images: int = 0):
    cover = _media(f'{slug}-cover')
    inline = [_media(f'{slug}-{i}') for i in range(images)]
    db.add_all([cover, *inline])
    await db.flush()
    body = [{'type': 'paragraph', 'children': [{'type': 'text', 'text': ' '.join(['pantai'] * words)}]}]
    body += [{'type': 'image', 'mediaDocumentId': str(m.id), 'alt': 'Gambar'} for m in inline]
    draft = await content.create_draft(
        db,
        owner,
        ArticleCreate.model_validate(
            {
                'title': f'Judul panduan {slug}',
                'slug': slug,
                'excerpt': 'r' * 60,
                'metaDescription': 'm' * 80,
                'body': body,
                'featured': featured,
                'categoryDocumentId': str(category.id),
                'authorDocumentId': str(author.id),
                'coverMediaDocumentId': str(cover.id),
                'coverAlt': 'Sampul',
            }
        ),
    )
    return await content.publish(db, owner, draft.documentId, draft.revision)


@pytest.fixture
async def published(db, admin_principal_factory):
    owner = admin_principal_factory(username='admin-queries')
    first = CategoryRecord(slug='uji-satu', data={'name': 'Satu', 'description': '', 'order': 2})
    second = CategoryRecord(slug='uji-dua', data={'name': 'Dua', 'description': '', 'order': 1})
    authors = [AuthorRecord(slug=f'uji-penulis-{i}', data={'name': f'Penulis {i}', 'bio': ''}) for i in range(2)]
    db.add_all([owner, first, second, *authors])
    await db.flush()
    drafts = [
        await _publish(db, owner, slug=f'panduan-{i}', category=first if i % 2 else second, author=authors[i % 2], words=160 + i * 60, featured=i == 0, images=2 if i == 0 else 0) for i in range(5)
    ]
    await db.commit()
    db.expunge_all()
    return owner, first, second, drafts


@contextmanager
def count_queries(engine):
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine.sync_engine, 'before_cursor_execute', record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, 'before_cursor_execute', record)


async def test_public_reads_stay_within_the_query_limit(db, engine, published):
    calls = {
        'list': lambda: content.public_list_articles(db, page=1, page_size=9, category_slug=None, featured=None),
        'list by category': lambda: content.public_list_articles(db, page=1, page_size=9, category_slug='uji-satu', featured=None),
        'featured': lambda: content.public_list_articles(db, page=1, page_size=1, category_slug=None, featured=True),
        'detail with images': lambda: content.public_article_detail(db, 'panduan-0'),
        'categories': lambda: content.public_categories(db),
        'tags': lambda: content.public_tags(db),
        'sitemap': lambda: content.public_sitemap(db),
    }
    for name, call in calls.items():
        db.expunge_all()
        with count_queries(engine) as statements:
            await call()
        assert 1 <= len(statements) <= MAX_QUERIES, f'{name}: {len(statements)} queries'


async def test_list_counts_filters_and_pages(db, published):
    first_page = await content.public_list_articles(db, page=1, page_size=2, category_slug=None, featured=None)
    assert [card.slug for card in first_page.data] == ['panduan-4', 'panduan-3']
    assert (first_page.meta.total, first_page.meta.pageCount) == (5, 3)

    by_category = await content.public_list_articles(db, page=1, page_size=9, category_slug='uji-satu', featured=None)
    assert {card.slug for card in by_category.data} == {'panduan-1', 'panduan-3'}
    assert by_category.meta.total == 2

    beyond = await content.public_list_articles(db, page=9, page_size=2, category_slug=None, featured=None)
    assert beyond.data == []
    assert beyond.meta.total == 5


async def test_reading_time_is_stored_and_old_snapshots_still_work(db, published):
    snapshot = (await db.execute(select(PublishedSnapshot).where(PublishedSnapshot.slug == 'panduan-4'))).scalar_one()
    assert snapshot.data['readingTimeMinutes'] == 2

    snapshot.data = {key: value for key, value in snapshot.data.items() if key != 'readingTimeMinutes'}
    await db.flush()

    cards = await content.public_list_articles(db, page=1, page_size=9, category_slug=None, featured=None)
    assert cards.data[0].readingTimeMinutes == 2


async def test_detail_resolves_every_body_image(db, published):
    detail = await content.public_article_detail(db, 'panduan-0')
    images = [block for block in detail.body if block.type == 'image']
    assert [image.media.url.rsplit('/', 1)[-1] for image in images] == ['panduan-0-0.jpg', 'panduan-0-1.jpg']


async def test_categories_follow_the_published_version(db, published):
    owner, first, second, drafts = published
    assert [c.slug for c in (await content.public_categories(db)).data] == ['uji-dua', 'uji-satu']

    # Move every draft in "uji-dua" to "uji-satu" without publishing: readers must still see both.
    for draft in drafts:
        if draft.categoryDocumentId != second.id:
            continue
        payload = draft.model_dump(mode='json', exclude={'documentId', 'createdAt', 'updatedAt', 'publishedAt', 'publishedRevision'})
        await content.update_draft(db, owner, draft.documentId, ArticlePatch.model_validate({**payload, 'categoryDocumentId': str(first.id)}))
    assert [c.slug for c in (await content.public_categories(db)).data] == ['uji-dua', 'uji-satu']


async def test_categories_count_published_articles_only(db, published):
    owner, first, _, _ = published
    await content.create_draft(db, owner, ArticleCreate.model_validate({'title': 'Draf saja', 'slug': 'draf-saja', 'categoryDocumentId': str(first.id)}))
    counts = {category.slug: category.articleCount for category in (await content.public_categories(db)).data}
    assert counts == {'uji-satu': 2, 'uji-dua': 3}


async def _tag(db, owner, draft, tags: list[str], *, publish: bool = True) -> None:
    values = {name: value for name, value in draft.model_dump(mode='json').items() if name in ArticlePatch.model_fields}
    saved = await content.update_draft(db, owner, draft.documentId, ArticlePatch.model_validate({**values, 'tags': tags}))
    if publish:
        await content.publish(db, owner, saved.documentId, saved.revision)


async def test_a_tag_gets_a_page_only_when_two_published_articles_share_it(db, engine, published):
    owner, _, _, drafts = published
    await _tag(db, owner, drafts[0], ['Pasar Pagi', 'sendiri'])
    await _tag(db, owner, drafts[1], ['pasar pagi', 'rahasia'])
    # Draft changes stay out of the public tags until they are published.
    await _tag(db, owner, drafts[2], ['rahasia', 'pasar pagi'], publish=False)
    await db.commit()
    db.expunge_all()

    assert [(tag.slug, tag.articleCount) for tag in (await content.public_tags(db)).data] == [('pasar-pagi', 2)]
    with count_queries(engine) as statements:
        detail = await content.public_article_detail(db, 'panduan-0')
    assert len(statements) <= MAX_QUERIES
    assert detail.tags == ['Pasar Pagi', 'sendiri']
    assert [(tag.name, tag.slug) for tag in detail.linkedTags] == [('Pasar Pagi', 'pasar-pagi')]

    with count_queries(engine) as statements:
        tagged = await content.public_list_articles(db, page=1, page_size=9, category_slug=None, featured=None, tag_slug='pasar-pagi')
    assert len(statements) <= MAX_QUERIES
    assert [card.slug for card in tagged.data] == ['panduan-1', 'panduan-0']
    assert tagged.meta.total == 2
    for slug in ('sendiri', 'rahasia', 'tidak-ada'):
        with pytest.raises(AppError) as error:
            await content.public_list_articles(db, page=1, page_size=9, category_slug=None, featured=None, tag_slug=slug)
        assert error.value.code == 'TAG_NOT_FOUND'
