import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.errors import AppError
from app.models import Article, AuthorRecord, CategoryRecord, DailyQuota, MediaRecord, RequestThrottle, SearchChunk, SearchIndexState, SearchQueryCache
from app.schemas import ArticleCreate, ArticlePatch
from app.services import content, search, search_index
from app.services.embeddings import get_embedder
from app.services.gemini import GeminiTimeout
from app.testing import FakeEmbedder

MODEL = 'gemini-embedding-2'
CASES = Path(__file__).resolve().parents[3] / 'contracts' / 'anchor-cases.json'


def _text(value: str) -> dict:
    return {'type': 'paragraph', 'children': [{'type': 'text', 'text': value}]}


def _heading(value: str, level: int = 2) -> dict:
    return {'type': 'heading', 'level': level, 'children': [{'type': 'text', 'text': value}]}


FILLER = ' '.join(['kata'] * 150)
LAKE = [_heading('Kabut di dermaga'), _text('Danau terasa hening saat kabut turun.'), _heading('Naik perahu'), _text('Perahu nelayan menyeberang ke pulau. ' + FILLER)]
MARKET = [_heading('Lapak bumbu'), _text('Pedagang menjual kunyit dan jahe segar.'), _heading('Membayar'), _text('Siapkan uang kecil. ' + FILLER)]


class Library:
    def __init__(self, db, owner, category, author, cover):
        self.db, self.owner, self.category, self.author, self.cover = db, owner, category, author, cover

    def fields(self, slug: str, title: str, body: list[dict]) -> dict:
        return {
            'title': title,
            'slug': slug,
            'excerpt': 'Ringkasan singkat yang cukup panjang untuk memenuhi syarat terbit.',
            'metaDescription': 'm' * 80,
            'body': body,
            'categoryDocumentId': str(self.category.id),
            'authorDocumentId': str(self.author.id),
            'coverMediaDocumentId': str(self.cover.id),
            'coverAlt': 'Sampul',
        }

    async def draft(self, slug: str, title: str, body: list[dict]):
        return await content.create_draft(self.db, self.owner, ArticleCreate.model_validate(self.fields(slug, title, body)))

    async def publish(self, slug: str, title: str, body: list[dict]):
        draft = await self.draft(slug, title, body)
        published = await content.publish(self.db, self.owner, draft.documentId, draft.revision)
        await self.db.commit()
        return published


@pytest.fixture
async def library(db, admin_principal_factory):
    owner = admin_principal_factory(username='admin-search')
    category = CategoryRecord(slug='uji-cari', data={'name': 'Destinasi', 'description': '', 'order': 1})
    author = AuthorRecord(slug='uji-cari', data={'name': 'Penulis', 'bio': ''})
    cover = MediaRecord(
        public_id='uji/cari', asset_id='uji-cari', data={'url': 'https://res.cloudinary.com/x/a.jpg', 'width': 10, 'height': 10, 'format': 'jpg', 'credit': '', 'sourceUrl': '', 'license': ''}
    )
    db.add_all([owner, category, author, cover])
    await db.flush()
    return Library(db, owner, category, author, cover)


@pytest.fixture
def semantic(settings, monkeypatch):
    monkeypatch.setattr(settings, 'search_semantic_enabled', True)
    monkeypatch.setattr(settings, 'search_daily_limit', 5)
    return settings


async def _slugs(db, settings, query: str, embedder=None) -> list[str]:
    return [hit.slug for hit in (await search.search(db, settings, embedder, query)).data]


async def _states(db) -> list[str]:
    return list((await db.execute(select(SearchIndexState.status))).scalars())


@pytest.mark.parametrize('case', json.loads(CASES.read_text()), ids=lambda case: case['name'])
def test_anchors_match_the_reader_site(case):
    assert [section.anchor for section in search_index.split_sections(case['blocks'])] == case['anchors']


def test_sections_follow_headings_and_long_ones_are_split():
    body = [_text('Pembuka.'), _heading('Satu'), _text('a' * 800), _text('b' * 800), _heading('Dua', 3), _heading('Catatan sumber dan batasan'), _text('Tidak ada harga tiket.')]
    sections = search_index.split_sections(body, 'Ringkasan.')
    assert [(s.heading, s.anchor, s.text[:9]) for s in sections] == [('', '', 'Ringkasan'), ('Satu', 'satu', 'a' * 9), ('Satu', 'satu', 'b' * 9), ('Dua', 'dua', '')]


async def test_text_search_links_to_the_section_and_forgives_a_typo(db, settings, library):
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    await library.publish('pasar-pagi', 'Belanja di pasar lokal', MARKET)
    result = await search.search(db, settings, None, '  perahu   nelayan ')
    assert result.meta.mode == 'text' and result.meta.query == 'perahu nelayan'
    assert [(hit.slug, hit.section.anchor) for hit in result.data] == [('danau-hening', 'naik-perahu')]
    assert 'Perahu nelayan' in result.data[0].snippet
    assert await _slugs(db, settings, 'kunyitt segar') == ['pasar-pagi']


@pytest.mark.parametrize('query', ['jadwal kereta malam', 'yang untuk dan', "'; DROP TABLE articles; --", '| & ! <-> :*', '%%__'])
async def test_nothing_similar_gives_no_result(db, settings, library, query):
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    assert await _slugs(db, settings, query) == []


async def test_only_the_published_version_is_searchable(db, settings, library):
    await library.draft('rahasia', 'Artikel yang belum terbit', [_heading('Rahasia'), _text('Gua tersembunyi.')])
    live = await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    changed = ArticlePatch.model_validate({**library.fields('danau-hening', 'Pagi di tepi danau', [*LAKE, _text('Ada mercusuar tua.')]), 'revision': live.revision})
    edited = await content.update_draft(db, library.owner, live.documentId, changed)
    await db.commit()
    assert await _slugs(db, settings, 'gua tersembunyi') == []
    assert await _slugs(db, settings, 'mercusuar tua') == []

    edited = await content.publish(db, library.owner, live.documentId, edited.revision)
    await db.commit()
    assert await _slugs(db, settings, 'mercusuar tua') == ['danau-hening']
    assert len(await _states(db)) == 1

    await content.unpublish(db, library.owner, live.documentId, edited.revision)
    # Same transaction: gone before the commit, back after a rollback.
    assert (await db.execute(select(func.count()).select_from(SearchChunk))).scalar_one() == 0
    await db.rollback()
    assert await _slugs(db, settings, 'mercusuar tua') == ['danau-hening']


async def test_meaning_finds_what_the_words_do_not(db, semantic, library):
    embedder = FakeEmbedder({'sunyi': 'hening', 'telaga': 'danau'})
    await library.publish('danau-hening', 'Danau hening', [_heading('Danau hening'), _text('Danau hening. ' * 80)])
    await library.publish('pasar-pagi', 'Belanja di pasar lokal', MARKET)
    assert await _states(db) == ['pending', 'pending']
    assert await _slugs(db, semantic, 'telaga sunyi') == []

    assert await search_index.embed_pending(embedder, MODEL) == {'ready': 2, 'failed': 0}
    result = await search.search(db, semantic, embedder, 'telaga sunyi')
    assert result.meta.mode == 'hybrid'
    assert [hit.slug for hit in result.data] == ['danau-hening']


async def test_vectors_of_another_model_are_not_used(db, semantic, library, monkeypatch):
    embedder = FakeEmbedder({'sunyi': 'hening', 'telaga': 'danau'})
    await library.publish('danau-hening', 'Danau hening', [_heading('Danau hening'), _text('Danau hening. ' * 80)])
    await search_index.embed_pending(embedder, MODEL)
    monkeypatch.setattr(semantic, 'search_embedding_model', 'gemini-embedding-2-next')
    assert await _slugs(db, semantic, 'telaga sunyi', embedder) == []
    assert await search_index.embed_pending(embedder, 'gemini-embedding-2-next') == {'ready': 1, 'failed': 0}
    await db.rollback()
    assert await _slugs(db, semantic, 'telaga sunyi', embedder) == ['danau-hening']


async def test_failed_vectors_are_recorded_and_retried(db, semantic, library):
    embedder = FakeEmbedder()
    embedder.error = GeminiTimeout('TimeoutError')
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    assert await search_index.embed_pending(embedder, MODEL) == {'ready': 0, 'failed': 1}
    state = (await db.execute(select(SearchIndexState))).scalar_one()
    assert (state.status, state.error_code, state.attempts) == ('failed', 'GeminiTimeout', 1)
    assert await _slugs(db, semantic, 'perahu nelayan') == ['danau-hening']

    embedder.error = None
    assert await search_index.embed_pending(embedder, MODEL) == {'ready': 1, 'failed': 0}
    assert await search_index.embed_pending(embedder, MODEL) == {'ready': 0, 'failed': 0}


async def test_unchanged_sections_keep_their_vector(db, semantic, library):
    embedder = FakeEmbedder()
    live = await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    await search_index.embed_pending(embedder, MODEL)
    embedder.inputs.clear()

    again = await content.publish(db, library.owner, live.documentId, live.revision)
    await db.commit()
    assert await _states(db) == ['ready']

    changed = ArticlePatch.model_validate({**library.fields('danau-hening', 'Pagi di tepi danau', [_heading('Baru'), _text('Bagian baru.'), *LAKE]), 'revision': again.revision})
    edited = await content.update_draft(db, library.owner, live.documentId, changed)
    await content.publish(db, library.owner, live.documentId, edited.revision)
    await db.commit()
    await search_index.embed_pending(embedder, MODEL)
    assert len(embedder.inputs) == 1 and 'Bagian baru.' in embedder.inputs[0]


async def test_articles_published_before_the_index_are_added(db, settings, library):
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    for model in (SearchChunk, SearchIndexState):
        await db.execute(model.__table__.delete())
    await db.commit()
    assert await search_index.add_missing() == 1
    assert await search_index.add_missing() == 0
    assert await _slugs(db, settings, 'perahu nelayan') == ['danau-hening']


async def test_query_vectors_are_cached_and_have_their_own_quota(db, semantic, library):
    embedder = FakeEmbedder()
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    await search.search(db, semantic, embedder, 'Perahu Nelayan')
    await search.search(db, semantic, embedder, 'perahu  nelayan')
    assert len(embedder.inputs) == 1
    for i in range(6):
        result = await search.search(db, semantic, embedder, f'perahu nelayan {"abcdef"[i]}')
    # The allowance of 5 is used up: still an answer, from the words alone, and no call to the provider.
    assert result.meta.mode == 'text' and [hit.slug for hit in result.data] == ['danau-hening']
    assert len(embedder.inputs) == 5
    quotas = (await db.execute(select(DailyQuota.provider, DailyQuota.used))).all()
    assert [tuple(row) for row in quotas] == [('gemini-search', 5)]
    keys = (await db.execute(select(SearchQueryCache.key))).scalars().all()
    assert all(len(key) == 64 for key in keys)


async def test_provider_failure_falls_back_to_words(db, semantic, library):
    embedder = FakeEmbedder()
    embedder.error = GeminiTimeout('TimeoutError')
    await library.publish('danau-hening', 'Pagi di tepi danau', LAKE)
    result = await search.search(db, semantic, embedder, 'perahu nelayan')
    assert result.meta.mode == 'text' and [hit.slug for hit in result.data] == ['danau-hening']


async def test_search_endpoint_limits_input_and_visitors(http, db, settings, library):
    headers = {'Authorization': f'Bearer {settings.api_content_token.get_secret_value()}'}
    url = '/api/public/search'
    assert (await http.get(url, params={'q': 'danau'})).status_code == 401
    for bad in ({}, {'q': 'a'}, {'q': '   '}, {'q': 'a' * 81}, {'q': 'a' * 500}):
        assert (await http.get(url, params=bad, headers=headers)).status_code == 400
    assert (await http.get(url, params={'q': 'a' * 80}, headers=headers)).status_code == 200
    assert (await http.get(url, params={'q': 'danau'}, headers={**headers, 'X-Visitor-Key': '203.0.113.9'})).status_code == 400

    visitor = {**headers, 'X-Visitor-Key': 'ab' * 32}
    codes = [(await http.get(url, params={'q': 'danau'}, headers=visitor)).status_code for _ in range(search.VISITOR_LIMIT)]
    assert set(codes) == {200}
    blocked = await http.get(url, params={'q': 'danau'}, headers=visitor)
    assert blocked.status_code == 429 and blocked.json()['error']['code'] == 'SEARCH_RATE_LIMITED'
    assert 1 <= int(blocked.headers['Retry-After']) <= 61
    assert (await http.get(url, params={'q': 'danau'}, headers={**headers, 'X-Visitor-Key': 'cd' * 32})).status_code == 200
    assert 'ab' * 32 not in (await db.execute(select(RequestThrottle.key))).scalars().all()


async def test_publishing_makes_vectors_after_the_answer_and_survives_a_failure(http, db, settings, semantic, library):
    embedder = FakeEmbedder()
    embedder.error = GeminiTimeout('TimeoutError')
    http.app.dependency_overrides[get_embedder] = lambda: embedder
    draft = await library.draft('danau-hening', 'Pagi di tepi danau', LAKE)
    await db.commit()
    origin = {'Origin': 'http://127.0.0.1:8000'}
    login = await http.post('/api/admin/login', json={'username': 'admin-search', 'password': 'correct horse battery staple'}, headers=origin)
    headers = {**origin, 'X-CSRF-Token': login.json()['data']['csrfToken']}
    url = f'/api/admin/articles/{draft.documentId}/publish'
    assert (await http.post(url, json={'revision': draft.revision}, headers=headers)).status_code == 200
    assert await _states(db) == ['failed']
    await db.rollback()
    assert (await db.execute(select(Article.published_snapshot_id))).scalar_one() is not None
    embedder.error = None
    assert (await http.post(url, json={'revision': draft.revision}, headers=headers)).status_code == 200
    await db.rollback()
    assert await _states(db) == ['ready']


# Reader MCP


@asynccontextmanager
async def _public_mcp(settings):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8000') as client:
        yield client


async def _rpc(client, method: str, params: dict | None = None, **headers):
    body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
    return await client.post('/mcp-public/', json=body, headers={'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-06-18', **headers})


async def _call(client, tool: str, **arguments) -> dict:
    response = await _rpc(client, 'tools/call', {'name': tool, 'arguments': arguments})
    return json.loads(response.json()['result']['content'][0]['text'])


async def test_public_mcp_is_off_unless_switched_on(http):
    assert (await _rpc(http, 'tools/list')).status_code == 404


async def test_public_mcp_reads_published_guides_only(engine, db, settings, library, monkeypatch):
    from app import mcp_server

    monkeypatch.setattr(settings, 'mcp_enabled', False)
    monkeypatch.setattr(settings, 'mcp_public_enabled', True)
    await library.publish('danau-hening', 'Pagi di tepi danau', [*LAKE, _text('panjang ' * 1000)])
    monkeypatch.setattr('app.mcp_public.MAX_GUIDE_CHARS', 5000)
    await library.draft('rahasia', 'Artikel yang belum terbit', [_heading('Rahasia'), _text('Gua tersembunyi.')])
    await db.commit()
    async with _public_mcp(settings) as client:
        tools = (await _rpc(client, 'tools/list')).json()['result']['tools']
        assert [tool['name'] for tool in tools] == ['search_guides', 'read_guide']
        found = await _call(client, 'search_guides', query='perahu nelayan')
        assert found['results'][0]['url'] == 'http://127.0.0.1:4321/panduan/danau-hening#naik-perahu'
        guide = await _call(client, 'read_guide', slug='danau-hening')
        assert '## Naik perahu' in guide['text'] and len(guide['text']) == 5000 and guide['truncated'] is True
        assert (await _call(client, 'read_guide', slug='rahasia'))['error']['code'] == 'ARTICLE_NOT_FOUND'
        assert (await _call(client, 'search_guides', query='gua tersembunyi'))['results'] == []
        assert (await _call(client, 'search_guides', query='a' * 81))['error']['code'] == 'INVALID_REQUEST'
        assert (await _rpc(client, 'tools/list', {'padding': 'x' * 20_000})).status_code == 413
        assert (await _rpc(client, 'tools/list', Host='evil.example')).status_code == 421
        codes = [(await _rpc(client, 'tools/list')).status_code for _ in range(30)]
        assert codes[0] == 200 and codes[-1] == 429
    assert len(await mcp_server.mcp.list_tools()) == 5


def test_search_text_errors_are_not_content(settings):
    with pytest.raises(AppError):
        search.normalize('\x00')
