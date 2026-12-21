
from decimal import Decimal
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    String,
    Integer,
    DateTime,
    Boolean,
    Numeric,
    UniqueConstraint,
    Index,
    func,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from datetime import date

from sqlalchemy import Date

from app.db.base import Base


class Instrument(Base):
    __tablename__ = "instruments"

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "exchange",
            "provider_token",
            name="uq_instrument_provider_exchange_token",
        ),
        Index(
            "ix_instruments_exchange_symbol",
            "exchange",
            "symbol",
        ),
        Index(
            "ix_instruments_trading_symbol",
            "trading_symbol",
        ),
        Index(
            "ix_instruments_segment",
            "segment",
        ),
        Index(
            "ix_instruments_expiry",
            "expiry_date",
        ),
        Index(
            "ix_instruments_underlying",
            "underlying_symbol",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    provider: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    provider_token: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    exchange: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )

    symbol: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    trading_symbol: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    segment: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    instrument_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    series: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    lot_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    tick_size: Mapped[float] = mapped_column(
        Numeric(20, 6),
        nullable=False,
    )

    raw_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    expiry_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    strike_price: Mapped[Decimal | None] = mapped_column(
        Numeric(20, 6),
        nullable=True,
    )

    option_type: Mapped[str | None] = mapped_column(
        String(2),
        nullable=True,
    )

    underlying_symbol: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    @property
    def logo_url(self) -> str | None:
        """Return a backend-hosted logo for the instrument's underlying symbol."""
        from app.modules.ra.instruments.logos import logo_url_for

        return logo_url_for(self.segment, self.underlying_symbol, self.symbol)
