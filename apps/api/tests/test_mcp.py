import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models import Article
from app.schemas import ArticleCreate
from app.services import content
from app.testing import FIXTURE_EXCERPT, build_test_app

KEY = 'test-only-mcp-key-0123456789abcdef'
HOST = 'api.example.test'
BODY = [{'type': 'paragraph', 'children': [{'type': 'text', 'text': 'Kata bermakna ' * 120}]}]


@asynccontextmanager
async def _editorial_mcp(settings, monkeypatch):
    monkeypatch.setattr(settings, 'mcp_enabled', True)
    monkeypatch.setattr(settings, 'mcp_api_key', SecretStr(KEY))
    monkeypatch.setattr(settings, 'mcp_allowed_hosts', [HOST])
    app = build_test_app()
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=transport, base_url=f'https://{HOST}') as client:
        yield client


async def _rpc(client, method: str, params: dict, **headers):
    body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}
    return await client.post('/mcp/', json=body, headers={'Accept': 'application/json, text/event-stream', **headers})


async def _initialize(client, **headers):
    return await _rpc(client, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}, **headers)


def _result(response) -> dict:
    assert response.status_code == 200, response.text
    return json.loads(next(line for line in response.text.splitlines() if line.startswith('data: {'))[6:])['result']


@pytest.fixture
async def draft(db, admin_principal_factory):
    owner = admin_principal_factory(username='admin-mcp')
    db.add(owner)
    await db.flush()
    article = await content.create_draft(db, owner, ArticleCreate(title='Judul uji', body=BODY))
    await db.commit()
    return article


async def test_editorial_mcp_answers_only_on_the_configured_hosts(engine, settings, monkeypatch):
    async with _editorial_mcp(settings, monkeypatch) as client:
        assert (await _initialize(client, **{'X-MCP-API-Key': KEY})).status_code == 200
        assert (await _initialize(client, **{'X-MCP-API-Key': KEY, 'Host': 'evil.example'})).status_code == 421
        # The key is still checked first, whatever the host.
        assert (await _initialize(client)).status_code == 401
        assert (await _initialize(client, **{'X-MCP-API-Key': 'wrong', 'Host': 'evil.example'})).status_code == 401


async def test_an_agent_can_fill_metadata_but_not_publish(db, draft, ai_enabled, monkeypatch):
    async with _editorial_mcp(ai_enabled, monkeypatch) as client:
        session = (await _initialize(client, **{'X-MCP-API-Key': KEY})).headers['mcp-session-id']
        headers = {'X-MCP-API-Key': KEY, 'Mcp-Session-Id': session, 'MCP-Protocol-Version': '2025-06-18'}

        async def call(tool: str, **arguments) -> dict:
            return json.loads(_result(await _rpc(client, 'tools/call', {'name': tool, 'arguments': arguments}, **headers))['content'][0]['text'])

        tools = _result(await _rpc(client, 'tools/list', {}, **headers))['tools']
        assert [tool['name'] for tool in tools] == ['list_drafts', 'read_draft', 'generate_metadata', 'apply_metadata', 'read_usage']

        article_id = str(draft.documentId)
        assert [item['documentId'] for item in (await call('list_drafts'))['drafts']] == [article_id]
        before = (await call('read_draft', articleDocumentId=article_id))['draft']
        generated = await call('generate_metadata', articleDocumentId=article_id, idempotencyKey=str(uuid4()))
        assert generated['result']['excerpt'] == FIXTURE_EXCERPT
        assert (await call('read_usage'))['used'] == 1
        # A suggestion alone changes nothing.
        assert (await call('read_draft', articleDocumentId=article_id))['draft'] == before

        applied = await call('apply_metadata', requestId=generated['requestId'], selectedFields=['excerpt'], excerpt=FIXTURE_EXCERPT)
        assert applied['selectedFields'] == ['excerpt']
        after = (await call('read_draft', articleDocumentId=article_id))['draft']
        assert {key for key in after if after[key] != before[key]} == {'excerpt', 'revision', 'updatedAt'}
        assert (await call('read_draft', articleDocumentId=str(uuid4())))['error']['code'] == 'ARTICLE_NOT_FOUND'
    assert (await db.execute(select(Article.published_snapshot_id))).scalars().all() == [None]
