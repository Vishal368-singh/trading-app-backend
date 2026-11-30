
from typing import Any

from app.modules.ra.providers.base import MarketDataProvider


class MockMarketDataProvider(MarketDataProvider):

    async def get_instruments(self) -> list[dict[str, Any]]:
        return [
            {
                "symbol": "RELIANCE",
                "name": "Reliance Industries",
                "exchange": "NSE",
                "segment": "EQUITY",
                "instrument_type": "EQ",
                "token": "MOCK001",
            },
            {
                "symbol": "TCS",
                "name": "Tata Consultancy Services",
                "exchange": "NSE",
                "segment": "EQUITY",
                "instrument_type": "EQ",
                "token": "MOCK002",
            },
            {
                "symbol": "INFY",
                "name": "Infosys",
                "exchange": "NSE",
                "segment": "EQUITY",
                "instrument_type": "EQ",
                "token": "MOCK003",
            },
        ]

    async def get_historical_candles(
        self,
        symbol: str,
        exchange: str,
        interval: str,
        from_date: str,
        to_date: str,
    ) -> list[dict[str, Any]]:

        # Mock data for development only
        return [
            {
                "timestamp": "2026-11-25T09:15:00+05:30",
                "open": 1400.00,
                "high": 1415.00,
                "low": 1395.00,
                "close": 1410.00,
                "volume": 125000,
            },
            {
                "timestamp": "2026-11-25T09:30:00+05:30",
                "open": 1410.00,
                "high": 1420.00,
                "low": 1405.00,
                "close": 1418.00,
                "volume": 98000,
            },
            {
                "timestamp": "2026-11-25T09:45:00+05:30",
                "open": 1418.00,
                "high": 1425.00,
                "low": 1412.00,
                "close": 1416.00,
                "volume": 112000,
            },
            {
                "timestamp": "2026-11-25T10:00:00+05:30",
                "open": 1416.00,
                "high": 1430.00,
                "low": 1414.00,
                "close": 1428.00,
                "volume": 156000,
            },
            {
                "timestamp": "2026-11-25T10:15:00+05:30",
                "open": 1428.00,
                "high": 1432.00,
                "low": 1420.00,
                "close": 1425.00,
                "volume": 87000,
            },
        ]
