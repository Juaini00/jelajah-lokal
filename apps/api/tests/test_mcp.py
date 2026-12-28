import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, update

from app.models import Article, McpKey, Principal
from app.schemas import ArticleCreate, McpKeyInput
from app.services import content, history, mcp_keys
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


async def test_each_agent_has_its_own_key_and_name_in_the_history(db, draft, ai_enabled, monkeypatch):
    admin = (await db.execute(select(Principal).where(Principal.role == 'admin'))).scalar_one()
    riset = await mcp_keys.create_key(db, admin, McpKeyInput(name='riset', expiresInDays=30))
    lain = await mcp_keys.create_key(db, admin, McpKeyInput(name='lain', expiresInDays=30))
    await db.commit()
    assert riset.secret not in str((await db.execute(select(McpKey.__table__))).all())

    async with _editorial_mcp(ai_enabled, monkeypatch) as client:
        session = (await _initialize(client, **{'X-MCP-API-Key': riset.secret})).headers['mcp-session-id']

        async def call(key: str, tool: str, **arguments) -> dict:
            headers = {'X-MCP-API-Key': key, 'Mcp-Session-Id': session, 'MCP-Protocol-Version': '2025-06-18'}
            return json.loads(_result(await _rpc(client, 'tools/call', {'name': tool, 'arguments': arguments}, **headers))['content'][0]['text'])

        generated = await call(riset.secret, 'generate_metadata', articleDocumentId=str(draft.documentId), idempotencyKey=str(uuid4()))
        change = {'requestId': generated['requestId'], 'selectedFields': ['excerpt'], 'excerpt': FIXTURE_EXCERPT}
        # The key of the call counts, not the one that opened the session.
        assert (await call(lain.secret, 'apply_metadata', **change))['error']['code'] == 'ARTICLE_NOT_FOUND'
        assert (await call(riset.secret, 'apply_metadata', **change))['applied'] is True
        latest = (await history.events(db, draft.documentId))[0]
        assert (latest.action, latest.fields, latest.actor.name, latest.actor.kind) == ('metadata_applied', ['excerpt'], 'riset', 'agent')

        # A second key for the same agent works next to the first, so keys can be replaced without a gap.
        second = await mcp_keys.create_key(db, admin, McpKeyInput(name='riset', expiresInDays=1))
        await mcp_keys.revoke_key(db, riset.key.id)
        await db.commit()
        old = {'X-MCP-API-Key': riset.secret, 'Mcp-Session-Id': session}
        assert (await _rpc(client, 'tools/list', {}, **old)).status_code == 401
        assert 'used' in await call(second.secret, 'read_usage')
        await db.execute(update(McpKey).values(expires_at=datetime.now(UTC)))
        await db.commit()
        assert (await _initialize(client, **{'X-MCP-API-Key': second.secret})).status_code == 401
    assert {key.name: key.lastUsedAt is not None for key in await mcp_keys.list_keys(db)} == {'riset': True, 'lain': True}


async def test_without_a_shared_key_only_agent_keys_open_the_server(engine, settings, monkeypatch):
    async with _editorial_mcp(settings, monkeypatch) as client:
        monkeypatch.setattr(settings, 'mcp_api_key', SecretStr(''))
        for key in ({}, {'X-MCP-API-Key': ''}, {'X-MCP-API-Key': KEY}):
            assert (await _initialize(client, **key)).status_code == 401


async def test_only_an_admin_manages_keys_and_sees_all_activity(db, admin_principal_factory):
    db.add_all([admin_principal_factory(username='kepala'), admin_principal_factory(username='editor-biasa', role='editor')])
    await db.commit()
    origin = {'Origin': 'http://127.0.0.1:8000'}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_test_app()), base_url='http://127.0.0.1:8000') as client:
        for username, status in (('editor-biasa', 403), ('kepala', 200)):
            login = await client.post('/api/admin/login', json={'username': username, 'password': 'correct horse battery staple'}, headers=origin)
            headers = {**origin, 'X-CSRF-Token': login.json()['data']['csrfToken']}
            assert (await client.get('/api/admin/mcp-keys', headers=headers)).status_code == status
            assert (await client.get('/api/admin/activity', headers=headers)).status_code == status
            made = await client.post('/api/admin/mcp-keys', json={'name': 'agen-1', 'expiresInDays': 7}, headers=headers)
            assert made.status_code == (201 if status == 200 else 403)
        key = made.json()['data']
        assert key['key']['hint'] == key['secret'][-4:]
        assert (await client.post('/api/admin/mcp-keys', json={'name': 'Agen 1', 'expiresInDays': 7}, headers=headers)).status_code == 422
        assert (await client.post('/api/admin/mcp-keys', json={'name': 'agen-1', 'expiresInDays': 366}, headers=headers)).status_code == 422
        revoked = [(await client.post(f'/api/admin/mcp-keys/{key["key"]["id"]}/revoke', headers=headers)).json()['data']['revokedAt'] for _ in range(2)]
        assert revoked[0] and revoked[0] == revoked[1]
        # An agent account is not a login.
        assert (await client.post('/api/admin/login', json={'username': 'agent:agen-1', 'password': key['secret']}, headers=origin)).status_code == 401
