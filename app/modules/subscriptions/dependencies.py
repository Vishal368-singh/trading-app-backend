from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_optional_current_user
from app.db.session import get_db
from app.modules.subscriptions.service import has_active_subscription


def require_segment_access(segment: str):
    async def check_access(
        current_user=Depends(get_optional_current_user),
        db: AsyncSession = Depends(get_db),
    ):
        if not settings.SUBSCRIPTIONS_ENFORCED:
            return True
        if current_user is None:
            return False
        return await has_active_subscription(db, current_user.id, segment)

    return check_access
