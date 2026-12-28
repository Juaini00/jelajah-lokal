import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings, get_settings

# Must run before any other test module imports app.db (which binds its
# module-level async engine to DATABASE_URL at import time): point the whole
# process at TEST_DATABASE_URL here, at conftest import time, which pytest
# always imports before collecting sibling test modules in this directory.
_bootstrap = Settings()
if not _bootstrap.test_database_url.get_secret_value():
    collect_ignore_glob = ['*']
else:
    os.environ['DATABASE_URL'] = _bootstrap.test_database_url.get_secret_value()
    get_settings.cache_clear()


@pytest.fixture(scope='session', autouse=True)
def settings():
    if not _bootstrap.test_database_url.get_secret_value():
        pytest.skip('TEST_DATABASE_URL is not configured; set it in the root .env to run backend tests.')
    return get_settings()


@pytest_asyncio.fixture
async def engine(settings):
    from app.db import database_connection
    from app.models import Base

    url, connect_args = database_connection(settings.database_url.get_secret_value())
    eng = create_async_engine(url, connect_args=connect_args, poolclass=NullPool)
    async with eng.begin() as conn:
        for extension in ('vector', 'pg_trgm'):
            await conn.execute(text(f'CREATE EXTENSION IF NOT EXISTS {extension}'))
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def db(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture(autouse=True)
async def _fresh_app_engine_pool():
    # Services open their own short transactions on app.db.engine; each test runs on a new event loop,
    # so pooled connections from a previous test must not be reused.
    yield
    from app.db import engine as app_engine

    await app_engine.dispose()


@pytest.fixture
def admin_principal_factory():
    from app.models import Principal
    from app.security import hash_password

    def make(username='admin-test', role='admin', password='correct horse battery staple'):
        return Principal(username=username, role=role, password_hash=hash_password(password), active=True)

    return make


@pytest_asyncio.fixture
async def http(engine):
    """The real app (fake Gemini and Cloudinary) over an in-process HTTP client."""
    import httpx

    from app.testing import build_test_app

    app = build_test_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8000') as client:
        client.app = app
        yield client


@pytest.fixture
def ai_enabled(settings, monkeypatch):
    monkeypatch.setattr(settings, 'ai_enabled', True)
    monkeypatch.setattr(settings, 'gemini_model', 'gemini-test')
    monkeypatch.setattr(settings, 'gemini_api_key', settings.gemini_api_key.__class__('test-key'))
    return settings
