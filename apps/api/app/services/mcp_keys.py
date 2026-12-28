"""MCP keys per agent. An agent is a service principal; it can have several keys, so one can replace another without a gap."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import Settings
from app.errors import AppError
from app.models import McpKey, Principal
from app.schemas import CreatedMcpKey, McpKeyDTO, McpKeyInput
from app.security import constant_time_eq, generate_token, token_digest
from app.services.history import AGENT_PREFIX, SHARED_KEY_PRINCIPAL

# Tells a person or a secret scanner what a leaked key belongs to.
KEY_PREFIX = 'jlmcp_'
# One write per minute is enough to see whether a key is still in use.
USED_INTERVAL = timedelta(minutes=1)


async def _service_principal(db: AsyncSession, username: str) -> Principal:
    # Two first requests may race to create this row.
    await db.execute(insert(Principal).values(username=username, role='service', active=True).on_conflict_do_nothing(index_elements=[Principal.username]))
    return (await db.execute(select(Principal).where(Principal.username == username, Principal.role == 'service'))).scalar_one()


async def authenticate(db: AsyncSession, settings: Settings, provided: str) -> Principal | None:
    """The agent a key belongs to, or None when the key is unknown, revoked or expired."""
    if not provided:
        return None
    shared = settings.mcp_api_key.get_secret_value()
    if shared and constant_time_eq(provided, shared):
        principal = await _service_principal(db, SHARED_KEY_PRINCIPAL)
        return principal if principal.active else None
    # Keys are 256 random bits, so a plain hash is safe to store and to look up.
    row = (await db.execute(select(McpKey, Principal).join(Principal, McpKey.principal_id == Principal.id).where(McpKey.key_hash == token_digest(provided)))).first()
    if row is None:
        return None
    key, principal = row
    moment = datetime.now(UTC)
    if key.revoked_at or key.expires_at <= moment or not principal.active:
        return None
    if key.last_used_at is None or key.last_used_at < moment - USED_INTERVAL:
        key.last_used_at = moment
    return principal


def _dto(key: McpKey, agent: Principal, creator: Principal) -> McpKeyDTO:
    return McpKeyDTO(
        id=key.id,
        name=agent.username.removeprefix(AGENT_PREFIX),
        hint=key.hint,
        createdAt=key.created_at,
        createdBy=creator.username,
        expiresAt=key.expires_at,
        lastUsedAt=key.last_used_at,
        revokedAt=key.revoked_at,
    )


def _select_keys():
    creator = aliased(Principal)
    return select(McpKey, Principal, creator).join(Principal, McpKey.principal_id == Principal.id).join(creator, McpKey.created_by == creator.id)


async def list_keys(db: AsyncSession) -> list[McpKeyDTO]:
    return [_dto(*row) for row in (await db.execute(_select_keys().order_by(McpKey.created_at.desc()))).all()]


async def create_key(db: AsyncSession, creator: Principal, payload: McpKeyInput) -> CreatedMcpKey:
    agent = await _service_principal(db, AGENT_PREFIX + payload.name)
    secret = KEY_PREFIX + generate_token()
    key = McpKey(principal_id=agent.id, key_hash=token_digest(secret), hint=secret[-4:], created_by=creator.id, expires_at=datetime.now(UTC) + timedelta(days=payload.expiresInDays))
    db.add(key)
    await db.flush()
    return CreatedMcpKey(key=_dto(key, agent, creator), secret=secret)


async def revoke_key(db: AsyncSession, key_id: UUID) -> McpKeyDTO:
    row = (await db.execute(_select_keys().where(McpKey.id == key_id))).first()
    if row is None:
        raise AppError('NOT_FOUND')
    key, agent, creator = row
    key.revoked_at = key.revoked_at or datetime.now(UTC)
    return _dto(key, agent, creator)
