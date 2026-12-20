from uuid import UUID
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.algo.models import Algo, AlgoRun
from app.modules.algo.schemas import AlgoListResponse, AlgoResponse, AlgoRunResponse
from app.modules.algo.service import AlgoService
from app.modules.users.models import User

router = APIRouter(prefix="/algos", tags=["Algo"])


@router.get("", response_model=AlgoListResponse)
async def list_algos(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"success": True, **await AlgoService(db).list(user.id, page, page_size)}


@router.get("/{algo_id}", response_model=AlgoResponse)
async def get_algo(algo_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await AlgoService(db).get(algo_id, user.id)


@router.get("/{algo_id}/runs", response_model=list[AlgoRunResponse])
async def list_algo_runs(algo_id: UUID, limit: int = Query(20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await AlgoService(db).get(algo_id, user.id)
    rows = (await db.scalars(select(AlgoRun).where(AlgoRun.algo_id == algo_id).order_by(AlgoRun.created_at.desc()).limit(limit))).all()
    return rows
