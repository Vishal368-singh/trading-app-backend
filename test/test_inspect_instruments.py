
import asyncio
from collections import Counter

from app.modules.ra.instruments.master_client import (
    AngelOneInstrumentMasterClient,
)


async def main():
    client = AngelOneInstrumentMasterClient()
    records = await client.download()

    cash_records = [
        item for item in records
        if item.get("exch_seg") in {"NSE", "BSE"}
        and item.get("instrumenttype") == ""
    ]

    suffix_counts = Counter()

    for item in cash_records:
        symbol = str(item.get("symbol", "")).strip()

        if "-" in symbol:
            suffix = symbol.rsplit("-", 1)[-1]
        else:
            suffix = "NO_SUFFIX"

        suffix_counts[suffix] += 1

    print("Total cash records:", len(cash_records))
    print("\n--- SUFFIX DISTRIBUTION ---")

    for suffix, count in suffix_counts.most_common():
        print(f"{suffix}: {count}")

    print("\n--- SAMPLE NON-EQ RECORDS ---")

    non_eq = [
        item for item in cash_records
        if not str(item.get("symbol", "")).endswith("-EQ")
    ]

    for item in non_eq[:50]:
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
