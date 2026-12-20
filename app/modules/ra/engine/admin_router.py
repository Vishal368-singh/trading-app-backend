"""Admin: review, approve/reject, edit, exit, and backfill RA calls."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.admin_schemas import (
    CallUpdate, ExitBody, RejectBody,
)
from app.modules.ra.engine.service import get_engine
from app.modules.ra.instruments.call_models import Call
from app.modules.ra.instruments.call_schemas import (
    AdminCallListResponse, AdminCallResponse,
)
from app.modules.ra.instruments.call_service import (
    CallService, CallStateError, CallValidationError, to_response,
)

router = APIRouter(prefix="/ra/admin", tags=["RA Admin"])


def _admin(call: Call | None) -> dict:
    if call is None:
        raise HTTPException(404, "Call not found.")
    return to_response(call, admin=True)


async def _guard(coro):
    try:
        return await coro
    except CallStateError as exc:
        raise HTTPException(409, str(exc))
    except CallValidationError as exc:
        raise HTTPException(422, str(exc))


# ---------------- review queue ----------------
@router.get("/calls", response_model=AdminCallListResponse)
async def list_calls(
    approval_status: Literal["pending", "approved", "rejected"] | None = "pending",
    segment: Literal["EQUITY", "FO", "COMMODITY"] | None = None,
    status: Literal["live", "exited"] | None = None,
    source: Literal["engine", "admin", "backfill"] | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    _: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Default view is the pending queue. approval_status is required for the all-calls view: pass each value."""
    result = await CallService(db).get_calls(
        segment=segment, page=page, page_size=page_size, status=status,
        approval_status=approval_status or "pending", source=source,
        include_admin_fields=True,
    )
    return {"success": True, **result}


@router.get("/calls/{call_id}", response_model=AdminCallResponse)
async def get_call(call_id: UUID, _: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    return _admin(await CallService(db).load(call_id))


# ---------------- approve / reject / edit / exit ----------------
@router.post("/calls/{call_id}/approve", response_model=AdminCallResponse)
async def approve(call_id: UUID, reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    return _admin(await _guard(CallService(db).approve_call(call_id, reviewer)))


@router.post("/calls/{call_id}/reject", response_model=AdminCallResponse)
async def reject(call_id: UUID, body: RejectBody | None = None,
                 reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    reason = body.reason if body else None
    return _admin(await _guard(CallService(db).reject_call(call_id, reviewer, reason)))


@router.patch("/calls/{call_id}", response_model=AdminCallResponse)
async def edit(call_id: UUID, body: CallUpdate,
               reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    legs = data.pop("legs", None)
    return _admin(await _guard(CallService(db).update_call(call_id, data, legs, reviewer)))


@router.post("/calls/{call_id}/exit", response_model=AdminCallResponse)
async def exit_now(call_id: UUID, body: ExitBody | None = None,
                   reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    prices = body.exit_prices if body else None
    return _admin(await _guard(CallService(db).exit_call(call_id, prices, reviewer=reviewer)))


# ---------------- historical backfill ----------------
@router.post("/backfill")
async def start_backfill(
    days: int = Query(90, ge=10, le=180),
    segment: Literal["EQUITY", "FO", "COMMODITY"] | None = None,
    dry_run: bool = Query(True, description="true = only report what would be created"),
    _: str = Depends(require_admin),
):
    """Runs in the background (a few minutes). Poll GET /ra/admin/backfill/status."""
    if not await get_engine().start_backfill(days, segment, dry_run):
        raise HTTPException(409, "A backfill is already running.")
    return {"started": True, "days": days, "segment": segment, "dry_run": dry_run}


@router.get("/backfill/status")
async def backfill_status(_: str = Depends(require_admin)):
    return get_engine().last.get("backfill") or {"state": "never_run"}
