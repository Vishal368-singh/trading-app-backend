from uuid import UUID
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.users.models import User
from app.modules.scanner.models import Scanner, ScannerRun
from app.modules.scanner.schemas import ScannerListResponse, ScannerResponse, ScannerRunResponse
from app.modules.scanner.service import ScannerService

router = APIRouter(prefix="/scanners", tags=["Scanner"])


@router.get("", response_model=ScannerListResponse)
async def list_scanners(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"success": True, **await ScannerService(db).list(user.id, page, page_size)}


@router.get("/{scanner_id}", response_model=ScannerResponse)
async def get_scanner(scanner_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ScannerService(db).get(scanner_id, user.id)


@router.get("/{scanner_id}/runs", response_model=list[ScannerRunResponse])
async def list_scanner_runs(scanner_id: UUID, limit: int = Query(20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await ScannerService(db).get(scanner_id, user.id)
    rows = (await db.scalars(select(ScannerRun).where(ScannerRun.scanner_id == scanner_id).order_by(ScannerRun.created_at.desc()).limit(limit))).all()
    return rows
