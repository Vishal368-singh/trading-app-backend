
from decimal import Decimal
from sqlalchemy import func,select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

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

    #equity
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

    # F&O
    async def fetch_fo_instruments(self):
        raw_data = await self.client.download()

        instruments = AngelOneInstrumentNormalizer.normalize_fo(
            raw_data
        )

        return {
            "provider": "angel_one",
            "total_raw_records": len(raw_data),
            "total_fo_instruments": len(instruments),
            "instruments": instruments,
        }
    
    async def save_fo_instruments(
        self,
        instruments: list,
    ) -> int:

        if not instruments:
            return 0

        total_processed = 0

        try:
            for start in range(0, len(instruments), self.BATCH_SIZE):

                batch = instruments[
                    start:start + self.BATCH_SIZE
                ]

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

                        # Derivative-specific fields
                        "expiry_date": instrument.expiry_date,
                        "strike_price": instrument.strike_price,
                        "option_type": instrument.option_type,
                        "underlying_symbol": instrument.underlying_symbol,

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

                        # Update derivative-specific fields
                        "expiry_date": statement.excluded.expiry_date,
                        "strike_price": statement.excluded.strike_price,
                        "option_type": statement.excluded.option_type,
                        "underlying_symbol": statement.excluded.underlying_symbol,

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
   

    async def sync_fo_instruments(self):
        result = await self.fetch_fo_instruments()

        saved_count = await self.save_fo_instruments(
            result["instruments"]
        )

        return {
            "provider": result["provider"],
            "total_raw_records": result["total_raw_records"],
            "total_fo_instruments": result["total_fo_instruments"],
            "total_saved_or_updated": saved_count,
        }

    # =========================
    # DATABASE READ APIs
    # =========================

    async def get_instrument_summary(self):

        async def get_count(segment: str):
            query = select(func.count(Instrument.id)).where(
                Instrument.provider == "angel_one",
                Instrument.segment == segment,
                Instrument.is_active == True,
            )

            result = await self.db.execute(query)
            return result.scalar_one()

        equity = await get_count("EQUITY")
        fo = await get_count("FO")
        commodity = await get_count("COMMODITY")

        return {
            "equity": equity,
            "fo": fo,
            "commodity": commodity,
            "total": equity + fo + commodity,
        }

    async def get_instruments(
        self,
        segment: str,
        page: int = 1,
        page_size: int = 50,
        exchange: str | None = None,
        instrument_type: str | None = None,
        search: str | None = None,
        underlying_symbol: str | None = None,
        expiry_date=None,
        option_type: str | None = None,
    ):

        filters = [
            Instrument.provider == "angel_one",
            Instrument.segment == segment,
            Instrument.is_active == True,
        ]

        if exchange:
            filters.append(
                Instrument.exchange == exchange.upper()
            )

        if instrument_type:
            filters.append(
                Instrument.instrument_type == instrument_type.upper()
            )

        if search:
            filters.append(
                Instrument.trading_symbol.ilike(f"%{search}%")
            )

        if underlying_symbol:
            filters.append(
                Instrument.underlying_symbol.ilike(
                    f"%{underlying_symbol}%"
                )
            )

        if expiry_date:
            filters.append(
                Instrument.expiry_date == expiry_date
            )

        if option_type:
            filters.append(
                Instrument.option_type == option_type.upper()
            )

        # Total matching records
        count_query = (
            select(func.count(Instrument.id))
            .where(*filters)
        )

        count_result = await self.db.execute(count_query)
        total = count_result.scalar_one()

        # Paginated records
        offset = (page - 1) * page_size

        data_query = (
            select(Instrument)
            .where(*filters)
            .order_by(
                Instrument.trading_symbol.asc()
            )
            .offset(offset)
            .limit(page_size)
        )

        result = await self.db.execute(data_query)
        instruments = result.scalars().all()

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "data": instruments,
        }

    async def get_instrument_by_id(self, instrument_id: UUID):

        query = select(Instrument).where(
            Instrument.id == instrument_id,
            Instrument.provider == "angel_one",
            Instrument.is_active == True,
        )

        result = await self.db.execute(query)

        return result.scalar_one_or_none()