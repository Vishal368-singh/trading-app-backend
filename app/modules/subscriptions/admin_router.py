from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.session import get_db
from app.modules.ra.engine.admin_auth import require_admin
from app.modules.subscriptions.models import SubscriptionPlan, UserSubscription
from app.modules.subscriptions.schemas import (
    Segment, SubscriptionGrantRequest, SubscriptionPlanResponse,
    SubscriptionPlanUpdate, SubscriptionStatusUpdate, UserSubscriptionResponse,
)
from app.modules.users.models import User
from app.modules.alerts.schemas import AlertEmit
from app.modules.alerts.service import emit_alert

router = APIRouter(prefix="/ra/admin", tags=["RA Subscription Admin"], dependencies=[Depends(require_admin)])


def _subscription_query():
    return select(UserSubscription).options(selectinload(UserSubscription.plan))


@router.get("/subscription-plans", response_model=list[SubscriptionPlanResponse])
async def list_plans(db: AsyncSession = Depends(get_db)):
    stmt = select(SubscriptionPlan).order_by(SubscriptionPlan.segment, SubscriptionPlan.duration_days)
    return (await db.execute(stmt)).scalars().all()


@router.patch("/subscription-plans/{plan_id}", response_model=SubscriptionPlanResponse)
async def update_plan(
    plan_id: UUID,
    body: SubscriptionPlanUpdate,
    db: AsyncSession = Depends(get_db),
):
    plan = await db.get(SubscriptionPlan, plan_id)
    if plan is None:
        raise HTTPException(404, "Subscription plan not found.")
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(plan, key, value)
    if plan.is_active and plan.price is None:
        raise HTTPException(422, "Set the plan price before activating it.")
    if plan.list_price is not None and plan.price is not None and plan.price > plan.list_price:
        raise HTTPException(422, "The plan price cannot exceed its list price.")
    await db.commit()
    await db.refresh(plan)
    return plan


@router.get("/subscriptions", response_model=list[UserSubscriptionResponse])
async def list_user_subscriptions(
    user_id: UUID | None = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = _subscription_query().order_by(UserSubscription.created_at.desc())
    if user_id:
        stmt = stmt.where(UserSubscription.user_id == user_id)
    return (await db.execute(stmt)).scalars().all()


@router.post("/subscriptions", response_model=UserSubscriptionResponse, status_code=201)
async def grant_subscription(
    body: SubscriptionGrantRequest,
    db: AsyncSession = Depends(get_db),
):
    user = await db.get(User, body.user_id)
    if user is None:
        raise HTTPException(404, "User not found.")
    plan = await db.get(SubscriptionPlan, body.plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(422, "Choose an active subscription plan.")

    starts_at = body.starts_at or datetime.now(timezone.utc)
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)
    expires_at = starts_at + timedelta(days=plan.duration_days)
    overlap = await db.execute(
        select(UserSubscription.id)
        .join(SubscriptionPlan, UserSubscription.plan_id == SubscriptionPlan.id)
        .where(
            UserSubscription.user_id == body.user_id,
            SubscriptionPlan.segment == plan.segment,
            UserSubscription.status.in_(("pending", "active")),
            UserSubscription.starts_at < expires_at,
            UserSubscription.expires_at > starts_at,
        )
        .limit(1)
    )
    if overlap.first():
        raise HTTPException(409, f"User already has an overlapping {plan.segment} subscription.")

    subscription = UserSubscription(
        user_id=body.user_id,
        plan_id=plan.id,
        source="manual",
        payment_reference=body.payment_reference,
        starts_at=starts_at,
        expires_at=expires_at,
    )
    db.add(subscription)
    await db.commit()
    result = await db.execute(
        _subscription_query().where(UserSubscription.id == subscription.id)
    )
    subscription = result.scalar_one()
    await emit_alert(db, subscription.user_id, AlertEmit(
        kind="subscription", title="Subscription granted",
        message=f"Your {subscription.plan.name} subscription for {subscription.plan.segment} is active.",
        dedupe_key=f"subscription:{subscription.id}:active",
        payload={"subscription_id": str(subscription.id), "plan_id": str(subscription.plan_id), "plan_name": subscription.plan.name, "segment": subscription.plan.segment, "status": "active", "expires_at": subscription.expires_at.isoformat()},
    ))
    return subscription


@router.patch("/subscriptions/{subscription_id}", response_model=UserSubscriptionResponse)
async def update_subscription_status(
    subscription_id: UUID,
    body: SubscriptionStatusUpdate,
    db: AsyncSession = Depends(get_db),
):
    subscription = await db.get(UserSubscription, subscription_id)
    if subscription is None:
        raise HTTPException(404, "Subscription not found.")
    previous_status = subscription.status
    subscription.status = body.status
    await db.commit()
    result = await db.execute(
        _subscription_query().where(UserSubscription.id == subscription_id)
    )
    subscription = result.scalar_one()
    if previous_status != subscription.status:
        await emit_alert(db, subscription.user_id, AlertEmit(
            kind="subscription", title="Subscription status updated",
            message=f"Your {subscription.plan.name} subscription for {subscription.plan.segment} is now {subscription.status}.",
            dedupe_key=f"subscription:{subscription.id}:{subscription.status}",
            payload={"subscription_id": str(subscription.id), "plan_id": str(subscription.plan_id), "plan_name": subscription.plan.name, "segment": subscription.plan.segment, "previous_status": previous_status, "status": subscription.status, "expires_at": subscription.expires_at.isoformat()},
        ))
    return subscription
