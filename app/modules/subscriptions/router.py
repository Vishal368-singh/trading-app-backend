from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.subscriptions.models import SubscriptionPlan, UserSubscription
from app.modules.subscriptions.schemas import Segment, SubscriptionPlanResponse, UserSubscriptionResponse
from app.modules.users.models import User

router = APIRouter(prefix="/subscriptions", tags=["Subscriptions"])


@router.get("/plans", response_model=list[SubscriptionPlanResponse])
async def list_plans(
    segment: Segment | None = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(SubscriptionPlan).where(SubscriptionPlan.is_active.is_(True))
    if segment:
        stmt = stmt.where(SubscriptionPlan.segment == segment)
    stmt = stmt.order_by(SubscriptionPlan.segment, SubscriptionPlan.duration_days)
    return (await db.execute(stmt)).scalars().all()


@router.get("/me", response_model=list[UserSubscriptionResponse])
async def my_subscriptions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(UserSubscription)
        .options(selectinload(UserSubscription.plan))
        .where(UserSubscription.user_id == current_user.id)
        .order_by(UserSubscription.created_at.desc())
    )
    return (await db.execute(stmt)).scalars().all()
