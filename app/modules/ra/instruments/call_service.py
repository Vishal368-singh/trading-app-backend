from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.ra.instruments.call_models import Call, CallLeg
from app.modules.ra.instruments.models import Instrument

TWO_PLACES = Decimal("0.01")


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


def _f(value):
    return float(value) if value is not None else None


def to_response(call: Call) -> dict:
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

    return {
        "id": call.id,
        "strategy": call.strategy,
        "sentiment": call.sentiment,
        "status": call.status,
        "symbol": call.symbol,
        "logo_url": call.logo_url,
        "legs": legs,
        "pnl": _f(pnl),
        "return_pct": _f(return_pct),
        "time_horizon": call.time_horizon,
        "rationale": call.rationale,
        "price_updated_at": call.price_updated_at,
        "recommended_at": call.recommended_at,
        "exited_at": call.exited_at,
    }


# ---------------------------------------------------------------
# Service
# ---------------------------------------------------------------
class CallService:

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_calls(
        self,
        segment: str,
        page: int = 1,
        page_size: int = 50,
        status: str | None = None,
        instrument_types: list[str] | None = None,
        include_live: bool = True,
    ) -> dict:

        filters = [Call.segment == segment]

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
            await self.db.execute(
                select(func.count(Call.id)).where(*filters)
            )
        ).scalar_one()

        rows = (
            await self.db.execute(
                select(Call)
                .where(*filters)
                .options(
                    selectinload(Call.legs).joinedload(CallLeg.instrument)
                )
                .order_by(Call.recommended_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).scalars().all()

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "data": [to_response(call) for call in rows],
        }

    # -----------------------------------------------------------
    # Write helpers (used by your admin / research-analyst flow)
    # -----------------------------------------------------------
    async def create_call(self, legs: list[dict], **fields) -> Call:
        """
        fields: segment, strategy, sentiment, status, symbol, recommended_at,
                optional: logo_url, time_horizon, rationale, price_updated_at
        legs:   [{instrument_id, action, entry_price, target_price,
                  stop_loss, current_price, lots}]
        """
        call = Call(**fields)
        for index, leg in enumerate(legs):
            call.legs.append(CallLeg(sort_order=index, **leg))

        self.db.add(call)
        await self.db.commit()
        return call

    async def exit_call(
        self,
        call_id: UUID,
        exit_prices: dict[UUID, Decimal],   # {leg_id: exit_price}
        exited_at: datetime | None = None,
    ) -> Call | None:
        call = (
            await self.db.execute(
                select(Call)
                .where(Call.id == call_id)
                .options(
                    selectinload(Call.legs).joinedload(CallLeg.instrument)
                )
            )
        ).scalar_one_or_none()

        if call is None:
            return None

        for leg in call.legs:
            if leg.id in exit_prices:
                leg.exit_price = exit_prices[leg.id]

        call.status = "exited"
        call.exited_at = exited_at or datetime.now(timezone.utc)
        call.pnl, call.return_pct = calculate_metrics(call)   # freeze

        await self.db.commit()
        return call
