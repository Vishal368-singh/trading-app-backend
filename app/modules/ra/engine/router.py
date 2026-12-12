"""Manual controls for the engine. Admin key required."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.angel_client import AngelOneError
from app.modules.ra.engine.config import get_angel_settings, get_engine_settings
from app.modules.ra.engine.scheduler import get_engine

router = APIRouter(
    prefix="/ra/engine", tags=["RA Engine"], dependencies=[Depends(require_admin)]
)


@router.get("/status")
async def status():
    engine = get_engine()
    return {
        "angel_configured": get_angel_settings().configured,
        "loops_running": bool(engine._tasks),
        "settings": get_engine_settings().model_dump(exclude={"admin_api_key"}),
        "last": engine.last,
    }


@router.post("/run-signals")
async def run_signals(
    segment: Literal["EQUITY", "FO", "COMMODITY"] | None = None,
    force: bool = False,
):
    """force=true ignores market hours / fresh-candle checks (for testing)."""
    try:
        return await get_engine().run_signals(segment=segment, force=force)
    except AngelOneError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/refresh-prices")
async def refresh_prices():
    try:
        return await get_engine().run_prices()
    except AngelOneError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
