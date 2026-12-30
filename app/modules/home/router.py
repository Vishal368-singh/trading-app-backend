from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.ra.instruments.call_service import CallService
from app.modules.ra.instruments.call_models import Call
from app.modules.subscriptions.service import has_active_subscription
from app.modules.users.models import User
from app.modules.watchlists.service import list_user_watchlists

router = APIRouter(prefix="/home", tags=["Home"])

SEGMENTS = ("EQUITY", "FO", "COMMODITY")


async def _ra_updates(db: AsyncSession, *, after: datetime | None = None, limit: int = 20):
    query = select(Call).where(
        Call.approval_status == "approved",
        Call.recommended_at.is_not(None),
    )
    if after is not None:
        query = query.where(Call.recommended_at > after)
    rows = (await db.scalars(
        query.order_by(Call.recommended_at.desc(), Call.id)
        .limit(limit)
    )).all()
    # This is a publication/update notification feed. Recommendation details stay
    # behind the existing segment subscription gate.
    return [
        {
            "id": str(call.id),
            "type": "ra_call_published",
            "segment": call.segment,
            "published_at": call.recommended_at,
            "message": f"A new {call.segment} RA call is available.",
            "details_require_subscription": True,
        }
        for call in rows
    ]


@router.get("/ra-updates")
async def get_ra_updates(
    after: datetime | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent RA call publication notices for signed-in users of any tier."""
    return {"data": await _ra_updates(db, after=after, limit=limit)}


@router.get("")
async def get_home(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return a compact, authenticated snapshot for the mobile home screen."""
    subscriptions = {}
    calls_by_segment = {}
    service = CallService(db)

    for segment in SEGMENTS:
        subscription_active = await has_active_subscription(
            db, current_user.id, segment
        )
        can_view_live = not settings.SUBSCRIPTIONS_ENFORCED or subscription_active
        subscriptions[segment.lower()] = {"active": subscription_active}
        result = await service.get_calls(
            segment=segment,
            page=1,
            page_size=3,
            include_live=can_view_live,
        )
        calls_by_segment[segment.lower()] = {
            "total": result["total"],
            "items": result["data"],
        }

    preferences = current_user.preferences
    watchlists = await list_user_watchlists(db, current_user.id)
    return {
        "user": {
            "id": str(current_user.id),
            "full_name": current_user.full_name,
            "profile_image": current_user.profile_image,
        },
        "preferences": {
            "market": preferences.market if preferences else "NSE",
            "currency": preferences.currency if preferences else "INR",
            "timezone": preferences.timezone if preferences else "Asia/Kolkata",
            "watchlists": preferences.watchlists if preferences else [],
        },
        "watchlists": [
            {"id": row["id"], "name": row["name"], "item_count": row["item_count"]}
            for row in watchlists
        ],
        "subscriptions": subscriptions,
        "calls": calls_by_segment,
        "ra_updates": await _ra_updates(db, limit=10),
    }
