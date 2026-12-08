import asyncio

from app.db.session import AsyncSessionLocal, engine
from app.modules.ra.instruments.service import InstrumentMasterService


async def main():
    async with AsyncSessionLocal() as db:

        service = InstrumentMasterService(db)

        result = await service.sync_fo_instruments()

        print("\n--- F&O SYNC SUMMARY ---")
        print("Provider:", result["provider"])
        print("Raw records:", result["total_raw_records"])
        print("Normalized:", result["total_fo_instruments"])
        print("Saved/Updated:", result["total_saved_or_updated"])


if __name__ == "__main__":
    asyncio.set_event_loop_policy(
        asyncio.WindowsSelectorEventLoopPolicy()
    )
    asyncio.run(main())