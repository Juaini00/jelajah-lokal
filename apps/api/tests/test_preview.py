from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.errors import AppError
from app.schemas import ArticleCreate, ArticlePatch
from app.services import content, preview
from app.testing import build_test_app


@pytest.fixture
async def draft(db, admin_principal_factory):
    owner = admin_principal_factory(username='pratinjau')
    db.add(owner)
    await db.flush()
    article = await content.create_draft(db, owner, ArticleCreate(title='Belum terbit'))
    await db.commit()
    return article, owner


def _token(settings, article):
    return preview.create_link(settings, article.documentId).url.rsplit('/', 1)[1]


async def test_a_link_shows_the_latest_saved_draft_with_what_is_missing(db, settings, draft):
    article, owner = draft
    token = _token(settings, article)
    await content.update_draft(db, owner, article.documentId, ArticlePatch(revision=1, title='Sudah diubah'))
    shown = await preview.load(db, settings, token)
    assert (shown.title, shown.revision, shown.category, shown.cover, shown.publishedAt) == ('Sudah diubah', 2, None, None, None)


async def test_a_changed_or_expired_link_opens_nothing(db, settings, draft, monkeypatch):
    article, _ = draft
    token = _token(settings, article)
    flipped = ('A' if token[0] != 'A' else 'B') + token[1:]
    for wrong in ('', 'x', 'é', token[:-2], token + 'AAAA', flipped, f'{token}\n'):
        with pytest.raises(AppError, match='PREVIEW_NOT_FOUND'):
            await preview.load(db, settings, wrong)
    monkeypatch.setattr(preview, 'LIFETIME', timedelta(seconds=-1))
    with pytest.raises(AppError, match='PREVIEW_NOT_FOUND'):
        await preview.load(db, settings, _token(settings, article))


async def test_a_deployed_api_without_the_site_address_gives_no_broken_link(settings, draft, monkeypatch):
    monkeypatch.setattr(settings, 'environment', 'production')
    with pytest.raises(AppError, match='PREVIEW_NOT_CONFIGURED'):
        preview.create_link(settings, draft[0].documentId)
    monkeypatch.setattr(settings, 'site_url', 'https://situs.example')
    link = preview.create_link(settings, draft[0].documentId)
    assert link.url.startswith('https://situs.example/pratinjau/')
    assert timedelta(minutes=59) < link.expiresAt - datetime.now(UTC) <= timedelta(hours=1)


async def test_the_preview_needs_the_content_token_and_the_link(settings, draft):
    token = {'X-Preview-Token': _token(settings, draft[0])}
    site = {'Authorization': f'Bearer {settings.api_content_token.get_secret_value()}'}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_test_app()), base_url='http://test') as client:
        assert (await client.get('/api/public/preview', headers=token)).status_code == 401
        assert (await client.get('/api/public/preview', headers=site)).status_code == 404
        answer = await client.get('/api/public/preview', headers={**site, **token})
    assert (answer.status_code, answer.headers['cache-control'], answer.json()['data']['title']) == (200, 'no-store', 'Belum terbit')
