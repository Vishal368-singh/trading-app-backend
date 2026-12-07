
import asyncio

from app.db.session import AsyncSessionLocal
from app.modules.ra.instruments.service import (
    InstrumentMasterService,
)

import asyncio

from app.db.session import AsyncSessionLocal, engine
from app.modules.ra.instruments.service import (
    InstrumentMasterService,
)


async def main():
    try:
        async with AsyncSessionLocal() as db:
            service = InstrumentMasterService(db)

            result = await service.sync_equity_instruments()

            print("\n--- INSTRUMENT MASTER SYNC SUMMARY ---")
            print("Provider:", result["provider"])
            print("Total raw records:", result["total_raw_records"])
            print(
                "Normalized equity instruments:",
                result["total_equity_instruments"],
            )
            print(
                "Saved or updated:",
                result["total_saved_or_updated"],
            )

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())


async def main():
    async with AsyncSessionLocal() as db:
        service = InstrumentMasterService(db)

        result = await service.sync_equity_instruments()

        print("\n--- INSTRUMENT MASTER SYNC SUMMARY ---")
        print("Provider:", result["provider"])
        print("Total raw records:", result["total_raw_records"])
        print("Normalized equity instruments:", result["total_equity_instruments"])
        print("Saved or updated:", result["total_saved_or_updated"])


if __name__ == "__main__":
    asyncio.run(main())
