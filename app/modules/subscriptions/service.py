from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subscriptions.models import SubscriptionPlan, UserSubscription


async def has_active_subscription(db: AsyncSession, user_id, segment: str) -> bool:
    now = datetime.now(timezone.utc)
    result = await db.execute(
        select(UserSubscription.id)
        .join(SubscriptionPlan, UserSubscription.plan_id == SubscriptionPlan.id)
        .where(
            UserSubscription.user_id == user_id,
            SubscriptionPlan.segment == segment,
            UserSubscription.status == "active",
            UserSubscription.starts_at <= now,
            UserSubscription.expires_at > now,
        )
        .limit(1)
    )
    return result.first() is not None
