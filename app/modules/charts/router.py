from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.charts.models import ChartLayout
from app.modules.charts.cache import get_or_fetch_candles
from app.modules.charts.schemas import ChartLayoutCreate, ChartLayoutResponse, ChartLayoutUpdate
from app.modules.charts.service import (
    INDICATOR_NAMES, INTERVALS, aggregate_weekly_candles, calculate_indicators, chart_markers,
    load_chart_instrument,
)
from app.modules.ra.engine.angel_client import AngelOneError, Candle
from app.modules.ra.engine.config import IST
from app.modules.ra.engine.service import get_engine
from app.modules.users.models import User

router = APIRouter(prefix="/charts", tags=["Charts"])
ChartInterval = Literal["1m", "3m", "5m", "10m", "15m", "30m", "1h", "1d", "1w"]
ChartView = Literal["candlestick", "line", "ohlc"]


@router.get("/{instrument_id}/candles")
async def get_chart_candles(
    instrument_id: UUID,
    interval: ChartInterval = "1d",
    view: ChartView = "candlestick",
    start: datetime | None = None,
    end: datetime | None = None,
    indicators: str = Query("", description="Comma-separated EMA,SMA,VWAP,RSI,MACD,VOLUME"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    instrument = await load_chart_instrument(db, user, instrument_id)
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(days=365 if interval in {"1d", "1w"} else 5)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    if start >= end:
        raise HTTPException(422, "start must be earlier than end")
    if interval not in {"1d", "1w"} and end - start > timedelta(days=30):
        raise HTTPException(422, "Intraday chart requests are limited to 30 days")
    selected = {value.strip().upper() for value in indicators.split(",") if value.strip()}
    unknown = selected - INDICATOR_NAMES
    if unknown:
        raise HTTPException(422, f"Unsupported indicators: {', '.join(sorted(unknown))}")
    engine = get_engine()
    if not engine.client.settings.configured:
        raise HTTPException(503, "Live chart data is unavailable: Angel One credentials are not configured")
    await db.commit()
    async def fetch_chart_rows():
        provider_interval = "1d" if interval == "1w" else interval
        try:
            candles = await engine.client.candles(
                instrument.exchange, str(instrument.provider_token), INTERVALS[provider_interval],
                start.astimezone(IST), end.astimezone(IST),
            )
        except AngelOneError as exc:
            raise HTTPException(502, "Chart data provider request failed") from exc
        if interval == "1w":
            candles = aggregate_weekly_candles(candles)
        return [{
            "timestamp": candle.ts.isoformat(), "open": candle.open, "high": candle.high,
            "low": candle.low, "close": candle.close, "volume": candle.volume,
        } for candle in candles]

    items, cache_hit = await get_or_fetch_candles(
        str(instrument.id), interval, start, end, fetch_chart_rows,
    )
    candles = [Candle(
        ts=datetime.fromisoformat(item["timestamp"]), open=float(item["open"]),
        high=float(item["high"]), low=float(item["low"]), close=float(item["close"]),
        volume=float(item["volume"]),
    ) for item in items]
    return {
        "instrument_id": str(instrument.id), "symbol": instrument.trading_symbol,
        "exchange": instrument.exchange, "segment": instrument.segment,
        "interval": interval, "view": view, "candles": items,
        "indicators": calculate_indicators(candles, selected),
        "data_status": "available" if candles else "no_data",
        "data_message": None if candles else (
            "Angel One returned no historical candles for this instrument and interval. "
            "Try another active instrument or a different date range."
        ),
        "data_freshness": {
            "provider": "angel_one", "requested_at": datetime.now(timezone.utc).isoformat(),
            "last_candle_at": candles[-1].ts.isoformat() if candles else None,
            "cache_hit": cache_hit,
        },
    }


@router.get("/{instrument_id}/markers")
async def get_chart_markers(
    instrument_id: UUID,
    start: datetime | None = None,
    end: datetime | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    instrument = await load_chart_instrument(db, user, instrument_id)
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(days=365)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    if start >= end:
        raise HTTPException(422, "start must be earlier than end")
    return {"instrument_id": str(instrument.id), "markers": await chart_markers(db, instrument, start, end, user.id)}


@router.get("/layouts", response_model=list[ChartLayoutResponse])
async def list_chart_layouts(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    return (await db.scalars(
        select(ChartLayout).where(ChartLayout.owner_id == user.id)
        .order_by(ChartLayout.updated_at.desc())
    )).all()


@router.post("/layouts", response_model=ChartLayoutResponse, status_code=status.HTTP_201_CREATED)
async def save_chart_layout(
    body: ChartLayoutCreate,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    row = ChartLayout(owner_id=user.id, name=body.name.strip(), config=body.config)
    if not row.name:
        raise HTTPException(422, "Layout name cannot be empty")
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.put("/layouts/{layout_id}", response_model=ChartLayoutResponse)
async def update_chart_layout(
    layout_id: UUID,
    body: ChartLayoutUpdate,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    row = await db.scalar(select(ChartLayout).where(
        ChartLayout.id == layout_id, ChartLayout.owner_id == user.id,
    ))
    if row is None:
        raise HTTPException(404, "Chart layout not found")
    if body.name is not None:
        row.name = body.name.strip()
        if not row.name:
            raise HTTPException(422, "Layout name cannot be empty")
    if body.config is not None:
        row.config = body.config
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/layouts/{layout_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chart_layout(
    layout_id: UUID,
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    row = await db.scalar(select(ChartLayout).where(
        ChartLayout.id == layout_id, ChartLayout.owner_id == user.id,
    ))
    if row is None:
        raise HTTPException(404, "Chart layout not found")
    await db.delete(row)
    await db.commit()
    return None
