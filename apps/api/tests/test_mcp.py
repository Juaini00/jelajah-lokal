from contextlib import asynccontextmanager

import httpx
from pydantic import SecretStr

KEY = 'test-only-mcp-key-0123456789abcdef'
HOST = 'api.example.test'


@asynccontextmanager
async def _editorial_mcp(settings, monkeypatch):
    from app.main import create_app

    monkeypatch.setattr(settings, 'mcp_enabled', True)
    monkeypatch.setattr(settings, 'mcp_api_key', SecretStr(KEY))
    monkeypatch.setattr(settings, 'mcp_allowed_hosts', [HOST])
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f'https://{HOST}') as client:
            yield client


async def _initialize(client, **headers):
    params = {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}
    return await client.post('/mcp/', json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': params}, headers={'Accept': 'application/json, text/event-stream', **headers})


async def test_editorial_mcp_answers_only_on_the_configured_hosts(engine, settings, monkeypatch):
    async with _editorial_mcp(settings, monkeypatch) as client:
        assert (await _initialize(client, **{'X-MCP-API-Key': KEY})).status_code == 200
        assert (await _initialize(client, **{'X-MCP-API-Key': KEY, 'Host': 'evil.example'})).status_code == 421
        # The key is still checked first, whatever the host.
        assert (await _initialize(client)).status_code == 401
        assert (await _initialize(client, **{'X-MCP-API-Key': 'wrong', 'Host': 'evil.example'})).status_code == 401
