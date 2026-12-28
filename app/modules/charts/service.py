from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.modules.algo.models import Algo, AlgoRun
from app.modules.ra.engine.angel_client import AngelOneError
from app.modules.ra.engine.config import IST
from app.modules.ra.engine.service import get_engine
from app.modules.ra.instruments.call_models import Call, CallLeg
from app.modules.ra.instruments.models import Instrument
from app.modules.scanner.models import Scanner, ScannerRun
from app.modules.subscriptions.service import has_active_subscription
from app.modules.users.models import User

INTERVALS = {
    "1m": "ONE_MINUTE",
    "3m": "THREE_MINUTE",
    "5m": "FIVE_MINUTE",
    "10m": "TEN_MINUTE",
    "15m": "FIFTEEN_MINUTE",
    "30m": "THIRTY_MINUTE",
    "1h": "ONE_HOUR",
    "1d": "ONE_DAY",
}
INDICATOR_NAMES = {"EMA", "SMA", "VWAP", "RSI", "MACD", "VOLUME"}


async def load_chart_instrument(
    db: AsyncSession, user: User, instrument_id: UUID
) -> Instrument:
    instrument = await db.scalar(
        select(Instrument).where(
            Instrument.id == instrument_id,
            Instrument.provider == "angel_one",
            Instrument.is_active.is_(True),
        )
    )
    if instrument is None:
        raise HTTPException(404, "Active instrument not found")
    if settings.SUBSCRIPTIONS_ENFORCED and not await has_active_subscription(
        db, user.id, instrument.segment
    ):
        raise HTTPException(
            403,
            f"An active {instrument.segment} subscription is required for chart data",
        )
    return instrument


def _ema(values: list[float], period: int) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    if len(values) < period:
        return output
    current = sum(values[:period]) / period
    output[period - 1] = current
    alpha = 2 / (period + 1)
    for index in range(period, len(values)):
        current = values[index] * alpha + current * (1 - alpha)
        output[index] = current
    return output


def _sma(values: list[float], period: int) -> list[float | None]:
    output = [None] * len(values)
    for index in range(period - 1, len(values)):
        output[index] = sum(values[index - period + 1 : index + 1]) / period
    return output


def _rsi(values: list[float], period: int = 14) -> list[float | None]:
    output = [None] * len(values)
    if len(values) <= period:
        return output
    deltas = [values[index] - values[index - 1] for index in range(1, len(values))]
    gains = sum(max(delta, 0) for delta in deltas[:period]) / period
    losses = sum(max(-delta, 0) for delta in deltas[:period]) / period
    output[period] = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
    for index in range(period + 1, len(values)):
        delta = deltas[index - 1]
        gains = (gains * (period - 1) + max(delta, 0)) / period
        losses = (losses * (period - 1) + max(-delta, 0)) / period
        output[index] = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
    return output


def calculate_indicators(candles, selected: set[str]) -> dict[str, Any]:
    closes = [float(row.close) for row in candles]
    result: dict[str, Any] = {}
    if "SMA" in selected:
        result["sma_20"] = _sma(closes, 20)
    if "EMA" in selected:
        result["ema_20"] = _ema(closes, 20)
    if "RSI" in selected:
        result["rsi_14"] = _rsi(closes)
    if "MACD" in selected:
        fast, slow = _ema(closes, 12), _ema(closes, 26)
        line = [
            None if fast[i] is None or slow[i] is None else fast[i] - slow[i]
            for i in range(len(closes))
        ]
        first_macd_index = next(
            (i for i, item in enumerate(line) if item is not None), len(line)
        )
        macd_values = [item for item in line[first_macd_index:] if item is not None]
        signal_values = _ema(macd_values, 9)
        signal = [None] * first_macd_index + signal_values
        result["macd"] = {
            "line": line,
            "signal": [
                None if line[i] is None or signal[i] is None else signal[i]
                for i in range(len(line))
            ],
            "histogram": [
                None if line[i] is None or signal[i] is None else line[i] - signal[i]
                for i in range(len(line))
            ],
        }
    if "VWAP" in selected:
        cumulative_pv: dict[str, float] = {}
        cumulative_volume: dict[str, float] = {}
        values = []
        for candle in candles:
            session = candle.ts.date().isoformat()
            volume = float(candle.volume)
            typical_price = (
                float(candle.high) + float(candle.low) + float(candle.close)
            ) / 3
            cumulative_pv[session] = (
                cumulative_pv.get(session, 0) + typical_price * volume
            )
            cumulative_volume[session] = cumulative_volume.get(session, 0) + volume
            values.append(
                cumulative_pv[session] / cumulative_volume[session]
                if cumulative_volume[session]
                else None
            )
        result["vwap"] = values
    if "VOLUME" in selected:
        result["volume"] = [float(row.volume) for row in candles]
    return result


def aggregate_weekly_candles(candles):
    """Combine daily candles into Monday-start trading weeks."""
    weekly = []
    current_key = None
    for candle in candles:
        local_date = candle.ts.astimezone(IST).date()
        iso = local_date.isocalendar()
        key = (iso.year, iso.week)
        if key != current_key:
            weekly.append(candle)
            current_key = key
            continue
        first = weekly[-1]
        weekly[-1] = type(first)(
            ts=first.ts,
            open=first.open,
            high=max(first.high, candle.high),
            low=min(first.low, candle.low),
            close=candle.close,
            volume=first.volume + candle.volume,
        )
    return weekly


async def chart_markers(
    db: AsyncSession,
    instrument: Instrument,
    start: datetime,
    end: datetime,
    owner_id: UUID,
) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    scan_runs = (
        await db.scalars(
            select(ScannerRun)
            .join(Scanner, Scanner.id == ScannerRun.scanner_id)
            .where(
                ScannerRun.created_at >= start,
                ScannerRun.created_at <= end,
                (Scanner.owner_id == owner_id) | Scanner.is_system_managed.is_(True),
            )
            .order_by(ScannerRun.created_at.desc())
            .limit(500)
        )
    ).all()
    for run in scan_runs:
        for result in run.results or []:
            if result.get("instrument_id") == str(instrument.id):
                markers.append(
                    {
                        "kind": "scanner",
                        "action": "signal",
                        "timestamp": run.created_at,
                        "price": result.get("last_traded_price"),
                        "scanner_run_id": str(run.id),
                        "symbol": instrument.trading_symbol,
                        "details": result.get("matched_conditions", []),
                    }
                )
    algo_runs = (
        await db.scalars(
            select(AlgoRun)
            .join(Algo, Algo.id == AlgoRun.algo_id)
            .where(
                AlgoRun.created_at >= start,
                AlgoRun.created_at <= end,
                (Algo.owner_id == owner_id) | Algo.is_system_managed.is_(True),
            )
            .order_by(AlgoRun.created_at.desc())
            .limit(500)
        )
    ).all()
    for run in algo_runs:
        for signal in run.signals or []:
            if signal.get("instrument_id") == str(instrument.id):
                markers.append(
                    {
                        "kind": "strategy",
                        "action": signal.get("direction", "signal"),
                        "timestamp": run.created_at,
                        "price": signal.get("last_traded_price"),
                        "algo_run_id": str(run.id),
                        "symbol": instrument.trading_symbol,
                        "details": signal,
                    }
                )
    calls = (
        (
            await db.scalars(
                select(Call)
                .join(CallLeg, CallLeg.call_id == Call.id)
                .where(
                    CallLeg.instrument_id == instrument.id,
                    Call.recommended_at <= end,
                    Call.approval_status == "approved",
                )
                .options(selectinload(Call.legs))
                .order_by(Call.recommended_at.desc())
                .limit(200)
            )
        )
        .unique()
        .all()
    )
    for call in calls:
        markers.append(
            {
                "kind": "ra_call",
                "action": "entry",
                "timestamp": call.recommended_at,
                "price": str(call.legs[0].entry_price) if call.legs else None,
                "call_id": str(call.id),
                "symbol": call.symbol,
                "details": {
                    "status": call.status,
                    "approval_status": call.approval_status,
                    "strategy": call.strategy,
                },
            }
        )
        if call.exited_at and start <= call.exited_at <= end:
            markers.append(
                {
                    "kind": "ra_call",
                    "action": "exit",
                    "timestamp": call.exited_at,
                    "price": str(call.legs[0].exit_price) if call.legs else None,
                    "call_id": str(call.id),
                    "symbol": call.symbol,
                    "details": {"status": call.status, "strategy": call.strategy},
                }
            )
    return sorted(
        [marker for marker in markers if start <= marker["timestamp"] <= end],
        key=lambda marker: marker["timestamp"],
    )
