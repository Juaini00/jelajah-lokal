import asyncio
import hashlib
import hmac
import ipaddress
from datetime import datetime, timedelta, timezone

from fastapi import Request
from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import Session
from app.errors import AppError
from app.models import AdminSession, LoginThrottle, Principal
from app.schemas import LoginInput, PrincipalDTO, SessionDTO
from app.security import constant_time_eq, generate_token, hash_password, token_digest, verify_password

MAX_FAILURES = 5
WINDOW = timedelta(minutes=15)

# Checked when the username does not exist, so the answer takes as long as for a wrong password.
_DUMMY_HASH = hash_password(generate_token())


def principal_dto(principal: Principal) -> PrincipalDTO:
    return PrincipalDTO(documentId=principal.id, username=principal.username, role=principal.role)


def _keyed_hash(settings: Settings, value: str) -> str:
    return hmac.new(settings.admin_session_secret.get_secret_value().encode(), value.encode(), hashlib.sha256).hexdigest()


def client_ip(request: Request, settings: Settings) -> str | None:
    """The visitor's address, or None when only the proxy's address is known: limiting that would lock everyone out."""
    if settings.client_ip_header:
        raw = request.headers.get(settings.client_ip_header, '')
    elif settings.environment in ('production', 'staging'):
        return None
    else:
        raw = request.client.host if request.client else ''
    try:
        address = ipaddress.ip_address(raw.strip())
    except ValueError:
        return None
    # One IPv6 customer usually controls a whole /64.
    return str(ipaddress.ip_network((address, 64), strict=False)) if address.version == 6 else str(address)


# Known devices: a login from a browser that signed in before is counted on its own, so nobody can lock the owner out by
# failing on purpose with their username.


def new_device(settings: Settings, username: str) -> str:
    device_id = generate_token()
    return f'{device_id}.{_keyed_hash(settings, f"device-cookie:{device_id}:{username}")}'


def _known_device(settings: Settings, username: str, cookie: str | None) -> str | None:
    device_id, _, signature = (cookie or '').partition('.')
    if signature and constant_time_eq(signature, _keyed_hash(settings, f'device-cookie:{device_id}:{username}')):
        return device_id
    return None


async def _count_attempt(keys: list[str]) -> None:
    """Count this attempt before checking the password, so parallel attempts cannot all slip under the limit."""
    now = datetime.now(timezone.utc)
    expired = LoginThrottle.window_started_at <= now - WINDOW
    retry_after = 0
    async with Session() as db, db.begin():
        for key in sorted(keys):
            stmt = insert(LoginThrottle).values(key=key, failures=1, window_started_at=now)
            stmt = stmt.on_conflict_do_update(
                index_elements=[LoginThrottle.key],
                set_={'failures': case((expired, 1), else_=LoginThrottle.failures + 1), 'window_started_at': case((expired, now), else_=LoginThrottle.window_started_at)},
            ).returning(LoginThrottle.failures, LoginThrottle.window_started_at)
            failures, started = (await db.execute(stmt)).one()
            if failures > MAX_FAILURES:
                # The window is not extended by attempts made while blocked.
                retry_after = max(retry_after, int((started + WINDOW - now).total_seconds()) + 1)
    if retry_after:
        raise AppError('LOGIN_RATE_LIMITED', headers={'Retry-After': str(min(retry_after, int(WINDOW.total_seconds())))})


async def login(db: AsyncSession, settings: Settings, request: Request, payload: LoginInput, device_cookie: str | None) -> tuple[SessionDTO, str]:
    origin = request.headers.get('origin')
    if origin is None or origin not in settings.admin_allowed_origins:
        raise AppError('FORBIDDEN')
    device = _known_device(settings, payload.username, device_cookie)
    address = client_ip(request, settings)
    if device:
        account_key, address_key = _keyed_hash(settings, f'throttle:device:{device}'), None
    else:
        account_key = _keyed_hash(settings, f'throttle:username:{payload.username}')
        address_key = _keyed_hash(settings, f'throttle:address:{address}') if address else None
    await _count_attempt([key for key in (account_key, address_key) if key])

    principal = (await db.execute(select(Principal).where(Principal.username == payload.username, Principal.active.is_(True), Principal.role.in_(('admin', 'editor'))))).scalar_one_or_none()
    stored = principal.password_hash if principal and principal.password_hash else None
    # Argon2 takes tens of milliseconds of CPU: keep it off the event loop.
    matches = await asyncio.to_thread(verify_password, payload.password, stored or _DUMMY_HASH)
    if principal is None or stored is None or not matches:
        raise AppError('AUTH_REQUIRED')

    await db.execute(delete(LoginThrottle).where(LoginThrottle.key == account_key))
    if address_key:
        # Take back only this attempt: one valid account must not clear an address that is guessing others.
        await db.execute(LoginThrottle.__table__.update().where(LoginThrottle.key == address_key).values(failures=func.greatest(LoginThrottle.failures - 1, 0)))
    token = generate_token()
    csrf_token = generate_token()
    session = AdminSession(
        token_hash=token_digest(token),
        principal_id=principal.id,
        csrf_token=csrf_token,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=settings.admin_session_ttl_seconds),
    )
    db.add(session)
    await db.flush()
    return SessionDTO(principal=principal_dto(principal), csrfToken=csrf_token), token


async def logout(db: AsyncSession, settings: Settings, raw_token: str | None) -> None:
    if not raw_token:
        return
    digest = token_digest(raw_token)
    row = (await db.execute(select(AdminSession).where(AdminSession.token_hash == digest))).scalar_one_or_none()
    if row is not None:
        await db.delete(row)
