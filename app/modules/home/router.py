from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.ra.instruments.call_service import CallService
from app.modules.subscriptions.service import has_active_subscription
from app.modules.users.models import User
from app.modules.watchlists.service import list_user_watchlists

router = APIRouter(prefix="/home", tags=["Home"])

SEGMENTS = ("EQUITY", "FO", "COMMODITY")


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
    }
