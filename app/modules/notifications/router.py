from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.alerts.models import AlertDelivery, AlertEvent
from app.modules.ra.instruments.call_models import Call
from app.modules.users.models import User

router = APIRouter(prefix="/notifications", tags=["S18 Notifications"])


@router.get("/feed")
async def notification_feed(
    after: datetime | None = Query(
        None, description="Return items newer than this UTC timestamp"
    ),
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Unified feed for subscription, paper, alert, scanner, strategy and RA updates."""
    event_query = select(AlertEvent).where(AlertEvent.user_id == user.id)
    call_query = select(Call).where(
        Call.approval_status == "approved", Call.recommended_at.is_not(None)
    )
    if after is not None:
        if after.tzinfo is None:
            from datetime import timezone

            after = after.replace(tzinfo=timezone.utc)
        event_query = event_query.where(AlertEvent.created_at > after)
        call_query = call_query.where(Call.recommended_at > after)
    events = (
        await db.scalars(
            event_query.order_by(AlertEvent.created_at.desc()).limit(limit)
        )
    ).all()
    calls = (
        await db.scalars(
            call_query.order_by(Call.recommended_at.desc(), Call.id).limit(limit)
        )
    ).all()

    items = []
    for event in events:
        deliveries = (
            await db.scalars(
                select(AlertDelivery).where(AlertDelivery.event_id == event.id)
            )
        ).all()
        items.append(
            {
                "id": str(event.id),
                "type": event.kind,
                "title": event.title,
                "message": event.message,
                "payload": event.payload,
                "created_at": event.created_at,
                "read": event.read_at is not None,
                "read_at": event.read_at,
                "deliveries": [
                    {"channel": d.channel, "status": d.status, "detail": d.detail}
                    for d in deliveries
                ],
            }
        )
    for call in calls:
        items.append(
            {
                "id": f"ra:{call.id}",
                "type": "ra_call_published",
                "title": "New RA call available",
                "message": f"A new {call.segment} RA call is available.",
                "payload": {
                    "call_id": str(call.id),
                    "segment": call.segment,
                    "details_require_subscription": True,
                },
                "created_at": call.recommended_at,
                "read": None,
                "read_at": None,
                "deliveries": [],
            }
        )
    items.sort(key=lambda item: item["created_at"], reverse=True)
    return {
        "data": items[:limit],
        "next_after": max((item["created_at"] for item in items[:limit]), default=None),
        "time_critical_delivery_guaranteed": False,
    }


@router.post("/{event_id}/read")
async def mark_notification_read(
    event_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    event = await db.scalar(
        select(AlertEvent).where(
            AlertEvent.id == event_id, AlertEvent.user_id == user.id
        )
    )
    if event is None:
        raise HTTPException(404, "Notification not found")
    event.read_at = datetime.now(timezone.utc)
    await db.commit()
    return {"id": str(event.id), "read": True, "read_at": event.read_at}
