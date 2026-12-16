from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.users.models import User
from app.modules.scanner.models import Scanner, ScannerRun
from app.modules.scanner.schemas import ScannerCreate, ScannerListResponse, ScannerResponse, ScannerRunResponse, ScannerUpdate
from app.modules.scanner.service import ScannerService
from app.modules.algo.models import Algo
from app.modules.ra.instruments.call_schemas import CallListResponse
from app.modules.ra.instruments.call_service import CallService

router = APIRouter(prefix="/scanners", tags=["Scanner"])


@router.post("", response_model=ScannerResponse, status_code=status.HTTP_201_CREATED)
async def create_scanner(body: ScannerCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    scanner = ScannerService(db)
    row = Scanner(
        owner_id=user.id, name=body.name.strip(), description=body.description,
        criteria=body.criteria.model_dump(mode="json", exclude_none=True),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.get("", response_model=ScannerListResponse)
async def list_scanners(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"success": True, **await ScannerService(db).list(user.id, page, page_size)}


@router.get("/{scanner_id}", response_model=ScannerResponse)
async def get_scanner(scanner_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ScannerService(db).get(scanner_id, user.id)


@router.patch("/{scanner_id}", response_model=ScannerResponse)
async def update_scanner(scanner_id: UUID, body: ScannerUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    service = ScannerService(db)
    row = await service.get(scanner_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed scanners cannot be edited")
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()
    if "criteria" in changes and changes["criteria"] is not None:
        changes["criteria"] = body.criteria.model_dump(mode="json", exclude_none=True)
    for key, value in changes.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/{scanner_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_scanner(scanner_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await ScannerService(db).get(scanner_id, user.id)
    if row.is_system_managed:
        raise HTTPException(409, "System-managed scanners cannot be deleted")
    await db.delete(row)
    await db.commit()


@router.post("/{scanner_id}/run", response_model=ScannerRunResponse)
async def run_scanner(scanner_id: UUID, limit: int = Query(200, ge=1, le=1000), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    row = await ScannerService(db).get(scanner_id, user.id)
    if not row.is_active:
        raise HTTPException(409, "Scanner is inactive")
    return await ScannerService(db).run(row, limit)


@router.get("/{scanner_id}/runs", response_model=list[ScannerRunResponse])
async def list_scanner_runs(scanner_id: UUID, limit: int = Query(20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await ScannerService(db).get(scanner_id, user.id)
    rows = (await db.scalars(select(ScannerRun).where(ScannerRun.scanner_id == scanner_id).order_by(ScannerRun.created_at.desc()).limit(limit))).all()
    return rows


@router.get("/{scanner_id}/calls", response_model=CallListResponse)
async def list_scanner_calls(
    scanner_id: UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    call_status: Literal["live", "exited"] | None = Query(None, alias="status"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ScannerService(db).get(scanner_id, user.id)
    algo_ids = (await db.scalars(
        select(Algo.id).where(
            Algo.scanner_id == scanner_id,
            Algo.owner_id == user.id,
        )
    )).all()
    result = await CallService(db).get_calls(
        page=page,
        page_size=page_size,
        status=call_status,
        source="algo",
        rationale_any=[f"[algo:{algo_id}]" for algo_id in algo_ids],
    ) if algo_ids else {"total": 0, "page": page, "page_size": page_size, "data": []}
    return {"success": True, **result}
