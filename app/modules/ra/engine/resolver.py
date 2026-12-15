"""Finds the right rows in the instruments table."""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.instruments.models import Instrument

FUTURE_TYPES = {"FO": ("FUTIDX", "FUTSTK"), "COMMODITY": ("FUTCOM",)}
OPTION_TYPES = {"FO": ("OPTIDX", "OPTSTK"), "COMMODITY": ("OPTFUT",)}
EXCHANGE = {"FO": "NFO", "COMMODITY": "MCX"}


def _base():
    return [Instrument.provider == "angel_one", Instrument.is_active.is_(True)]


async def equity(db: AsyncSession, symbol: str) -> Instrument | None:
    stmt = select(Instrument).where(
        *_base(),
        Instrument.exchange == "NSE",
        Instrument.segment == "EQUITY",
        # The instrument master uses the -EQ suffix for most cash equities,
        # but valid cash rows also appear without a suffix and are normalized
        # as REGULAR. Accept both forms so those rows can drive RA signals.
        Instrument.series.in_(("EQ", "REGULAR")),
        Instrument.symbol == symbol,
    ).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def near_future(
    db: AsyncSession, segment: str, underlying: str, today: date, min_days: int = 3
) -> Instrument | None:
    stmt = (
        select(Instrument)
        .where(
            *_base(),
            Instrument.exchange == EXCHANGE[segment],
            Instrument.segment == segment,
            Instrument.instrument_type.in_(FUTURE_TYPES[segment]),
            func.upper(Instrument.underlying_symbol) == underlying.upper(),
            Instrument.expiry_date >= today + timedelta(days=min_days),
        )
        .order_by(Instrument.expiry_date.asc())
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def atm_option(
    db: AsyncSession,
    segment: str,
    underlying: str,
    option_type: str,
    price: float,
    today: date,
    min_days: int = 1,
) -> Instrument | None:
    """Nearest expiry (not expiring today), strike closest to `price`."""
    conditions = [
        *_base(),
        Instrument.exchange == EXCHANGE[segment],
        Instrument.segment == segment,
        Instrument.instrument_type.in_(OPTION_TYPES[segment]),
        func.upper(Instrument.underlying_symbol) == underlying.upper(),
        Instrument.option_type == option_type,
        Instrument.expiry_date >= today + timedelta(days=min_days),
    ]
    expiry = (
        await db.execute(select(func.min(Instrument.expiry_date)).where(*conditions))
    ).scalar_one_or_none()
    if expiry is None:
        return None

    stmt = (
        select(Instrument)
        .where(*conditions, Instrument.expiry_date == expiry)
        .order_by(func.abs(Instrument.strike_price - Decimal(str(price))))
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()
