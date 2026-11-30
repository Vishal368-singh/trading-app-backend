
import asyncio

from app.modules.ra.providers.factory import get_market_data_provider


async def main():
    provider = get_market_data_provider()

    instruments = await provider.get_instruments()

    print("\n--- MOCK INSTRUMENTS ---")
    for instrument in instruments:
        print(instrument)

    candles = await provider.get_historical_candles(
        symbol="RELIANCE",
        exchange="NSE",
        interval="15minute",
        from_date="2026-11-25",
        to_date="2026-11-25",
    )

    print("\n--- MOCK CANDLES ---")
    for candle in candles:
        print(candle)

    await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
