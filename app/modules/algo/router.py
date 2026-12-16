from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.algo.models import Algo, AlgoRun
from app.modules.algo.schemas import AlgoCreate, AlgoListResponse, AlgoResponse, AlgoRunResponse, AlgoUpdate
from app.modules.algo.service import AlgoService
from app.modules.ra.instruments.call_schemas import CallListResponse
from app.modules.ra.instruments.call_service import CallService
from app.modules.users.models import User

router = APIRouter(prefix="/algos", tags=["Algo"])


@router.post("", response_model=AlgoResponse, status_code=status.HTTP_201_CREATED)
async def create_algo(body: AlgoCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = AlgoService(db)
    await service.validate_scanner(body.scanner_id, user.id)
    row = Algo(owner_id=user.id, name=body.name.strip(), description=body.description,
               scanner_id=body.scanner_id, config=body.config.model_dump())
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.get("", response_model=AlgoListResponse)
async def list_algos(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"success": True, **await AlgoService(db).list(user.id, page, page_size)}


@router.get("/{algo_id}", response_model=AlgoResponse)
async def get_algo(algo_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await AlgoService(db).get(algo_id, user.id)


@router.patch("/{algo_id}", response_model=AlgoResponse)
async def update_algo(algo_id: UUID, body: AlgoUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = AlgoService(db)
    row = await service.get(algo_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed algos cannot be edited")
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is not None:
        changes["name"] = changes["name"].strip()
    if changes.get("scanner_id") is not None:
        await service.validate_scanner(changes["scanner_id"], user.id)
    if changes.get("config") is not None:
        changes["config"] = body.config.model_dump()
    for key, value in changes.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/{algo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_algo(algo_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await AlgoService(db).get(algo_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed algos cannot be deleted")
    await db.delete(row)
    await db.commit()


@router.post("/{algo_id}/activate", response_model=AlgoResponse)
async def activate_algo(algo_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = AlgoService(db)
    row = await service.get(algo_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed algos cannot be activated manually")
    await service.validate_scanner(row.scanner_id, user.id)
    row.is_active = True
    await db.commit()
    await db.refresh(row)
    return row


@router.post("/{algo_id}/pause", response_model=AlgoResponse)
async def pause_algo(algo_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await AlgoService(db).get(algo_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed algos cannot be paused")
    row.is_active = False
    await db.commit()
    await db.refresh(row)
    return row


@router.post("/{algo_id}/run", response_model=AlgoRunResponse)
async def run_algo(algo_id: UUID, limit: int = Query(200, ge=1, le=1000), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = AlgoService(db)
    row = await service.get(algo_id, user.id)
    if not row.is_active:
        raise HTTPException(409, "Algo is paused")
    return await service.run(row, limit)


@router.get("/{algo_id}/runs", response_model=list[AlgoRunResponse])
async def list_algo_runs(algo_id: UUID, limit: int = Query(20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await AlgoService(db).get(algo_id, user.id)
    rows = (await db.scalars(select(AlgoRun).where(AlgoRun.algo_id == algo_id).order_by(AlgoRun.created_at.desc()).limit(limit))).all()
    return rows


@router.get("/{algo_id}/calls", response_model=CallListResponse)
async def list_algo_calls(
    algo_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    call_status: Literal["live", "exited"] | None = Query(None, alias="status"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await AlgoService(db).get(algo_id, user.id)
    result = await CallService(db).get_calls(
        page=page,
        page_size=page_size,
        status=call_status,
        source="algo",
        rationale_any=[f"[algo:{algo_id}]"],
    )
    return {"success": True, **result}
