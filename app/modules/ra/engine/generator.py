"""Scans the universe, builds calls from real candles + real quotes."""
import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.engine import resolver
from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.config import (
    IST, TARGETS, Target, can_enter, get_engine_settings,
)
from app.modules.ra.engine.signals import PROFILES, evaluate
from app.modules.ra.instruments.call_models import Call
from app.modules.ra.instruments.call_service import CallService

log = logging.getLogger(__name__)

# Labels match the banner text in the app design
STRATEGY = {
    ("EQUITY", "CASH"): "Equity delivery trade",
    ("FO", "FUTURE"): "Futures trade",
    ("FO", "OPTION"): "Single strike option trade",
    ("COMMODITY", "FUTURE"): "Commodity futures trade",
    ("COMMODITY", "OPTION"): "Commodity option trade",
}


def strategy_name(segment: str, product: str) -> str:
    return STRATEGY[(segment, product)]

OPTION_DELTA = 0.5      # ATM option moves ~half as much as the underlying


def _tick(instrument) -> float:
    # Angel One lists tick_size in paise (5 = Rs 0.05)
    raw = float(instrument.tick_size or 0)
    return raw / 100 if raw > 0 else 0.05


def _round(value: float, tick: float) -> Decimal:
    return Decimal(str(round(round(value / tick) * tick, 2)))


class SignalGenerator:

    def __init__(self, client: AngelOneClient):
        self.client = client
        self._lock = asyncio.Lock()
        self._candle_cache: dict[tuple, list] = {}

    async def run(
        self, db: AsyncSession, segment: str | None = None, force: bool = False
    ) -> dict:
        if self._lock.locked():
            return {"skipped": "a signal run is already in progress"}

        async with self._lock:
            # Several targets use the same underlying history (for example an
            # equity cash target and its futures target). Reuse it only within
            # this run so repeated targets do not consume the candle API quota,
            # while every later run still receives fresh market data.
            self._candle_cache.clear()
            now = datetime.now(IST)
            cfg = get_engine_settings()
            skipped: Counter = Counter()
            created, errors = [], []
            scanned = 0

            for target in TARGETS:
                if segment and target.segment != segment:
                    continue
                if not force and not can_enter(target.segment, now):
                    skipped["outside_entry_window"] += 1
                    continue
                if cfg.max_new_per_run > 0 and len(created) >= cfg.max_new_per_run:
                    skipped["max_new_per_run_reached"] += 1
                    continue
                try:
                    if (
                        cfg.max_live_per_segment > 0
                        and await self._live_count(db, target.segment) >= cfg.max_live_per_segment
                    ):
                        skipped["max_live_for_segment"] += 1
                        continue

                    scanned += 1
                    outcome = await self._process(db, target, now, force)
                except Exception as exc:                      # keep scanning the rest
                    log.exception("Signal scan failed for %s", target)
                    errors.append(f"{target.segment}/{target.underlying}: {exc}")
                    # A failed query or write can leave an AsyncSession in a
                    # failed transaction. Roll it back before the next target.
                    try:
                        await db.rollback()
                    except Exception:
                        log.exception("Could not roll back after signal scan failure for %s", target)
                    continue

                if isinstance(outcome, str):
                    skipped[outcome] += 1
                else:
                    created.append(outcome)


            log.info(
                "signal run: segment=%s force=%s scanned=%d created=%d skipped=%s errors=%d",
                segment or "ALL", force, scanned, len(created), dict(skipped), len(errors),
            )
            return {
                "scanned": scanned,
                "created": created,
                "skipped": dict(skipped),
                "errors": errors,
            }

    # -----------------------------------------------------------
    async def _live_count(self, db, segment: str) -> int:
        return (
            await db.execute(
                select(func.count(Call.id)).where(
                    Call.segment == segment,
                    Call.status == "live",
                    Call.approval_status != "rejected",
                )
            )
        ).scalar_one()

    async def _candles(self, instrument, profile, start, end):
        key = (
            instrument.exchange,
            str(instrument.provider_token),
            profile.interval,
            start,
            end,
        )
        if key not in self._candle_cache:
            self._candle_cache[key] = await self.client.candles(
                instrument.exchange,
                instrument.provider_token,
                profile.interval,
                start,
                end,
            )
        return self._candle_cache[key]

    async def _recent_exists(self, db, target: Target, strategy: str, now) -> bool:
        cooldown_hours = get_engine_settings().cooldown_hours
        if cooldown_hours <= 0:
            return False
        cutoff = now.astimezone(timezone.utc) - timedelta(hours=cooldown_hours)
        stmt = select(Call.id).where(
            Call.segment == target.segment,
            Call.symbol == target.underlying,
            Call.strategy == strategy,
            ((Call.status == "live") & (Call.approval_status != "rejected"))
            | (Call.recommended_at >= cutoff),
        ).limit(1)
        return (await db.execute(stmt)).first() is not None

    async def _process(self, db, t: Target, now: datetime, force: bool):
        cfg = get_engine_settings()
        strategy = strategy_name(t.segment, t.product)
        if await self._recent_exists(db, t, strategy, now):
            return "live_or_recent_call_exists"

        profile = PROFILES[t.profile]
        today = now.date()

        # ref = instrument we trade / quote. signal_ref = instrument whose candles drive the signal.
        if t.product == "CASH":
            ref = await resolver.equity(db, t.underlying)
            signal_ref = ref
        else:
            ref = await resolver.near_future(db, t.segment, t.underlying, today)
            signal_ref = ref
            if t.product == "FUTURE" and t.segment == "FO":
                # a single futures contract has too little history: read the trend off the cash stock
                signal_ref = (await resolver.equity(db, t.underlying)) or ref
        if ref is None or signal_ref is None:
            return "instrument_not_found"

        # Instrument lookups above are complete. Release the DB connection
        # before the rate-limited candle request so scanner/price jobs can use
        # the scheduler's small connection pool while Angel One responds.
        await db.commit()
        candles = await self._candles(
            signal_ref, profile, now - timedelta(days=profile.lookback_days), now
        )
        if not candles:
            return "no_candles"
        if not force and candles[-1].ts.astimezone(IST).date() != today:
            return "no_fresh_candles"          # holiday or data not updated

        signal = evaluate(candles, profile)
        if signal is None:
            return "no_signal"
        if t.product == "CASH" and signal.direction == "SELL":
            return "short_not_allowed_for_cash"

        # The candle request has completed; release any connection acquired by
        # later reads before fetching live prices.
        await db.commit()
        ref_ltp = (
            await self.client.ltp({ref.exchange: [ref.provider_token]})
        ).get((ref.exchange, ref.provider_token))
        if not ref_ltp or ref_ltp <= 0:
            return "no_ltp"

        # ----- build the leg -----
        if t.product in ("CASH", "FUTURE"):
            leg_ins, action, entry = ref, signal.direction, ref_ltp
            sign = 1 if action == "BUY" else -1
            target_price = entry + sign * signal.tgt_distance
            stop_loss = entry - sign * signal.sl_distance
        else:
            option_type = "CE" if signal.direction == "BUY" else "PE"
            leg_ins = await resolver.atm_option(
                db, t.segment, t.underlying, option_type, ref_ltp, today
            )
            if leg_ins is None:
                return "option_not_found"
            await db.commit()
            entry = (
                await self.client.ltp({leg_ins.exchange: [leg_ins.provider_token]})
            ).get((leg_ins.exchange, leg_ins.provider_token))
            if not entry or entry <= 0:
                return "no_option_ltp"
            action = "BUY"
            target_price = entry + OPTION_DELTA * signal.tgt_distance
            stop_loss = max(entry - OPTION_DELTA * signal.sl_distance, entry * 0.5)

        tick = _tick(leg_ins)
        entry_d = _round(entry, tick)
        target_d = _round(target_price, tick)
        stop_d = _round(stop_loss, tick)

        valid = (
            stop_d < entry_d < target_d if action == "BUY"
            else target_d < entry_d < stop_d
        )
        if not valid or stop_d <= 0:
            return "invalid_levels"

        call = await CallService(db).create_call(
            segment=t.segment,
            strategy=strategy,
            sentiment=signal.sentiment,
            status="live",
            symbol=t.underlying,
            time_horizon=profile.horizon,
            rationale=signal.rationale,
            recommended_at=now.astimezone(timezone.utc),
            price_updated_at=now.astimezone(timezone.utc),
                        # RA_AUTO_APPROVE=true -> visible in the app now; false -> waits for an admin
            approval_status="approved" if cfg.auto_approve else "pending",
            approved_at=now.astimezone(timezone.utc) if cfg.auto_approve else None,
            reviewed_by="auto" if cfg.auto_approve else None,
            source="engine",
            legs=[{
                "instrument_id": leg_ins.id,
                "action": action,
                "lots": get_engine_settings().equity_quantity if t.product == "CASH" else 1,
                "entry_price": entry_d,
                "target_price": target_d,
                "stop_loss": stop_d,
                "current_price": entry_d,
            }],
        )
        log.info("Created call %s %s %s", call.id, t.underlying, strategy)
        
        return {
            "id": str(call.id),
            "segment": t.segment,
            "symbol": t.underlying,
            "strategy": strategy,
            "sentiment": signal.sentiment,
            "trading_symbol": leg_ins.trading_symbol,
        }
