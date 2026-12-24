import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.modules.charts import router as charts_router
from app.modules.charts.service import INTERVALS, calculate_indicators
from app.modules.ra.engine.angel_client import Candle


def test_chart_indicator_calculation_returns_aligned_series():
    now = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    candles = [Candle(now, 10 + i, 12 + i, 9 + i, 11 + i, 100 + i) for i in range(30)]
    result = calculate_indicators(candles, {"SMA", "EMA", "RSI", "MACD", "VWAP", "VOLUME"})
    assert len(result["sma_20"]) == 30
    assert result["sma_20"][:19] == [None] * 19
    assert result["sma_20"][19] == 20.5
    assert result["ema_20"][19] is not None
    assert result["rsi_14"][14] == 100
    assert len(result["macd"]["histogram"]) == 30
    assert len(result["vwap"]) == 30
    assert result["volume"][-1] == 129


def test_chart_candle_route_fetches_provider_data_and_indicators(monkeypatch):
    instrument = SimpleNamespace(
        id=uuid4(), provider_token="token", exchange="NSE", segment="EQUITY",
        trading_symbol="TEST-EQ",
    )
    requested = []

    async def load_instrument(_db, _user, instrument_id):
        assert instrument_id == instrument.id
        return instrument

    class FakeClient:
        settings = SimpleNamespace(configured=True)

        async def candles(self, exchange, token, interval, start, end):
            requested.append((exchange, token, interval))
            return [Candle(datetime(2026, 12, 23, 10, tzinfo=timezone.utc), 10, 12, 9, 11, 500)]

    class FakeDB:
        async def commit(self):
            pass

    monkeypatch.setattr(charts_router, "load_chart_instrument", load_instrument)
    monkeypatch.setattr(charts_router, "get_engine", lambda: SimpleNamespace(client=FakeClient()))
    user = SimpleNamespace(id=uuid4())

    async def check():
        response = await charts_router.get_chart_candles(
            instrument.id, "1m", "candlestick", None, None, "VWAP,VOLUME",
            user=user, db=FakeDB(),
        )
        assert response["interval"] == "1m"
        assert response["candles"][0]["close"] == 11
        assert response["indicators"]["volume"] == [500.0]
        assert response["data_status"] == "available"
        assert response["data_freshness"]["last_candle_at"] is not None

    asyncio.run(check())
    assert requested[0][2] == INTERVALS["1m"] == "ONE_MINUTE"


def test_chart_route_explains_empty_provider_candle_results(monkeypatch):
    instrument = SimpleNamespace(
        id=uuid4(), provider_token="token", exchange="BSE", segment="EQUITY",
        trading_symbol="NO-TRADES",
    )

    async def load_instrument(_db, _user, _instrument_id):
        return instrument

    class FakeClient:
        settings = SimpleNamespace(configured=True)

        async def candles(self, *_args):
            return []

    class FakeDB:
        async def commit(self):
            pass

    monkeypatch.setattr(charts_router, "load_chart_instrument", load_instrument)
    monkeypatch.setattr(charts_router, "get_engine", lambda: SimpleNamespace(client=FakeClient()))

    async def check():
        response = await charts_router.get_chart_candles(
            instrument.id, "1d", "candlestick", None, None, "",
            user=SimpleNamespace(id=uuid4()), db=FakeDB(),
        )
        assert response["candles"] == []
        assert response["data_status"] == "no_data"
        assert "no historical candles" in response["data_message"]

    asyncio.run(check())
