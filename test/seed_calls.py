"""
Dev-only: creates one exited NIFTY option call to test the API.
Run from the project root:  python -m app.modules.ra.instruments.seed_calls
"""
import sys, asyncio
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.db.session import get_db
from app.modules.ra.instruments.call_service import CallService
from app.modules.ra.instruments.models import Instrument



async def main():
    async for db in get_db():
        instrument = (
            await db.execute(
                select(Instrument)
                .where(Instrument.instrument_type == "OPTIDX",
                       Instrument.option_type == "PE")
                .limit(1)
            )
        ).scalar_one()

        service = CallService(db)
        now = datetime.now(timezone.utc)

        call = await service.create_call(
            segment="FO",
            strategy="Single strike option trade",
            sentiment="bearish",
            status="live",
            symbol=instrument.underlying_symbol or instrument.symbol,
            time_horizon="Intraday",
            rationale="Short reason for the call",
            recommended_at=now - timedelta(hours=5),
            price_updated_at=now,
            legs=[{
                "instrument_id": instrument.id,
                "action": "BUY",
                "entry_price": Decimal("25.00"),
                "target_price": Decimal("40.00"),
                "stop_loss": Decimal("18.00"),
                "current_price": Decimal("31.00"),
            }],
        )

        await service.exit_call(
            call.id,
            {call.legs[0].id: Decimal("41.00")},
        )
        print("created call", call.id)
        break


asyncio.run(main())