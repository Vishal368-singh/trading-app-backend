from datetime import datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.portfolio_journal.models import JournalNote
from app.modules.paper_trading.models import PaperAccount, PaperFill, PaperPosition
from app.modules.paper_trading.service import margin_rate
from app.modules.ra.instruments.models import Instrument


async def _account(db: AsyncSession, user_id: UUID) -> PaperAccount:
    account = await db.scalar(select(PaperAccount).where(PaperAccount.user_id == user_id))
    if account is None:
        raise HTTPException(404, "Paper account not found")
    return account


async def journal_overview(db: AsyncSession, user_id: UUID, period: str) -> dict:
    if period not in {"daily", "weekly", "monthly"}:
        raise HTTPException(422, "period must be daily, weekly, or monthly")
    account = await _account(db, user_id)
    fills = (await db.scalars(select(PaperFill).where(PaperFill.account_id == account.id).order_by(PaperFill.created_at))).all()
    instruments = {x.id: x for x in (await db.scalars(select(Instrument).where(Instrument.id.in_({f.instrument_id for f in fills}) if fills else False))).all()}
    notes = (await db.scalars(select(JournalNote).where(JournalNote.user_id == user_id))).all()
    by_fill = {n.fill_id: n for n in notes if n.fill_id}
    buckets: dict[str, dict] = {}
    cumulative = Decimal("0")
    peak = Decimal("0")
    max_drawdown = Decimal("0")
    losses = max_losses = 0
    instrument_pnl: dict[str, Decimal] = {}
    strategy_pnl: dict[str, Decimal] = {}
    for fill in fills:
        stamp = fill.created_at
        if period == "daily": key = stamp.strftime("%Y-%m-%d")
        elif period == "weekly": key = f"{stamp.isocalendar().year}-W{stamp.isocalendar().week:02d}"
        else: key = stamp.strftime("%Y-%m")
        row = buckets.setdefault(key, {"period": key, "realized_pnl": Decimal("0"), "fills": 0})
        row["realized_pnl"] += fill.realized_pnl
        row["fills"] += 1
        cumulative += fill.realized_pnl
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)
        losses = losses + 1 if fill.realized_pnl < 0 else 0
        max_losses = max(max_losses, losses)
        name = instruments.get(fill.instrument_id).symbol if fill.instrument_id in instruments else str(fill.instrument_id)
        instrument_pnl[name] = instrument_pnl.get(name, Decimal("0")) + fill.realized_pnl
        note = by_fill.get(fill.id)
        strategy = note.strategy if note and note.strategy else "Unassigned"
        strategy_pnl[strategy] = strategy_pnl.get(strategy, Decimal("0")) + fill.realized_pnl
    positions = (await db.scalars(select(PaperPosition).where(PaperPosition.account_id == account.id, PaperPosition.signed_quantity != 0))).all()
    used = Decimal("0")
    for p in positions:
        inst = instruments.get(p.instrument_id)
        if inst:
            rate = margin_rate(inst, "BUY" if p.signed_quantity > 0 else "SELL")
            used += (p.last_price or p.average_price) * abs(p.signed_quantity) * rate
    unrealized = sum(((p.last_price or p.average_price) - p.average_price) * p.signed_quantity for p in positions)
    realized = sum((f.realized_pnl for f in fills), Decimal("0"))
    return {"period": period, "currency": "INR", "assumptions": {"source": "paper fills and marked paper positions", "realized_pnl": "fill-level realized P&L, before fees and taxes", "unrealized_pnl": "current simulated mark-to-average P&L", "time_basis": "UTC", "risk_usage": "same simulated margin model as paper trading"}, "periods": list(buckets.values()), "total_realized_pnl": realized, "unrealized_pnl": unrealized, "total_simulated_pnl": realized + unrealized, "max_drawdown": max_drawdown, "consecutive_losses": max_losses, "simulated_risk_used": used, "instrument_attribution": [{"instrument": k, "realized_pnl": v} for k, v in instrument_pnl.items()], "strategy_attribution": [{"strategy": k, "realized_pnl": v} for k, v in strategy_pnl.items()]}


async def list_notes(db: AsyncSession, user_id: UUID) -> list[JournalNote]:
    return list((await db.scalars(select(JournalNote).where(JournalNote.user_id == user_id).order_by(JournalNote.created_at.desc()))).all())


async def save_note(db: AsyncSession, user_id: UUID, body, note_id: UUID | None = None) -> JournalNote:
    if body.fill_id:
        account = await _account(db, user_id)
        if not await db.scalar(select(PaperFill.id).where(PaperFill.id == body.fill_id, PaperFill.account_id == account.id)):
            raise HTTPException(404, "Paper fill not found")
    note = await db.scalar(select(JournalNote).where(JournalNote.id == note_id, JournalNote.user_id == user_id)) if note_id else None
    if note_id and note is None: raise HTTPException(404, "Journal note not found")
    if note is None:
        note = JournalNote(user_id=user_id)
        db.add(note)
    for field in ("fill_id", "strategy", "notes", "screenshots", "tags"): setattr(note, field, getattr(body, field))
    await db.commit(); await db.refresh(note)
    return note


async def delete_note(db: AsyncSession, user_id: UUID, note_id: UUID) -> None:
    note = await db.scalar(select(JournalNote).where(JournalNote.id == note_id, JournalNote.user_id == user_id))
    if note is None: raise HTTPException(404, "Journal note not found")
    await db.delete(note); await db.commit()


