import httpx
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import DbSession
from app.main import create_app


def _dependants(dependant):
    yield dependant
    for child in dependant.dependencies:
        yield from _dependants(child)


async def test_a_failed_commit_is_never_answered_with_success(monkeypatch):
    app = FastAPI()

    @app.post('/write')
    async def write(db: AsyncSession = DbSession):
        return {'saved': True}

    async def commit(self):
        raise RuntimeError('commit failed')

    monkeypatch.setattr(AsyncSession, 'commit', commit)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        assert (await client.post('/write')).status_code == 500


def test_every_route_commits_before_it_answers():
    # FastAPI ends a dependency with `yield` after the response by default: the client could then read the
    # old data right after a successful write.
    scopes = [(route.path, item.scope) for route in iter_route_contexts(create_app().routes) if getattr(route, 'dependant', None) for item in _dependants(route.dependant) if item.call is get_db]
    assert len(scopes) > 30
    assert [path for path, scope in scopes if scope != 'function'] == []
