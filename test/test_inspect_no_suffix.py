
import asyncio
from collections import Counter

from app.modules.ra.instruments.master_client import (
    AngelOneInstrumentMasterClient,
)


async def main():
    client = AngelOneInstrumentMasterClient()
    records = await client.download()

    no_suffix = [
        item
        for item in records
        if item.get("exch_seg") in {"NSE", "BSE"}
        and item.get("instrumenttype") == ""
        and "-" not in str(item.get("symbol", ""))
    ]

    print("Total no-suffix records:", len(no_suffix))

    print("\n--- LOT SIZE DISTRIBUTION ---")
    print(Counter(item.get("lotsize") for item in no_suffix).most_common(20))

    print("\n--- FIRST 100 RECORDS ---")
    for item in no_suffix[:100]:
        print({
            "token": item.get("token"),
            "symbol": item.get("symbol"),
            "name": item.get("name"),
            "exchange": item.get("exch_seg"),
            "lotsize": item.get("lotsize"),
            "strike": item.get("strike"),
            "tick_size": item.get("tick_size"),
        })


if __name__ == "__main__":
    asyncio.run(main())
