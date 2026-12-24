"""Admin: review, approve/reject, edit, exit, and backfill RA calls."""
import logging
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.admin_schemas import (
    CallUpdate, CreateRARequest, ExitBody, RejectBody,
)
from app.modules.ra.engine.service import get_engine
from app.modules.ra.instruments.call_models import Call
from app.modules.ra.instruments.models import Instrument
from app.modules.ra.instruments.call_schemas import (
    AdminCallListResponse, AdminCallResponse,
)
from app.modules.ra.instruments.call_service import (
    CallService, CallStateError, CallValidationError, to_response, validate_levels,
)
from app.modules.ra.engine.logging_setup import audit

router = APIRouter(prefix="/ra/admin", tags=["RA Admin"])
log = logging.getLogger(__name__)


async def _refresh_after_admin_call(call_id: UUID) -> None:
    """Refresh scanner snapshots and system algos without delaying the create response."""
    try:
        engine = get_engine()
        templates = await engine.ensure_system_research_templates()
        result = await engine.run_scanner_algo_cycle(
            run_scanners=True,
            run_algos=True,
            force_algos=True,
            force_scanners=True,
        )
        audit(
            "admin_call_scanner_algo_refresh",
            call_id=call_id,
            scanners_refreshed=result.get("scanners_refreshed", 0),
            algos_run=result.get("algos_run", 0),
            algos_failed=result.get("algos_failed", 0),
            errors=len(result.get("errors", [])),
            scanners_created=templates.get("scanners_created", 0),
            algos_created=templates.get("algos_created", 0),
        )
    except Exception:
        log.exception("Scanner/algo refresh after admin call failed: call_id=%s", call_id)


def _schedule_ra_refresh(background_tasks: BackgroundTasks, call: Call) -> None:
    """Refresh scanner snapshots and system algo signals after an RA change."""
    background_tasks.add_task(_refresh_after_admin_call, call.id)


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


@router.post("/create_ra", response_model=AdminCallResponse, status_code=201)
async def create_ra(
    body: CreateRARequest,
    background_tasks: BackgroundTasks,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Create a manual RA call. It enters the existing approval queue as pending."""
    instrument_ids = {leg.instrument_id for leg in body.legs}
    instruments = (await db.scalars(
        select(Instrument).where(Instrument.id.in_(instrument_ids), Instrument.is_active.is_(True))
    )).all()
    by_id = {instrument.id: instrument for instrument in instruments}
    if len(by_id) != len(instrument_ids):
        raise HTTPException(422, "Every leg must reference an active instrument.")
    if any(instrument.segment != body.segment for instrument in instruments):
        raise HTTPException(422, "All instruments must belong to the requested segment.")

    legs = []
    for leg in body.legs:
        problem = validate_levels(
            leg.action, leg.entry_price, leg.target_price, leg.stop_loss
        )
        if problem:
            raise HTTPException(422, problem)
        legs.append({**leg.model_dump(), "current_price": leg.entry_price})

    now = datetime.now(timezone.utc)
    service = CallService(db)
    call = await service.create_call(
        segment=body.segment,
        strategy=body.strategy,
        sentiment=body.sentiment,
        status="live",
        approval_status="pending",
        source="admin",
        symbol=body.symbol.strip().upper(),
        logo_url=body.logo_url,
        time_horizon=body.time_horizon,
        rationale=body.rationale,
        recommended_at=now,
        price_updated_at=now,
        legs=legs,
    )
    # Keep creator identity in the audit event; reviewed_by stays reserved for approval.
    audit("admin_call_submitted", call_id=call.id, by=admin)
    _schedule_ra_refresh(background_tasks, call)
    return _admin(await service.load(call.id))


@router.post("/scanner-algo/refresh")
async def refresh_scanners_and_algos(_: str = Depends(require_admin)):
    """Provision system scanners/algos, refresh them, and return the cycle status."""
    engine = get_engine()
    templates = await engine.ensure_system_research_templates()
    result = await engine.run_scanner_algo_cycle(
        run_scanners=True,
        run_algos=True,
        force_algos=True,
        force_scanners=True,
    )
    return {**result, "templates": templates}


@router.get("/scanner-algo/status")
async def scanner_algo_refresh_status(_: str = Depends(require_admin)):
    return get_engine().last.get("scanner_algo") or {"state": "never_run"}


@router.post("/instruments/refresh")
async def refresh_instrument_master(_: str = Depends(require_admin)):
    """Download and upsert the latest Angel One instrument catalog now."""
    engine = get_engine()
    try:
        result = await engine.run_instrument_sync()
    except Exception as exc:
        log.exception("Admin instrument master refresh failed")
        engine.last["instruments"] = {
            "at": datetime.now(timezone.utc).isoformat(), "error": str(exc),
        }
        raise HTTPException(502, "Instrument master refresh failed; check scheduler/API logs") from exc
    audit(
        "admin_instrument_master_refresh",
        saved_or_updated=result.get("saved_or_updated", 0),
        active_by_segment=result.get("active_by_segment", {}),
    )
    return result


@router.get("/instruments/status")
async def instrument_master_status(_: str = Depends(require_admin)):
    return get_engine().last.get("instruments") or {"state": "never_run"}


# ---------------- approve / reject / edit / exit ----------------
@router.post("/calls/{call_id}/approve", response_model=AdminCallResponse)
async def approve(call_id: UUID, background_tasks: BackgroundTasks,
                  reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    call = await _guard(CallService(db).approve_call(call_id, reviewer))
    if call is not None:
        _schedule_ra_refresh(background_tasks, call)
    return _admin(call)


@router.post("/calls/{call_id}/reject", response_model=AdminCallResponse)
async def reject(call_id: UUID, background_tasks: BackgroundTasks, body: RejectBody | None = None,
                 reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    reason = body.reason if body else None
    call = await _guard(CallService(db).reject_call(call_id, reviewer, reason))
    if call is not None:
        _schedule_ra_refresh(background_tasks, call)
    return _admin(call)


@router.patch("/calls/{call_id}", response_model=AdminCallResponse)
async def edit(call_id: UUID, body: CallUpdate, background_tasks: BackgroundTasks,
               reviewer: str = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    legs = data.pop("legs", None)
    call = await _guard(CallService(db).update_call(call_id, data, legs, reviewer))
    if call is not None:
        _schedule_ra_refresh(background_tasks, call)
    return _admin(call)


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
