"""Refreshes live prices and exits calls on target / stop-loss / time rules."""
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.config import (
    IST, get_engine_settings, past_square_off,
)
from app.modules.ra.instruments.call_models import Call, CallLeg
from app.modules.ra.instruments.call_service import calculate_metrics

log = logging.getLogger(__name__)


def decide_exit(call: Call, now: datetime, price_is_fresh: bool) -> str | None:
    today = now.date()
    recommended = call.recommended_at.astimezone(IST)

    for leg in call.legs:
        expiry = leg.instrument.expiry_date
        if expiry and expiry < today:
            return "contract_expired"

    if price_is_fresh and len(call.legs) == 1:
        leg = call.legs[0]
        cur, target, stop = leg.current_price, leg.target_price, leg.stop_loss
        if cur is not None and target is not None and stop is not None:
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

    if call.time_horizon == "Intraday":
        if recommended.date() < today:
            return "intraday_expired"
        if past_square_off(call.segment, now):
            return "square_off"
    elif (now - recommended).days >= get_engine_settings().swing_max_hold_days:
        return "max_hold_reached"

    return None


class PriceTracker:

    def __init__(self, client: AngelOneClient):
        self.client = client

    async def run(self, db: AsyncSession) -> dict:
        now = datetime.now(IST)

        calls = (
            await db.execute(
                select(Call)
                .where(Call.status == "live")
                .options(selectinload(Call.legs).joinedload(CallLeg.instrument))
            )
        ).scalars().all()
        if not calls:
            return {"live_calls": 0, "prices_updated": 0, "exited": []}

        wanted: dict[str, list[str]] = {}
        for call in calls:
            for leg in call.legs:
                wanted.setdefault(leg.instrument.exchange, []).append(
                    leg.instrument.provider_token
                )
        prices = await self.client.ltp(wanted)

        updated, exited = 0, []
        for call in calls:
            fresh = False
            for leg in call.legs:
                key = (leg.instrument.exchange, leg.instrument.provider_token)
                price = prices.get(key)
                if price and price > 0:
                    leg.current_price = round(price, 2)
                    fresh = True
                    updated += 1
            if fresh:
                call.price_updated_at = now.astimezone(timezone.utc)

            reason = decide_exit(call, now, price_is_fresh=fresh)
            if reason and all(l.current_price is not None for l in call.legs):
                for leg in call.legs:
                    leg.exit_price = leg.current_price     # real observed price
                call.status = "exited"
                call.exited_at = now.astimezone(timezone.utc)
                call.pnl, call.return_pct = calculate_metrics(call)
                exited.append({"id": str(call.id), "symbol": call.symbol, "reason": reason})

        await db.commit()
        return {"live_calls": len(calls), "prices_updated": updated, "exited": exited}
