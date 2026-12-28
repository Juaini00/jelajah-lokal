from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import DbSession, require_admin, require_csrf
from app.models import Principal
from app.schemas import CreatedMcpKey, Data, McpKeyDTO, McpKeyInput
from app.services import mcp_keys

router = APIRouter(prefix='/api/admin/mcp-keys', dependencies=[Depends(require_csrf), Depends(require_admin)])


@router.get('', response_model=Data[list[McpKeyDTO]])
async def list_keys(db: AsyncSession = DbSession):
    return Data(data=await mcp_keys.list_keys(db))


@router.post('', response_model=Data[CreatedMcpKey], status_code=201)
async def create_key(payload: McpKeyInput, db: AsyncSession = DbSession, principal: Principal = Depends(require_csrf)):
    return Data(data=await mcp_keys.create_key(db, principal, payload))


@router.post('/{key_id}/revoke', response_model=Data[McpKeyDTO])
async def revoke_key(key_id: UUID, db: AsyncSession = DbSession):
    return Data(data=await mcp_keys.revoke_key(db, key_id))
