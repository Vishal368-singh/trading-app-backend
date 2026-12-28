from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.paper_trading.schemas import PaperCancelResponse, PaperOrderCreate, PaperResetRequest
from app.modules.paper_trading.service import (
    account_summary, cancel_order, create_order, list_audit_events,
    list_fills, list_orders, list_positions, refresh_market, reset_account,
)
from app.modules.users.models import User

router = APIRouter(prefix="/paper-trading", tags=["Paper Trading"])


@router.get("/account")
async def paper_account(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await account_summary(db, user.id)


@router.post("/orders", status_code=status.HTTP_201_CREATED)
async def submit_paper_order(
    body: PaperOrderCreate,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await create_order(db, user.id, body)


@router.get("/orders")
async def paper_orders(
    order_status: Literal["PENDING", "FILLED", "CANCELLED", "REJECTED"] | None = Query(None, alias="status"),
    limit: int = Query(100, ge=1, le=200),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return {"data": await list_orders(db, user.id, order_status, limit)}


@router.post("/orders/{order_id}/cancel", response_model=PaperCancelResponse)
async def cancel_paper_order(
    order_id: UUID,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await cancel_order(db, user.id, order_id)


@router.get("/positions")
async def paper_positions(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return {"data": await list_positions(db, user.id)}


@router.get("/fills")
async def paper_fills(
    limit: int = Query(100, ge=1, le=200),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return {"data": await list_fills(db, user.id, limit)}


@router.get("/audit")
async def paper_audit(
    limit: int = Query(100, ge=1, le=200),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return {"data": await list_audit_events(db, user.id, limit)}


@router.post("/refresh")
async def refresh_paper_market(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    """Refresh quotes and simulate pending limits/stop-loss/target fills."""
    return await refresh_market(db, user.id)


@router.post("/reset")
async def reset_paper_account(
    body: PaperResetRequest,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return await reset_account(db, user.id)
