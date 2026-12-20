"""Manual controls for the engine. Admin key required."""
from fastapi import APIRouter, Depends

from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.config import get_angel_settings, get_engine_settings
from app.modules.ra.engine.service import get_engine

router = APIRouter(
    prefix="/ra/engine", tags=["RA Engine"], dependencies=[Depends(require_admin)]
)


@router.get("/status")
async def status():
    engine = get_engine()
    return {
        "angel_configured": get_angel_settings().configured,
        "loops_running": False,
        "settings": get_engine_settings().model_dump(exclude={"admin_api_key"}),
        "last": engine.last,
    }
