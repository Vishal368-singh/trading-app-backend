"""Refreshes live prices and exits calls on target / stop-loss / time rules."""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.config import (
    IST, get_engine_settings, past_square_off,
)
from app.modules.ra.instruments.call_models import Call, CallLeg
from app.modules.ra.instruments.call_service import calculate_metrics, levels_hit

log = logging.getLogger(__name__)


def decide_exit(call: Call, now: datetime, price_is_fresh: bool) -> str | None:
    today = now.date()
    recommended = call.recommended_at.astimezone(IST)

    for leg in call.legs:
        expiry = leg.instrument.expiry_date
        if expiry and expiry < today:
            return "contract_expired"

    if price_is_fresh and len(call.legs) == 1:
        hit = levels_hit(call.legs[0])
        if hit:
            return hit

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
                .where(
                    Call.status == "live",
                    Call.approval_status.in_(("pending", "approved")),
                )
                .options(selectinload(Call.legs).joinedload(CallLeg.instrument))
            )
        ).scalars().all()
        if not calls:
            log.info("price run: live=0 updated=0 exited=[] expired=[]")
            return {"live_calls": 0, "prices_updated": 0, "exited": [], "expired_unapproved": []}

        wanted: dict[str, list[str]] = {}
        for call in calls:
            for leg in call.legs:
                wanted.setdefault(leg.instrument.exchange, []).append(
                    leg.instrument.provider_token
                )
        # Keep a scheduler DB connection out of the network wait. The
        # scheduler has a deliberately small pool shared with scanner/algo and
        # instrument jobs; the loaded ORM objects remain available after commit.
        await db.commit()
        prices = await self.client.ltp(wanted)

        ttl = timedelta(hours=get_engine_settings().pending_ttl_hours)
        updated, exited, expired = 0, [], []
        for call in calls:
            fresh = False
            for leg in call.legs:
                key = (leg.instrument.exchange, leg.instrument.provider_token)
                price = prices.get(key)
                if price and price > 0:
                    leg.current_price = Decimal(str(round(price, 2)))
                    fresh = True
                    updated += 1
            if fresh:
                call.price_updated_at = now.astimezone(timezone.utc)

            if call.approval_status == "pending":
                # prices keep updating so the admin sees fresh numbers, but nothing exits;
                # a call nobody approved in time is dropped instead of going stale
                if datetime.now(timezone.utc) - call.created_at > ttl:
                    call.approval_status = "rejected"
                    call.rejection_reason = "expired_unapproved"
                    expired.append(str(call.id))
                continue

            reason = decide_exit(call, now, price_is_fresh=fresh)
            if reason and all(l.current_price is not None for l in call.legs):
                for leg in call.legs:
                    leg.exit_price = leg.current_price     # real observed price
                call.status = "exited"
                call.exited_at = now.astimezone(timezone.utc)
                call.pnl, call.return_pct = calculate_metrics(call)
                exited.append({"id": str(call.id), "symbol": call.symbol, "reason": reason})

        await db.commit()
        log.info("price run: live=%d updated=%d exited=%s expired=%s",
                 len(calls), updated, exited, expired)
        return {
            "live_calls": len(calls),
            "prices_updated": updated,
            "exited": exited,
            "expired_unapproved": expired,
        }
