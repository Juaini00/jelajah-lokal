from collections.abc import Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from app.config import Settings, get_settings
from app.db import engine
from app.errors import register_errors
from app.mcp_public import build_public_mcp
from app.mcp_server import build_mcp
from app.observability import add_request_log, configure_error_tracking, configure_logging, count_queries
from app.routers import admin_auth, admin_content, admin_editorial, admin_keys, public
from app.services.gemini import GeminiClient, get_gemini_client

# Built by `pnpm --filter admin build` (vite outDir); lives inside apps/api so `fastapi deploy` uploads it.
ADMIN_DIST = Path(__file__).resolve().parents[1] / 'admin_dist'


SECURITY_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    # The admin's own GET requests may be checked by Referer, so same-origin requests must keep sending it.
    'Referrer-Policy': 'same-origin',
    'Permissions-Policy': 'camera=(), geolocation=(), microphone=(), payment=(), usb=()',
}
API_POLICY = "default-src 'none'; frame-ancestors 'none'"


def admin_policy(settings: Settings) -> str:
    # blob: is the preview of a photo that has not been uploaded yet; data: is the select arrow in the stylesheet.
    images = ' '.join(f'https://{host}' for host in settings.media_allowed_hosts)
    return '; '.join(
        (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self'",
            "font-src 'self'",
            "connect-src 'self'",
            f"img-src 'self' blob: data: {images}",
            "form-action 'self'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        )
    )


class AdminStatic(StaticFiles):
    """Admin SPA: client routes fall back to index.html; hashed build assets cache forever, the shell never."""

    async def get_response(self, path: str, scope: Scope):
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or '.' in path.rsplit('/', 1)[-1]:
                raise
            response = await super().get_response('index.html', scope)
        immutable = path.startswith('assets/') and response.status_code == 200
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if immutable else 'no-cache'
        return response


def create_app(gemini: Callable[[Settings], GeminiClient] = get_gemini_client) -> FastAPI:
    settings = get_settings()
    configure_logging()
    configure_error_tracking(settings)
    editorial_mcp = build_mcp(settings, gemini) if settings.mcp_enabled else None
    public_mcp = build_public_mcp(settings) if settings.mcp_public_enabled else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with AsyncExitStack() as stack:
            if editorial_mcp:
                await stack.enter_async_context(editorial_mcp[0].session_manager.run())
            if public_mcp:
                await stack.enter_async_context(public_mcp[0].session_manager.run())
            yield

    app = FastAPI(title='Jelajah Lokal API', docs_url='/api/docs' if settings.environment != 'production' else None, lifespan=lifespan)

    if settings.cors_allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_allowed_origins, allow_credentials=True, allow_methods=['*'], allow_headers=['*'])

    add_request_log(app)
    admin_csp = admin_policy(settings)

    # Added last, so it runs first: the log line needs the request ID.
    @app.middleware('http')
    async def request_context(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        if request.url.path.startswith(('/api', '/healthz', '/readyz', '/mcp')):
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Request-Id'] = request.state.request_id
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith('/admin'):
            response.headers['Content-Security-Policy'] = admin_csp
        elif app.docs_url is None or request.url.path != app.docs_url:
            # The development-only API docs page loads its assets from a CDN.
            response.headers['Content-Security-Policy'] = API_POLICY
        return response

    register_errors(app)

    app.include_router(public.router)
    app.include_router(admin_auth.router)
    app.include_router(admin_content.router)
    app.include_router(admin_editorial.router)
    app.include_router(admin_keys.router)

    if editorial_mcp:
        app.mount('/mcp', editorial_mcp[1])

    if public_mcp:
        app.mount('/mcp-public', public_mcp[1])

    @app.get('/healthz')
    async def healthz():
        return {'status': 'ok'}

    @app.get('/readyz')
    async def readyz():
        try:
            async with engine.connect() as conn:
                await conn.execute(text('SELECT 1'))
        except Exception:  # noqa: BLE001 - any failure means not ready
            return JSONResponse({'status': 'error'}, status_code=503)
        return {'status': 'ok'}

    if ADMIN_DIST.is_dir():
        app.mount('/admin', AdminStatic(directory=str(ADMIN_DIST), html=True), name='admin')

    return app


count_queries(engine)
app = create_app()
