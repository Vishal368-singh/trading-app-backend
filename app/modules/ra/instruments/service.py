
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.instruments.master_client import (
    AngelOneInstrumentMasterClient,
)
from app.modules.ra.instruments.normalizer import (
    AngelOneInstrumentNormalizer,
)
from app.modules.ra.instruments.models import Instrument


class InstrumentMasterService:

    BATCH_SIZE = 1000

    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = AngelOneInstrumentMasterClient()

    async def fetch_equity_instruments(self):
        raw_data = await self.client.download()

        instruments = AngelOneInstrumentNormalizer.normalize_equity(
            raw_data
        )

        return {
            "provider": "angel_one",
            "total_raw_records": len(raw_data),
            "total_equity_instruments": len(instruments),
            "instruments": instruments,
        }

    async def save_equity_instruments(
        self,
        instruments: list,
    ) -> int:
        if not instruments:
            return 0

        total_processed = 0

        try:
            for start in range(0, len(instruments), self.BATCH_SIZE):
                batch = instruments[start:start + self.BATCH_SIZE]

                records = []

                for instrument in batch:
                    records.append({
                        "provider": instrument.provider,
                        "provider_token": instrument.provider_token,
                        "exchange": instrument.exchange,
                        "symbol": instrument.symbol,
                        "trading_symbol": instrument.trading_symbol,
                        "name": instrument.name,
                        "segment": instrument.segment,
                        "instrument_type": instrument.instrument_type,
                        "series": instrument.series,
                        "lot_size": instrument.lot_size,
                        "tick_size": Decimal(instrument.raw_tick_size),
                        "raw_data": instrument.raw_data,
                        "is_active": True,
                        "updated_at": func.now(),
                    })

                statement = insert(Instrument).values(records)

                statement = statement.on_conflict_do_update(
                    constraint="uq_instrument_provider_exchange_token",
                    set_={
                        "symbol": statement.excluded.symbol,
                        "trading_symbol": statement.excluded.trading_symbol,
                        "name": statement.excluded.name,
                        "segment": statement.excluded.segment,
                        "instrument_type": statement.excluded.instrument_type,
                        "series": statement.excluded.series,
                        "lot_size": statement.excluded.lot_size,
                        "tick_size": statement.excluded.tick_size,
                        "raw_data": statement.excluded.raw_data,
                        "is_active": True,
                        "updated_at": func.now(),
                    },
                )

                result = await self.db.execute(statement)
                total_processed += result.rowcount or 0

            await self.db.commit()

        except Exception:
            await self.db.rollback()
            raise

        return total_processed

    async def sync_equity_instruments(self):
        result = await self.fetch_equity_instruments()

        saved_count = await self.save_equity_instruments(
            result["instruments"]
        )

        return {
            "provider": result["provider"],
            "total_raw_records": result["total_raw_records"],
            "total_equity_instruments": result["total_equity_instruments"],
            "total_saved_or_updated": saved_count,
        }
