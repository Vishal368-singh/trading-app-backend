
from app.core.config import settings
from app.modules.ra.providers.base import MarketDataProvider
from app.modules.ra.providers.mock import MockMarketDataProvider


def get_market_data_provider() -> MarketDataProvider:

    provider_name = settings.MARKET_DATA_PROVIDER.lower()

    if provider_name == "mock":
        return MockMarketDataProvider()

    if provider_name == "angel_one":
        raise NotImplementedError(
            "Angel One provider is not implemented yet."
        )

    raise ValueError(
        f"Unsupported market data provider: {provider_name}"
    )
