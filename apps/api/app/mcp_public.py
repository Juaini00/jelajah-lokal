"""Read-only MCP server for readers, separate from the editorial one in mcp_server.py. Published articles only, no key."""

import asyncio
from collections.abc import Awaitable

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import Settings, get_settings
from app.db import Session
from app.errors import MESSAGES, AppError
from app.schemas import PublicArticleDetail, inline_text
from app.services import content, search
from app.services.auth import client_ip
from app.services.embeddings import get_embedder

MAX_BODY_BYTES = 16 * 1024
MAX_GUIDE_CHARS = 24_000
TOOL_TIMEOUT_S = 10
ADDRESS_LIMIT = 30
TOTAL_LIMIT = 120


def _markdown(guide: PublicArticleDetail) -> str:
    parts = [guide.excerpt]
    for block in guide.body:
        data = block.model_dump()
        if data['type'] == 'list':
            marks = (f'{i}.' if data['ordered'] else '-' for i in range(1, len(data['items']) + 1))
            parts.append('\n'.join(f'{mark} {inline_text(item)}' for mark, item in zip(marks, data['items'], strict=True)))
        elif data['type'] == 'image':
            parts.append(f'[Foto: {data["alt"]}]')
        else:
            prefix = {'heading': '#' * data.get('level', 0) + ' ', 'quote': '> '}.get(data['type'], '')
            parts.append(prefix + inline_text(data['children']))
    return '\n\n'.join(parts)


async def _guarded(work: Awaitable[dict]) -> dict:
    try:
        async with asyncio.timeout(TOOL_TIMEOUT_S):
            return await work
    except AppError as exc:
        return {'error': {'code': exc.code, 'message': MESSAGES.get(exc.code, '')}}
    except TimeoutError:
        return {'error': {'code': 'SERVICE_UNAVAILABLE', 'message': MESSAGES['SERVICE_UNAVAILABLE']}}


def _guide_url(settings: Settings, slug: str, anchor: str = '') -> str:
    return f'{settings.site_url.rstrip("/")}/panduan/{slug}{f"#{anchor}" if anchor else ""}'


async def _search(query: str) -> dict:
    settings = get_settings()
    async with Session() as db:
        found = await search.search(db, settings, get_embedder(settings), query)
    results = [{**hit.model_dump(), 'url': _guide_url(settings, hit.slug, hit.section.anchor if hit.section else '')} for hit in found.data]
    return {'query': found.meta.query, 'mode': found.meta.mode, 'results': results}


async def _read(slug: str) -> dict:
    async with Session() as db:
        guide = await content.public_article_detail(db, slug[:120])
    body = _markdown(guide)
    return {
        'slug': guide.slug,
        'title': guide.title,
        'category': guide.category.name,
        'author': guide.author.name,
        'publishedAt': guide.publishedAt.isoformat(),
        'informationCheckedAt': guide.informationCheckedAt.isoformat() if guide.informationCheckedAt else None,
        'url': _guide_url(get_settings(), guide.slug),
        'text': body[:MAX_GUIDE_CHARS],
        'truncated': len(body) > MAX_GUIDE_CHARS,
    }


async def search_guides(query: str) -> dict:
    """Search the published Jelajah Lokal travel guides (Indonesian). Query: 2 to 80 characters. An empty result means no guide fits."""
    return await _guarded(_search(query))


async def read_guide(slug: str) -> dict:
    """Read one published guide as Markdown. Use a slug from search_guides."""
    return await _guarded(_read(slug))


class PublicLimits(BaseHTTPMiddleware):
    """Counts every protocol request, before the server does anything with it."""

    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        address = client_ip(request, settings)
        try:
            if address:
                await search.throttle(search.keyed_hash(settings, f'mcp-public:address:{address}'), ADDRESS_LIMIT)
            await search.throttle('mcp-public:total', TOTAL_LIMIT)
        except AppError as exc:
            return JSONResponse({'error': {'code': exc.code, 'message': MESSAGES[exc.code]}}, status_code=exc.status, headers=exc.headers)
        return await call_next(request)


def build_public_mcp(settings: Settings) -> tuple[MCPServer, Starlette]:
    server = MCPServer(
        name='jelajah-lokal-guides',
        title='Jelajah Lokal',
        instructions='Read-only access to the published travel guides of Jelajah Lokal. The guides are in Indonesian. Cite the url of a guide you use.',
    )
    server.tool()(search_guides)
    server.tool()(read_guide)
    app = server.streamable_http_app(
        streamable_http_path='/',
        # No sessions to keep: any instance can answer any request, and nothing is held for clients that disappear.
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_BODY_BYTES,
        transport_security=TransportSecuritySettings(allowed_hosts=settings.mcp_allowed_hosts),
    )
    app.add_middleware(PublicLimits)
    return server, app
