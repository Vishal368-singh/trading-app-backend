import csv
import io
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.portfolio_journal.models import JournalNote
from app.modules.portfolio_journal.schemas import JournalNoteWrite
from app.modules.portfolio_journal.service import delete_note, journal_overview, list_notes, save_note
from app.modules.paper_trading.models import PaperAccount, PaperFill
from app.modules.ra.instruments.models import Instrument
from app.modules.users.models import User

router = APIRouter(tags=["S16 Portfolio Journal"])


@router.get("/portfolio/journal/overview")
async def overview(period: str = Query("daily", pattern="^(daily|weekly|monthly)$"), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await journal_overview(db, user.id, period)


@router.get("/portfolio/journal/export.csv")
async def export_journal(period: str = Query("daily", pattern="^(daily|weekly|monthly)$"), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await journal_overview(db, user.id, period)
    stream = io.StringIO(); writer = csv.writer(stream)
    writer.writerow(["period", "realized_pnl_inr", "fills"])
    for row in result["periods"]: writer.writerow([row["period"], row["realized_pnl"], row["fills"]])
    writer.writerow([]); writer.writerow(["assumption", "value"])
    for key, value in result["assumptions"].items(): writer.writerow([key, value])
    return Response(stream.getvalue(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=paper-journal-{period}.csv"})


@router.get("/portfolio/journal/fills.csv")
async def export_fill_history(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    account = await db.scalar(select(PaperAccount).where(PaperAccount.user_id == user.id))
    fills = [] if account is None else (await db.scalars(select(PaperFill).where(PaperFill.account_id == account.id).order_by(PaperFill.created_at))).all()
    instrument_ids = {fill.instrument_id for fill in fills}
    instruments = {row.id: row for row in (await db.scalars(select(Instrument).where(Instrument.id.in_(instrument_ids) if instrument_ids else False))).all()}
    notes = (await db.scalars(select(JournalNote).where(JournalNote.user_id == user.id))).all()
    note_by_fill = {note.fill_id: note for note in notes if note.fill_id}
    stream = io.StringIO(); writer = csv.writer(stream)
    writer.writerow(["timestamp_utc", "fill_id", "instrument", "side", "quantity", "price_inr", "realized_pnl_inr", "strategy", "tags", "notes"])
    for fill in fills:
        note = note_by_fill.get(fill.id)
        writer.writerow([fill.created_at.isoformat(), fill.id, instruments[fill.instrument_id].symbol if fill.instrument_id in instruments else fill.instrument_id, fill.side, fill.quantity, fill.price, fill.realized_pnl, note.strategy if note else "", ",".join(note.tags) if note else "", note.notes if note else ""])
    return Response(stream.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=paper-fill-history.csv"})


@router.get("/portfolio/journal/notes")
async def notes(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = await list_notes(db, user.id)
    return {"data": [{"id": n.id, "fill_id": n.fill_id, "strategy": n.strategy, "notes": n.notes, "screenshots": n.screenshots, "tags": n.tags, "created_at": n.created_at, "updated_at": n.updated_at} for n in rows]}


@router.post("/portfolio/journal/notes", status_code=201)
async def create_note(body: JournalNoteWrite, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await save_note(db, user.id, body)


@router.put("/portfolio/journal/notes/{note_id}")
async def update_note(note_id: UUID, body: JournalNoteWrite, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await save_note(db, user.id, body, note_id)


@router.delete("/portfolio/journal/notes/{note_id}", status_code=204)
async def remove_note(note_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await delete_note(db, user.id, note_id)
