"""Admin: review queue, approve / reject, edit, add calls manually, exit, backfill."""
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.admin_schemas import (
    CallCreate, CallUpdate, ExitBody, RejectBody,
)
from app.modules.ra.engine.angel_client import AngelOneError
from app.modules.ra.engine.logging_setup import log_inserts
from app.modules.ra.engine.scheduler import get_engine
from app.modules.ra.instruments.call_models import Call
from app.modules.ra.instruments.call_schemas import (
    AdminCallListResponse, AdminCallResponse,
)
from app.modules.ra.instruments.call_service import (
    CallService, CallStateError, CallValidationError, to_response, validate_levels,
)
from app.modules.ra.instruments.models import Instrument
from app.modules.ra.instruments.schemas import InstrumentResponse

log = logging.getLogger(__name__)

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


# ---------------- add a call by hand ----------------
@router.post("/calls", response_model=AdminCallResponse, status_code=201)
async def create_call(body: CallCreate, reviewer: str = Depends(require_admin),
                      db: AsyncSession = Depends(get_db)):
    ids = [leg.instrument_id for leg in body.legs]
    found = (await db.execute(select(Instrument).where(Instrument.id.in_(ids)))).scalars().all()
    by_id = {row.id: row for row in found}

    for leg in body.legs:
        ins = by_id.get(leg.instrument_id)
        if ins is None:
            raise HTTPException(422, f"Instrument {leg.instrument_id} not found.")
        if ins.segment != body.segment:
            raise HTTPException(422, f"{ins.trading_symbol} belongs to {ins.segment}, not {body.segment}.")

    # entry prices left empty are filled from the live Angel One price
    missing = [leg for leg in body.legs if leg.entry_price is None]
    live_prices: dict = {}
    if missing:
        wanted: dict[str, list[str]] = {}
        for leg in missing:
            ins = by_id[leg.instrument_id]
            wanted.setdefault(ins.exchange, []).append(ins.provider_token)
        try:
            live_prices = await get_engine().client.ltp(wanted)
        except AngelOneError as exc:
            raise HTTPException(422, f"entry_price not given and live price unavailable: {exc}")

    now = datetime.now(timezone.utc)
    legs = []
    for leg in body.legs:
        ins = by_id[leg.instrument_id]
        entry = leg.entry_price
        if entry is None:
            price = live_prices.get((ins.exchange, ins.provider_token))
            if not price:
                raise HTTPException(422, f"No live price for {ins.trading_symbol}; send entry_price.")
            entry = Decimal(str(round(price, 2)))

        if body.status == "live" and (leg.target_price is None or leg.stop_loss is None):
            raise HTTPException(422, "Live calls need target_price and stop_loss on every leg.")
        if body.status == "exited" and leg.exit_price is None:
            raise HTTPException(422, "Exited calls need exit_price on every leg.")
        if len(body.legs) == 1:
            problem = validate_levels(leg.action, entry, leg.target_price, leg.stop_loss)
            if problem:
                raise HTTPException(422, problem)

        legs.append({
            "instrument_id": leg.instrument_id, "action": leg.action, "lots": leg.lots,
            "entry_price": entry, "target_price": leg.target_price, "stop_loss": leg.stop_loss,
            "current_price": entry if body.status == "live" else None,
            "exit_price": leg.exit_price,
        })

    if body.status == "exited" and body.recommended_at is None:
        raise HTTPException(422, "Exited calls need recommended_at.")

    svc = CallService(db)
    try:
        call = await svc.create_call(
            legs=legs,
            segment=body.segment, strategy=body.strategy, sentiment=body.sentiment,
            symbol=body.symbol, logo_url=body.logo_url, time_horizon=body.time_horizon,
            rationale=body.rationale, status=body.status, source="admin",
            recommended_at=body.recommended_at or now,
            exited_at=(body.exited_at or now) if body.status == "exited" else None,
            price_updated_at=now if body.status == "live" else None,
            approval_status="approved" if body.publish else "pending",
            approved_at=now if body.publish else None,
            reviewed_by=reviewer if body.publish else None,
        )
    except Exception:
        log.exception("DB insert failed for admin call %s", body.symbol)
        raise
    log_inserts("admin", 1, len(legs))
    call_id = call.id
    if body.status == "exited":
        return _admin(await svc.finalize_exited(call_id))
    return _admin(await svc.load(call_id))


# ---------------- find instruments for the call form ----------------
@router.get("/instruments/search", response_model=list[InstrumentResponse])
async def search_instruments(
    q: str | None = Query(None, description="part of the trading symbol"),
    segment: Literal["EQUITY", "FO", "COMMODITY"] | None = None,
    instrument_type: str | None = None,
    underlying_symbol: str | None = None,
    expiry_date: date | None = None,
    option_type: Literal["CE", "PE"] | None = None,
    limit: int = Query(25, ge=1, le=100),
    _: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    filters = [Instrument.provider == "angel_one", Instrument.is_active.is_(True)]
    if q:
        filters.append(Instrument.trading_symbol.ilike(f"%{q}%"))
    if segment:
        filters.append(Instrument.segment == segment)
    if instrument_type:
        filters.append(Instrument.instrument_type == instrument_type.upper())
    if underlying_symbol:
        filters.append(Instrument.underlying_symbol.ilike(underlying_symbol))
    if expiry_date:
        filters.append(Instrument.expiry_date == expiry_date)
    if option_type:
        filters.append(Instrument.option_type == option_type)
    stmt = (
        select(Instrument).where(*filters)
        .order_by(Instrument.expiry_date.asc().nulls_last(), Instrument.strike_price.asc().nulls_last(),
                  Instrument.trading_symbol.asc())
        .limit(limit)
    )
    return (await db.execute(stmt)).scalars().all()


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