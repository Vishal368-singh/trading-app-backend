import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Call(Base):
    """One recommendation (call). Made of one or more legs."""

    __tablename__ = "calls"

    __table_args__ = (
        Index(
            "ix_calls_listing",
            "segment",
            "approval_status",
            "status",
            "recommended_at",
        ),
        Index("ix_calls_approval_created", "approval_status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    # EQUITY / FO / COMMODITY  (decides which API returns the call)
    segment: Mapped[str] = mapped_column(String(30), nullable=False)

    strategy: Mapped[str] = mapped_column(String(100), nullable=False)
    sentiment: Mapped[str] = mapped_column(String(20), nullable=False)  # bullish / bearish / neutral
    status: Mapped[str] = mapped_column(String(10), nullable=False)     # live / exited

    # pending -> approved / rejected. Only "approved" calls reach the app.
    approval_status: Mapped[str] = mapped_column(
        String(10), nullable=False, default="pending", server_default="approved"
    )
    # engine (automatic) / admin (typed in by an admin) / backfill (historical simulation)
    source: Mapped[str] = mapped_column(
        String(10), nullable=False, default="engine", server_default="engine"
    )

    symbol: Mapped[str] = mapped_column(String(100), nullable=False)
    logo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    time_horizon: Mapped[str | None] = mapped_column(String(50), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Frozen when the call is exited. For live calls they stay NULL
    # and are calculated on every read.
    pnl: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    return_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)

    price_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recommended_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    exited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    legs: Mapped[list["CallLeg"]] = relationship(
        back_populates="call",
        cascade="all, delete-orphan",
        order_by="CallLeg.sort_order",
    )


class CallLeg(Base):
    __tablename__ = "call_legs"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    call_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="CASCADE"), nullable=False, index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("instruments.id"), nullable=False, index=True
    )

    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    action: Mapped[str] = mapped_column(String(4), nullable=False)  # BUY / SELL
    lots: Mapped[int] = mapped_column(Integer, default=1, nullable=False)   # equity: share quantity

    entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    current_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)

    call: Mapped["Call"] = relationship(back_populates="legs")
    instrument: Mapped["Instrument"] = relationship()  # noqa: F821
