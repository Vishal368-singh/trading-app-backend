from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.ra.instruments.call_models import Call, CallLeg
from app.modules.ra.instruments.models import Instrument
from app.modules.ra.engine.logging_setup import audit
TWO_PLACES = Decimal("0.01")

EDITABLE_CALL_FIELDS = {
    "strategy", "sentiment", "symbol", "logo_url", "time_horizon", "rationale",
}


class CallStateError(Exception):
    """The call is not in a state that allows this action (HTTP 409)."""


class CallValidationError(Exception):
    """The supplied values are not valid (HTTP 422)."""


# ---------------------------------------------------------------
# P&L calculation (server side)
# ---------------------------------------------------------------
def _qty(leg: CallLeg) -> int:
    return leg.lots * leg.instrument.lot_size


def _leg_pnl(leg: CallLeg) -> Decimal:
    price = leg.exit_price if leg.exit_price is not None else leg.current_price
    if price is None:
        return Decimal(0)

    diff = (
        price - leg.entry_price
        if leg.action == "BUY"
        else leg.entry_price - price
    )
    return diff * _qty(leg)


def calculate_metrics(call: Call) -> tuple[Decimal | None, Decimal | None]:
    """
    pnl        = sum of every leg's P&L (BUY: price - entry, SELL: entry - price) x lots x lot_size
    return_pct = pnl / total entry value x 100
    Exited calls use exit_price, live calls use current_price.
    """
    if all(
        leg.exit_price is None and leg.current_price is None
        for leg in call.legs
    ):
        return None, None

    pnl = sum((_leg_pnl(leg) for leg in call.legs), Decimal(0))
    basis = sum((leg.entry_price * _qty(leg) for leg in call.legs), Decimal(0))

    return_pct = (pnl / basis * 100) if basis else None

    return (
        pnl.quantize(TWO_PLACES),
        return_pct.quantize(TWO_PLACES) if return_pct is not None else None,
    )


def levels_hit(leg: CallLeg) -> str | None:
    """'target_hit' / 'stop_loss_hit' from the leg's current price, else None."""
    cur, target, stop = leg.current_price, leg.target_price, leg.stop_loss
    if cur is None or target is None or stop is None:
        return None
    if leg.action == "BUY":
        if cur >= target:
            return "target_hit"
        if cur <= stop:
            return "stop_loss_hit"
    else:
        if cur <= target:
            return "target_hit"
        if cur >= stop:
            return "stop_loss_hit"
    return None


def validate_levels(action: str, entry, target, stop) -> str | None:
    """Returns an error message, or None when entry / target / stop make sense."""
    if entry is None or entry <= 0:
        return "entry price is required and must be positive"
    if action == "BUY":
        if target is not None and target <= entry:
            return "for a BUY the target must be above the entry price"
        if stop is not None and not (0 < stop < entry):
            return "for a BUY the stop loss must be below the entry price (and above 0)"
    else:
        if target is not None and not (0 < target < entry):
            return "for a SELL the target must be below the entry price (and above 0)"
        if stop is not None and stop <= entry:
            return "for a SELL the stop loss must be above the entry price"
    return None


def _f(value):
    return float(value) if value is not None else None


def _logo_from_legs(legs: list[CallLeg]) -> str | None:
    for leg in legs:
        value = getattr(leg.instrument, "logo_url", None)
        if isinstance(value, str) and value.startswith(("https://", "http://")):
            return value
    return None


def _local_call_logo(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    from app.modules.ra.instruments.logos import public_base_url

    if value.startswith("/static/logos/"):
        return f"{public_base_url()}{value}"
    if value.startswith(f"{public_base_url()}/static/logos/"):
        return value
    return None


def to_response(call: Call, admin: bool = False) -> dict:
    if call.status == "exited" and call.pnl is not None:
        pnl, return_pct = call.pnl, call.return_pct      # frozen at exit
    else:
        pnl, return_pct = calculate_metrics(call)        # live: calculate now

    legs = []
    for leg in call.legs:
        ins = leg.instrument
        legs.append({
            "instrument_id": leg.instrument_id,
            "instrument_type": ins.instrument_type,
            "action": leg.action,
            "expiry_date": ins.expiry_date,              # NULL for equity
            "strike_price": _f(ins.strike_price),        # NULL for futures / equity
            "option_type": ins.option_type,              # NULL for futures / equity
            "entry_price": _f(leg.entry_price),
            "target_price": _f(leg.target_price),
            "stop_loss": _f(leg.stop_loss),
            "current_price": _f(leg.current_price),
            "exit_price": _f(leg.exit_price),
        })

    data = {
        "id": call.id,
        "strategy": call.strategy,
        "sentiment": call.sentiment,
        "status": call.status,
        "symbol": call.symbol,
        "logo_url": _logo_from_legs(call.legs) or _local_call_logo(call.logo_url),
        "legs": legs,
        "pnl": _f(pnl),
        "return_pct": _f(return_pct),
        "time_horizon": call.time_horizon,
        "rationale": call.rationale,
        "price_updated_at": call.price_updated_at,
        "recommended_at": call.recommended_at,
        "exited_at": call.exited_at,
        "source": call.source,
    }
    if admin:
        data.update({
            "approval_status": call.approval_status,
            "approved_at": call.approved_at,
            "reviewed_by": call.reviewed_by,
            "rejection_reason": call.rejection_reason,
            "created_at": call.created_at,
        })
    return data


# ---------------------------------------------------------------
# Service
# ---------------------------------------------------------------
class CallService:

    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _eager():
        return selectinload(Call.legs).joinedload(CallLeg.instrument)

    async def load(self, call_id: UUID) -> Call | None:
        stmt = (
            select(Call)
            .where(Call.id == call_id)
            .options(self._eager())
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def get_calls(
        self,
        segment: str | None = None,
        page: int = 1,
        page_size: int = 50,
        status: str | None = None,
        instrument_types: list[str] | None = None,
        include_live: bool = True,
        approval_status: str | None = "approved",   # public calls default to approved only
        source: str | None = None,
        rationale_any: list[str] | None = None,
        include_admin_fields: bool = False,
    ) -> dict:

        filters = []
        if segment:
            filters.append(Call.segment == segment)
        if approval_status:
            filters.append(Call.approval_status == approval_status)
        if source:
            filters.append(Call.source == source)
        if rationale_any:
            filters.append(or_(*(Call.rationale.contains(value) for value in rationale_any)))
        if status:
            filters.append(Call.status == status)

        # Subscription hook: when include_live is False, live calls are hidden.
        if not include_live:
            filters.append(Call.status != "live")

        # Options / Futures tab: filter by the instrument type of the legs
        if instrument_types:
            filters.append(
                Call.legs.any(
                    CallLeg.instrument.has(
                        Instrument.instrument_type.in_(instrument_types)
                    )
                )
            )

        total = (
            await self.db.execute(select(func.count(Call.id)).where(*filters))
        ).scalar_one()

        rows = (
            await self.db.execute(
                select(Call)
                .where(*filters)
                .options(self._eager())
                .order_by(Call.recommended_at.desc(), Call.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "data": [to_response(call, admin=include_admin_fields) for call in rows],
        }

    # -----------------------------------------------------------
    # Create / review / edit / exit
    # -----------------------------------------------------------
    async def create_call(self, legs: list[dict], **fields) -> Call:
        """
        fields: segment, strategy, sentiment, status, symbol, recommended_at,
                optional: approval_status, source, logo_url, time_horizon,
                rationale, price_updated_at, exited_at, pnl, return_pct ...
        legs:   [{instrument_id, action, entry_price, target_price,
                  stop_loss, current_price, exit_price, lots}]
        """
        call = Call(**fields)
        for index, leg in enumerate(legs):
            call.legs.append(CallLeg(sort_order=index, **leg))

        self.db.add(call)
        await self.db.commit()

        if fields.get("source") != "backfill":      # backfill logs one summary line instead
            audit(
                "call_created",
                call_id=call.id, source=call.source, approval=call.approval_status,
                status=call.status, segment=call.segment, symbol=call.symbol,
                strategy=call.strategy, sentiment=call.sentiment,
                legs=[
                    {"instrument_id": leg.instrument_id, "action": leg.action, "lots": leg.lots,
                     "entry": leg.entry_price, "target": leg.target_price, "stop": leg.stop_loss}
                    for leg in call.legs
                ],
            )
        return call
        

    async def finalize_exited(self, call_id: UUID) -> Call | None:
        """Freezes pnl / return_pct on an exited call."""
        call = await self.load(call_id)
        if call is None:
            return None
        call.pnl, call.return_pct = calculate_metrics(call)
        await self.db.commit()
        return await self.load(call_id)

    async def approve_call(self, call_id: UUID, reviewer: str) -> Call | None:
        call = await self.load(call_id)
        if call is None:
            return None
        if call.approval_status != "pending":
            raise CallStateError(f"Call is already {call.approval_status}.")

        if call.status == "live" and len(call.legs) == 1:
            hit = levels_hit(call.legs[0])
            if hit:
                raise CallStateError(
                    f"Price has already reached the {hit.replace('_hit', '').replace('_', ' ')} "
                    "level. Edit the levels or reject the call."
                )

        now = datetime.now(timezone.utc)
        call.approval_status = "approved"
        call.approved_at = now
        call.reviewed_by = reviewer
        call.rejection_reason = None
        if call.status == "live":
            call.recommended_at = now       # the time the call becomes public
        await self.db.commit()
        audit("call_approved", call_id=call_id, by=reviewer, status=call.status)
        return await self.load(call_id)

    async def reject_call(
        self, call_id: UUID, reviewer: str, reason: str | None
    ) -> Call | None:
        call = await self.load(call_id)
        if call is None:
            return None
        withdrawable = call.approval_status == "pending" or (
            call.approval_status == "approved" and call.status == "live"
        )
        if not withdrawable:
            raise CallStateError(
                "Only pending calls, or approved calls that are still live, can be rejected."
            )

        call.approval_status = "rejected"
        call.reviewed_by = reviewer
        call.rejection_reason = (reason or "rejected by admin")[:300]
        await self.db.commit()
        audit("call_rejected", call_id=call_id, by=reviewer, reason=call.rejection_reason)
        return await self.load(call_id)

    async def update_call(
        self, call_id: UUID, fields: dict, legs: list[dict] | None, reviewer: str = "admin"
    ) -> Call | None:
        call = await self.load(call_id)
        if call is None:
            return None

        for key, value in fields.items():
            if key in EDITABLE_CALL_FIELDS:
                setattr(call, key, value)

        if legs:
            if call.status != "live":
                raise CallStateError("Prices can only be edited on live calls.")
            by_id = {leg.id: leg for leg in call.legs}
            for change in legs:
                leg = by_id.get(change["id"])
                if leg is None:
                    raise CallValidationError(f"Leg {change['id']} does not belong to this call.")
                for key in ("entry_price", "target_price", "stop_loss"):
                    if key in change:
                        setattr(leg, key, change[key])

            if len(call.legs) == 1:
                leg = call.legs[0]
                problem = validate_levels(
                    leg.action, leg.entry_price, leg.target_price, leg.stop_loss
                )
                if problem:
                    await self.db.rollback()
                    raise CallValidationError(problem)

        await self.db.commit()
        audit(
            "call_edited", call_id=call_id, by=reviewer,
            fields={k: v for k, v in fields.items() if k in EDITABLE_CALL_FIELDS},
            legs=legs or [],
        )
        return await self.load(call_id)

    async def exit_call(
        self,
        call_id: UUID,
        exit_prices: dict[UUID, Decimal] | None = None,
        reviewer: str = "admin",
        exited_at: datetime | None = None,
    ) -> Call | None:
        """exit_prices: {leg_id: price}. Missing legs exit at their current price."""
        call = await self.load(call_id)
        if call is None:
            return None
        if call.status != "live":
            raise CallStateError("Call is already exited.")
        if call.approval_status != "approved":
            raise CallStateError(
                "Only approved calls can be exited. Reject a pending call instead."
            )

        for leg in call.legs:
            price = (exit_prices or {}).get(leg.id)
            if price is None:
                price = leg.current_price
            if price is None:
                raise CallStateError(
                    f"No price available for leg {leg.id}. Send exit_prices for it."
                )
            leg.exit_price = price

        call.status = "exited"
        call.exited_at = exited_at or datetime.now(timezone.utc)
        call.pnl, call.return_pct = calculate_metrics(call)   # freeze

        await self.db.commit()
        audit(
            "call_exited", call_id=call_id, by=reviewer, reason="manual",
            pnl=call.pnl, return_pct=call.return_pct,
            exit_prices={str(leg.id): leg.exit_price for leg in call.legs},
        )
        return await self.load(call_id)
