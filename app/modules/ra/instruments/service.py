
from decimal import Decimal
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID

from app.core.config import settings

from app.modules.ra.instruments.master_client import (
    AngelOneInstrumentMasterClient,
)
from app.modules.ra.instruments.normalizer import (
    AngelOneInstrumentNormalizer,
)
from app.modules.ra.instruments.models import Instrument


class InstrumentMasterService:

    def __init__(self, db: AsyncSession):
        self.db = db
        self.client = AngelOneInstrumentMasterClient()
        self.batch_size = settings.INSTRUMENT_MASTER_BATCH_SIZE


    async def sync_all_instruments(self) -> dict:
        """Refresh the complete Angel One snapshot atomically."""
        raw_data = await self.client.download()
        if not raw_data:
            raise ValueError("Angel One returned an empty instrument master; existing data was kept active.")

        equities = AngelOneInstrumentNormalizer.normalize_equity(raw_data)
        derivatives = AngelOneInstrumentNormalizer.normalize_fo(raw_data)
        if not equities or not derivatives:
            raise ValueError(
                "Instrument master did not contain both equity and derivative records; "
                "existing data was kept active."
            )

        instruments = [*equities, *derivatives]
        current_result = await self.db.execute(
            select(Instrument.segment, func.count(Instrument.id))
            .where(Instrument.provider == "angel_one", Instrument.is_active.is_(True))
            .group_by(Instrument.segment)
        )
        current_counts = dict(current_result.all())
        incoming_counts = {
            "EQUITY": len(equities),
            "FO": sum(item.segment == "FO" for item in derivatives),
            "COMMODITY": sum(item.segment == "COMMODITY" for item in derivatives),
        }
        for segment, current_count in current_counts.items():
            if current_count >= 100 and incoming_counts.get(segment, 0) < current_count * 0.5:
                raise ValueError(
                    f"Instrument master returned fewer than half the active {segment} rows; "
                    "existing data was kept active."
                )

        try:
            # Keep old rows for call history, but hide contracts absent from the new snapshot.
            await self.db.execute(
                update(Instrument)
                .where(Instrument.provider == "angel_one")
                .values(is_active=False)
            )

            for start in range(0, len(instruments), self.batch_size):
                batch = instruments[start : start + self.batch_size]
                records = [
                    {
                        "provider": item.provider,
                        "provider_token": item.provider_token,
                        "exchange": item.exchange,
                        "symbol": item.symbol,
                        "trading_symbol": item.trading_symbol,
                        "name": item.name,
                        "segment": item.segment,
                        "instrument_type": item.instrument_type,
                        "series": item.series,
                        "lot_size": item.lot_size,
                        "tick_size": Decimal(item.raw_tick_size),
                        "raw_data": item.raw_data,
                        "expiry_date": getattr(item, "expiry_date", None),
                        "strike_price": getattr(item, "strike_price", None),
                        "option_type": getattr(item, "option_type", None),
                        "underlying_symbol": getattr(item, "underlying_symbol", None),
                        "is_active": True,
                        "updated_at": func.now(),
                    }
                    for item in batch
                ]
                statement = insert(Instrument).values(records)
                statement = statement.on_conflict_do_update(
                    constraint="uq_instrument_provider_exchange_token",
                    set_={
                        key: getattr(statement.excluded, key)
                        for key in (
                            "symbol", "trading_symbol", "name", "segment",
                            "instrument_type", "series", "lot_size", "tick_size",
                            "raw_data", "expiry_date", "strike_price", "option_type",
                            "underlying_symbol", "is_active", "updated_at",
                        )
                    },
                )
                await self.db.execute(statement)

            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

        counts = {
            "EQUITY": len(equities),
            "FO": sum(item.segment == "FO" for item in derivatives),
            "COMMODITY": sum(item.segment == "COMMODITY" for item in derivatives),
        }
        return {
            "provider": "angel_one",
            "raw_records": len(raw_data),
            "normalized_records": len(instruments),
            "saved_or_updated": len(instruments),
            "active_by_segment": counts,
        }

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
            for start in range(0, len(instruments), self.batch_size):
                batch = instruments[start:start + self.batch_size]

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
            for start in range(0, len(instruments), self.batch_size):

                batch = instruments[
                    start:start + self.batch_size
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
            pattern = f"%{search.strip()}%"
            filters.append(
                or_(
                    Instrument.symbol.ilike(pattern),
                    Instrument.trading_symbol.ilike(pattern),
                    Instrument.name.ilike(pattern),
                )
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
