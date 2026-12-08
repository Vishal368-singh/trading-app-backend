import asyncio

from app.db.session import AsyncSessionLocal, engine
from app.modules.ra.instruments.service import InstrumentMasterService


async def main():
    try:
        async with AsyncSessionLocal() as db:
            service = InstrumentMasterService(db)
            result = await service.sync_equity_instruments()

            

            print("\n--- INSTRUMENT MASTER SYNC SUMMARY ---")
            print(f"Provider: {result['provider']}")
            print(f"Total raw records: {result['total_raw_records']}")
            print(
                f"Normalized equity instruments: "
                f"{result['total_equity_instruments']}"
            )
            print(
                f"Saved or updated: "
                f"{result['total_saved_or_updated']}"
            )

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.set_event_loop_policy(
        asyncio.WindowsSelectorEventLoopPolicy()
    )
    asyncio.run(main())