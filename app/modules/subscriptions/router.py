from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.subscriptions.models import SubscriptionPlan, UserSubscription
from app.core.config import settings
from app.modules.subscriptions.schemas import (
    Segment, SubscriptionCheckoutRequest, SubscriptionCheckoutResponse,
    SubscriptionPlanResponse, UserSubscriptionResponse,
)
from app.modules.users.models import User
from app.modules.alerts.schemas import AlertEmit
from app.modules.alerts.service import emit_alert

router = APIRouter(prefix="/subscriptions", tags=["Subscriptions"])


@router.post("/checkout", response_model=SubscriptionCheckoutResponse, status_code=201)
async def checkout(
    body: SubscriptionCheckoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start a subscription checkout. Development mode activates without payment."""
    mode = settings.SUBSCRIPTION_PAYMENT_MODE.strip().lower()
    if mode not in {"development_auto", "provider"}:
        raise HTTPException(503, "Subscription payment mode is not configured.")
    plan = await db.get(SubscriptionPlan, body.plan_id)
    if plan is None or not plan.is_active or plan.price is None:
        raise HTTPException(422, "Choose an active, priced subscription plan.")

    starts_at = datetime.now(timezone.utc)
    expires_at = starts_at + timedelta(days=plan.duration_days)
    overlap = await db.execute(
        select(UserSubscription.id)
        .join(SubscriptionPlan, UserSubscription.plan_id == SubscriptionPlan.id)
        .where(
            UserSubscription.user_id == current_user.id,
            SubscriptionPlan.segment == plan.segment,
            UserSubscription.status.in_(("pending", "active")),
            UserSubscription.starts_at < expires_at,
            UserSubscription.expires_at > starts_at,
        )
        .limit(1)
    )
    if overlap.first():
        raise HTTPException(409, f"You already have a pending or active {plan.segment} subscription.")

    development = mode == "development_auto"
    subscription = UserSubscription(
        user_id=current_user.id,
        plan_id=plan.id,
        status="active" if development else "pending",
        source="development" if development else "payment_gateway",
        payment_reference=f"dev-{uuid4()}" if development else f"pending-{uuid4()}",
        starts_at=starts_at,
        expires_at=expires_at,
    )
    db.add(subscription)
    await db.commit()
    result = await db.execute(
        select(UserSubscription)
        .options(selectinload(UserSubscription.plan))
        .where(UserSubscription.id == subscription.id)
    )
    subscription = result.scalar_one()
    await emit_alert(db, current_user.id, AlertEmit(
        kind="subscription",
        title="Subscription activated" if subscription.status == "active" else "Subscription checkout started",
        message=f"Your {plan.name} subscription for {plan.segment} is {subscription.status}.",
        dedupe_key=f"subscription:{subscription.id}:{subscription.status}",
        payload={"subscription_id": str(subscription.id), "plan_id": str(plan.id), "plan_name": plan.name, "segment": plan.segment, "status": subscription.status, "expires_at": subscription.expires_at.isoformat()},
    ))
    return SubscriptionCheckoutResponse(
        subscription=subscription,
        payment_mode=mode,
        message=(
            "Development checkout: payment was bypassed and the subscription is active."
            if development else
            "Payment is pending. Configure a payment provider and verified webhook to complete checkout."
        ),
    )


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
