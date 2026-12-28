from collections.abc import Callable
from uuid import UUID

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import Settings
from app.db import Session
from app.errors import AppError
from app.models import Principal
from app.schemas import ApplyInput, ApplyValues, GenerateInput
from app.services import content, editorial, mcp_keys
from app.services.gemini import GeminiClient


def _error_dict(exc: AppError) -> dict:
    return {'error': {'code': exc.code, 'status': exc.status}}


class ApiKeyMiddleware(BaseHTTPMiddleware):
    """Decides on every request which agent is calling. The tools read it from the request that called them."""

    def __init__(self, app, settings: Settings):
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next):
        async with Session() as db:
            principal = await mcp_keys.authenticate(db, self._settings, request.headers.get('x-mcp-api-key', ''))
            await db.commit()
        if principal is None:
            return JSONResponse({'error': {'code': 'AUTH_REQUIRED', 'message': 'Invalid, expired or revoked MCP API key'}}, status_code=401)
        request.state.agent = principal
        return await call_next(request)


def _agent(ctx: Context) -> Principal:
    # Never from the MCP session: another key could have opened that.
    return ctx.request_context.request.state.agent


def build_mcp(settings: Settings, gemini: Callable[[Settings], GeminiClient]) -> tuple[MCPServer, Starlette]:
    mcp = MCPServer(name='jelajah-lokal-editorial', title='Jelajah Lokal Editorial', instructions='Read-only draft access plus metadata generation/application for authorized agents.')

    @mcp.tool(description='List saved article drafts accessible to the editorial service principal.')
    async def list_drafts(ctx: Context) -> dict:
        principal = _agent(ctx)
        async with Session() as db:
            try:
                drafts = await content.list_drafts(db, principal, limit=50)
                await db.commit()
            except AppError as exc:
                await db.rollback()
                return _error_dict(exc)
        return {'drafts': [d.model_dump(mode='json') for d in drafts]}

    @mcp.tool(description='Read a single article draft by documentId.')
    async def read_draft(articleDocumentId: str, ctx: Context) -> dict:
        principal = _agent(ctx)
        async with Session() as db:
            try:
                article = await content.load_owned_article(db, principal, UUID(articleDocumentId))
                snapshot = await content.get_snapshot(db, article)
                await db.commit()
            except AppError as exc:
                await db.rollback()
                return _error_dict(exc)
        return {'draft': content.draft_dto(article, snapshot).model_dump(mode='json')}

    @mcp.tool(description='Generate editorial metadata (excerpt/metaDescription/suggestedTags) for a draft via Gemini.')
    async def generate_metadata(articleDocumentId: str, idempotencyKey: str, ctx: Context) -> dict:
        principal = _agent(ctx)
        client = gemini(settings)
        async with Session() as db:
            try:
                payload = GenerateInput(articleDocumentId=UUID(articleDocumentId), idempotencyKey=UUID(idempotencyKey))
                result = await editorial.generate(db, settings, client, principal, payload)
                await db.commit()
            except AppError as exc:
                await db.rollback()
                return _error_dict(exc)
        return result.model_dump(mode='json')

    @mcp.tool(description='Apply selected generated metadata fields to a draft.')
    async def apply_metadata(requestId: str, selectedFields: list[str], ctx: Context, excerpt: str | None = None, metaDescription: str | None = None, tags: list[str] | None = None) -> dict:
        principal = _agent(ctx)
        async with Session() as db:
            try:
                values = ApplyValues(**{k: v for k, v in {'excerpt': excerpt, 'metaDescription': metaDescription, 'tags': tags}.items() if k in selectedFields})
                payload = ApplyInput(requestId=UUID(requestId), selectedFields=selectedFields, values=values)
                result = await editorial.apply(db, principal, payload)
                await db.commit()
            except AppError as exc:
                await db.rollback()
                return _error_dict(exc)
        return result.model_dump(mode='json')

    @mcp.tool(description='Read the current Gemini usage/quota/busy state.')
    async def read_usage() -> dict:
        async with Session() as db:
            result = await editorial.usage(db, settings)
            await db.commit()
        return result.model_dump(mode='json')

    app = mcp.streamable_http_app(streamable_http_path='/', transport_security=TransportSecuritySettings(allowed_hosts=settings.mcp_allowed_hosts))
    app.add_middleware(ApiKeyMiddleware, settings=settings)
    return mcp, app
