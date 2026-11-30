
from abc import ABC, abstractmethod
from typing import Any


class MarketDataProvider(ABC):
    """
    Common interface for all market data providers.
    Every provider must implement these methods.
    """

    @abstractmethod
    async def get_instruments(self) -> list[dict[str, Any]]:
        """Fetch instrument master."""
        pass

    @abstractmethod
    async def get_historical_candles(
        self,
        symbol: str,
        exchange: str,
        interval: str,
        from_date: str,
        to_date: str,
    ) -> list[dict[str, Any]]:
        """Fetch historical OHLC candles."""
        pass

    async def close(self) -> None:
        """Close provider resources if required."""
        pass
