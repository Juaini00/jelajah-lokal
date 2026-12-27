"""One JSON log line per request, and optional error tracking. Neither records bodies, query strings, secret headers or addresses."""

import json
import logging
import time
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings

logger = logging.getLogger('jelajah')


class QueryCounter:
    """Shared by reference, so queries made in the request's own task and context still reach the middleware."""

    value = 0


_queries: ContextVar[QueryCounter | None] = ContextVar('queries', default=None)


def log_event(level: str, name: str, **fields) -> None:
    line = {'timestamp': datetime.now(timezone.utc).isoformat(), 'level': level, 'component': 'api', 'event': name, **fields}
    logger.log(logging.getLevelNamesMapping()[level.upper()], json.dumps(line, ensure_ascii=False))


def configure_logging() -> None:
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(message)s'))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    # Uvicorn's own access log prints the client address and the full query string.
    logging.getLogger('uvicorn.access').disabled = True


def count_queries(engine: AsyncEngine) -> None:
    @event.listens_for(engine.sync_engine, 'before_cursor_execute')
    def _count(*_args) -> None:
        counter = _queries.get()
        if counter is not None:
            counter.value += 1


def _route(request: Request) -> str:
    """The route template, never the raw path: that can hold a slug, an ID or whatever a scanner sent."""
    path = request.url.path
    for mount in ('/admin', '/mcp', '/mcp-public'):
        if path == mount or path.startswith(f'{mount}/'):
            return mount
    return getattr(request.scope.get('route'), 'path', None) or 'unmatched'


def add_request_log(app: FastAPI) -> None:
    @app.middleware('http')
    async def request_log(request: Request, call_next):
        counter = QueryCounter()
        token = _queries.set(counter)
        started = time.perf_counter()
        status = 500
        error_type = None
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            _queries.reset(token)
            fields = {
                'requestId': getattr(request.state, 'request_id', None),
                'method': request.method,
                'route': _route(request),
                'status': status,
                'durationMs': round((time.perf_counter() - started) * 1000, 1),
                'queries': counter.value,
                'errorCode': getattr(request.state, 'error_code', None),
                'errorType': error_type or getattr(request.state, 'error_type', None),
            }
            # Platform health checks would drown everything else.
            if fields['route'] != '/healthz' or status != 200:
                log_event('error' if status >= 500 else 'info', 'http.request', **{k: v for k, v in fields.items() if v is not None})


def scrub(sentry_event: dict, _hint: dict) -> dict:
    """Keep the stack trace and route; drop everything that can hold content, credentials or an address."""
    for key in ('user', 'extra', 'breadcrumbs', 'server_name'):
        sentry_event.pop(key, None)
    if 'request' in sentry_event:
        sentry_event['request'] = {'method': sentry_event['request'].get('method')}
    for value in (sentry_event.get('exception') or {}).get('values') or []:
        # Database and validation messages quote the values they failed on.
        value['value'] = '[removed]'
    return sentry_event


def configure_error_tracking(settings: Settings) -> None:
    dsn = settings.sentry_dsn.get_secret_value()
    if not dsn:
        return
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn,
        environment=settings.environment,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size='never',
        max_breadcrumbs=0,
        before_send=scrub,
        # The JSON log lines are not errors of their own.
        integrations=[LoggingIntegration(level=None, event_level=None)],
    )


def capture_exception(exc: Exception) -> None:
    import sentry_sdk

    # Does nothing until configure_error_tracking has run with a DSN.
    sentry_sdk.capture_exception(exc)
