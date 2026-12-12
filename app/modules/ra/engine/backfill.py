"""
Historical simulation. Runs the SAME signal rule over past real Angel One candles
and records the calls it would have produced (already exited).

Rules that keep it honest:
- the signal is read from a CLOSED bar, entry is the NEXT bar's open (no look-ahead)
- if one bar touches both stop and target, the stop is assumed to hit first
- a stop that gaps through is filled at the open, a target is filled at the target
- only trades that actually finished inside the data are kept
Saved calls are tagged source='backfill' and their rationale says they are simulated.
"""
import bisect
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.engine import resolver
from app.modules.ra.engine.angel_client import AngelOneClient, Candle
from app.modules.ra.engine.config import (
    IST, SESSIONS, TARGETS, Target, get_engine_settings,
)
from app.modules.ra.engine.generator import OPTION_DELTA, _round, _tick, strategy_name
from app.modules.ra.engine.logging_setup import log_inserts
from app.modules.ra.engine.signals import PROFILES, Signal, evaluate, min_bars
from app.modules.ra.instruments.call_models import Call
from app.modules.ra.instruments.call_service import CallService

log = logging.getLogger(__name__)

REASON_TEXT = {
    "target_hit": "the target was reached",
    "stop_loss_hit": "the stop loss was hit",
    "square_off": "it was closed at the intraday square-off",
    "max_hold_reached": "it was closed after the maximum holding period",
}


def _ist(ts: datetime) -> datetime:
    return ts.astimezone(IST)


# ---------------------------------------------------------------
# Pure helpers (unit tested)
# ---------------------------------------------------------------
def is_last_intraday_bar(bars: list[Candle], k: int, segment: str) -> bool:
    if k + 1 >= len(bars):
        return True
    cur, nxt = _ist(bars[k].ts), _ist(bars[k + 1].ts)
    return nxt.date() != cur.date() or nxt.time() >= SESSIONS[segment].square_off


def simulate_exit(
    bars: list[Candle], j: int, action: str, target: float, stop: float,
    intraday: bool, segment: str, max_hold_days: int,
) -> tuple[int, float, str] | None:
    """Walks forward from entry bar j. Returns (bar index, exit price, reason) or None."""
    start_ts = bars[j].ts
    for k in range(j, len(bars)):
        b = bars[k]
        if action == "BUY":
            stop_hit, target_hit = b.low <= stop, b.high >= target
        else:
            stop_hit, target_hit = b.high >= stop, b.low <= target

        if stop_hit:                                   # stop first when both touch
            price = min(stop, b.open) if action == "BUY" else max(stop, b.open)
            return k, price, "stop_loss_hit"
        if target_hit:
            return k, target, "target_hit"

        if intraday:
            if is_last_intraday_bar(bars, k, segment):
                return k, b.close, "square_off"
        elif (b.ts - start_ts).days >= max_hold_days:
            return k, b.close, "max_hold_reached"
    return None


def index_by_time(bars: list[Candle], daily: bool) -> dict:
    return {(_ist(b.ts).date() if daily else b.ts): i for i, b in enumerate(bars)}


def in_entry_window(segment: str, ts: datetime) -> bool:
    s = SESSIONS[segment]
    return ts.weekday() < 5 and s.entry_from <= ts.time() <= s.entry_until


@dataclass
class SimTrade:
    target: Target
    strategy: str
    sentiment: str
    horizon: str
    rationale: str
    instrument: object
    action: str
    lots: int
    entry_ts: datetime
    entry: Decimal
    target_price: Decimal
    stop_loss: Decimal
    exit_ts: datetime
    exit_price: Decimal
    reason: str

    @property
    def qty(self) -> int:
        return self.lots * self.instrument.lot_size

    @property
    def pnl(self) -> Decimal:
        diff = (self.exit_price - self.entry) if self.action == "BUY" else (self.entry - self.exit_price)
        return (diff * self.qty).quantize(Decimal("0.01"))

    @property
    def return_pct(self) -> Decimal:
        basis = self.entry * self.qty
        return (self.pnl / basis * 100).quantize(Decimal("0.01")) if basis else Decimal(0)


# ---------------------------------------------------------------
class Backfiller:

    def __init__(self, client: AngelOneClient):
        self.client = client

    async def run(
        self, db: AsyncSession, days: int, segment: str | None,
        dry_run: bool, progress: dict,
    ) -> dict:
        now = datetime.now(IST)
        cutoff = now - timedelta(days=days)
        targets = [t for t in TARGETS if not segment or t.segment == segment]
        progress.update(total=len(targets), done=0)

        trades: list[SimTrade] = []
        skipped: Counter = Counter()
        errors: list[str] = []

        for n, t in enumerate(targets, start=1):
            try:
                trades += await self._scan(db, t, now, cutoff, days, skipped)
            except Exception as exc:
                log.exception("Backfill scan failed for %s", t)
                errors.append(f"{t.segment}/{t.product}/{t.underlying}: {exc}")
            progress["done"] = n

        saved = duplicates = 0
        if not dry_run:
            try:
                for trade in trades:
                    if await self._save(db, trade):
                        saved += 1
                    else:
                        duplicates += 1
            finally:                                 # count is logged even if a save fails
                log_inserts("backfill", saved, saved)

        wins = [x for x in trades if x.pnl > 0]
        return {
            "dry_run": dry_run,
            "days": days,
            "simulated_trades": len(trades),
            "saved": saved,
            "already_present": duplicates,
            "win_rate_pct": round(100 * len(wins) / len(trades), 1) if trades else None,
            "total_pnl_one_lot": float(sum((x.pnl for x in trades), Decimal(0))),
            "by_segment": dict(Counter(x.target.segment for x in trades)),
            "by_exit_reason": dict(Counter(x.reason for x in trades)),
            "skipped": dict(skipped),
            "errors": errors,
            "sample": [
                {
                    "segment": x.target.segment, "symbol": x.target.underlying,
                    "strategy": x.strategy, "action": x.action,
                    "instrument": x.instrument.trading_symbol,
                    "entry": float(x.entry), "exit": float(x.exit_price),
                    "pnl": float(x.pnl), "return_pct": float(x.return_pct),
                    "reason": x.reason, "entry_at": _ist(x.entry_ts).isoformat(timespec="minutes"),
                } for x in trades[:10]
            ],
        }

    # -----------------------------------------------------------
    async def _scan(self, db, t: Target, now, cutoff, days, skipped: Counter) -> list[SimTrade]:
        cfg = get_engine_settings()
        p = PROFILES[t.profile]
        start = now - timedelta(days=p.lookback_days + days + 5)

        if t.product == "CASH":
            trade_ins = sig_ins = await resolver.equity(db, t.underlying)
        else:
            trade_ins = await resolver.near_future(db, t.segment, t.underlying, now.date(), min_days=0)
            sig_ins = trade_ins
            if t.product == "FUTURE" and t.segment == "FO":
                sig_ins = (await resolver.equity(db, t.underlying)) or trade_ins
        if trade_ins is None or sig_ins is None:
            skipped["instrument_not_found"] += 1
            return []

        sig = await self.client.candles(
            sig_ins.exchange, sig_ins.provider_token, p.interval, start, now
        )
        if len(sig) < min_bars(p) + 1:
            skipped["insufficient_history"] += 1
            return []

        daily = p.interval == "ONE_DAY"
        intraday = p.horizon == "Intraday"
        strategy = strategy_name(t.segment, t.product)

        trade_bars = sig
        if t.product in ("CASH", "FUTURE") and sig_ins is not trade_ins:
            trade_bars = await self.client.candles(
                trade_ins.exchange, trade_ins.provider_token, p.interval, start, now
            )
        trade_map = index_by_time(trade_bars, daily) if t.product != "OPTION" else {}
        sig_ts = [b.ts for b in sig]

        trades: list[SimTrade] = []
        skip_day = None
        i = min_bars(p) - 1

        while i < len(sig) - 1:
            j = i + 1
            ts_j = _ist(sig[j].ts)
            if ts_j < cutoff:
                i += 1
                continue

            s = evaluate(sig[: i + 1], p)
            if s is None or (t.product == "CASH" and s.direction == "SELL"):
                i += 1
                continue

            if intraday and (
                _ist(sig[i].ts).date() != ts_j.date()
                or ts_j.date() == skip_day
                or not in_entry_window(t.segment, ts_j)
            ):
                i += 1
                continue

            if t.product == "OPTION":
                trade, reason = await self._option_trade(db, t, p, s, sig[j], strategy, cfg, trade_ins)
            else:
                trade, reason = self._direct_trade(
                    t, p, s, sig[j], trade_bars, trade_map, trade_ins, strategy,
                    daily, intraday, cfg,
                )

            if trade is None:
                skipped[reason] += 1
                if intraday:
                    skip_day = ts_j.date()
                i += 1
                continue

            trades.append(trade)
            if intraday:
                skip_day = ts_j.date()
            i = max(bisect.bisect_left(sig_ts, trade.exit_ts), i + 1)   # no overlapping trades

        return trades

    # -----------------------------------------------------------
    def _direct_trade(self, t, p, s: Signal, bar, trade_bars, trade_map, ins, strategy,
                      daily, intraday, cfg):
        key = _ist(bar.ts).date() if daily else bar.ts
        idx = trade_map.get(key)
        if idx is None:
            return None, "trade_history_unavailable"

        tick = _tick(ins)
        entry = _round(trade_bars[idx].open, tick)
        sign = 1 if s.direction == "BUY" else -1
        target = _round(float(entry) + sign * s.tgt_distance, tick)
        stop = _round(float(entry) - sign * s.sl_distance, tick)
        ok = (stop < entry < target) if s.direction == "BUY" else (target < entry < stop)
        if not ok or stop <= 0 or entry <= 0:
            return None, "invalid_levels"

        res = simulate_exit(trade_bars, idx, s.direction, float(target), float(stop),
                            intraday, t.segment, cfg.swing_max_hold_days)
        if res is None:
            return None, "no_exit_in_data"
        k, price, reason = res

        return self._make(t, p, s, strategy, ins, s.direction, entry, target, stop,
                          trade_bars[idx].ts, trade_bars[k].ts, _round(price, tick), reason, cfg), ""

    async def _option_trade(self, db, t, p, s: Signal, bar, strategy, cfg, fut_ins):
        ts = _ist(bar.ts)
        day = ts.date()
        opt_type = "CE" if s.direction == "BUY" else "PE"
        ins = await resolver.atm_option(db, t.segment, t.underlying, opt_type, bar.open, day)
        if ins is None:
            return None, "option_not_found"

        opt_bars = await self.client.candles(
            ins.exchange, ins.provider_token, "FIFTEEN_MINUTE",
            datetime.combine(day, time(9, 0)), datetime.combine(day, time(23, 59)),
        )
        m = index_by_time(opt_bars, False).get(bar.ts) if opt_bars else None
        if m is None:
            return None, "option_history_unavailable"

        tick = _tick(ins)
        entry = _round(opt_bars[m].open, tick)
        if entry < 1:
            return None, "option_premium_too_low"
        target = _round(float(entry) + OPTION_DELTA * s.tgt_distance, tick)
        stop = _round(max(float(entry) - OPTION_DELTA * s.sl_distance, float(entry) * 0.5), tick)
        if not (stop < entry < target) or stop <= 0:
            return None, "invalid_levels"

        res = simulate_exit(opt_bars, m, "BUY", float(target), float(stop),
                            True, t.segment, cfg.swing_max_hold_days)
        if res is None:
            return None, "no_exit_in_data"
        k, price, reason = res

        return self._make(t, p, s, strategy, ins, "BUY", entry, target, stop,
                          opt_bars[m].ts, opt_bars[k].ts, _round(price, tick), reason, cfg), ""

    def _make(self, t, p, s, strategy, ins, action, entry, target, stop,
              entry_ts, exit_ts, exit_price, reason, cfg) -> SimTrade:
        return SimTrade(
            target=t, strategy=strategy, sentiment=s.sentiment, horizon=p.horizon,
            rationale=(
                "Historical simulation, not a live recommendation. "
                f"{s.rationale} In this simulation {REASON_TEXT[reason]}."
            ),
            instrument=ins, action=action,
            lots=cfg.equity_quantity if t.product == "CASH" else 1,
            entry_ts=entry_ts, entry=entry, target_price=target, stop_loss=stop,
            exit_ts=exit_ts, exit_price=exit_price, reason=reason,
        )

    # -----------------------------------------------------------
    async def _save(self, db: AsyncSession, x: SimTrade) -> bool:
        recommended = x.entry_ts.astimezone(timezone.utc)
        exists = (
            await db.execute(
                select(Call.id).where(
                    Call.source == "backfill",
                    Call.segment == x.target.segment,
                    Call.symbol == x.target.underlying,
                    Call.strategy == x.strategy,
                    Call.recommended_at == recommended,
                ).limit(1)
            )
        ).first()
        if exists:
            return False

        await CallService(db).create_call(
            segment=x.target.segment,
            strategy=x.strategy,
            sentiment=x.sentiment,
            status="exited",
            approval_status="approved",
            source="backfill",
            symbol=x.target.underlying,
            time_horizon=x.horizon,
            rationale=x.rationale,
            recommended_at=recommended,
            exited_at=x.exit_ts.astimezone(timezone.utc),
            pnl=x.pnl,
            return_pct=x.return_pct,
            legs=[{
                "instrument_id": x.instrument.id,
                "action": x.action,
                "lots": x.lots,
                "entry_price": x.entry,
                "target_price": x.target_price,
                "stop_loss": x.stop_loss,
                "current_price": None,
                "exit_price": x.exit_price,
            }],
        )
        return True