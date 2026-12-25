from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.modules.ra.instruments.models import Instrument
from app.modules.ra.engine.config import IST
from app.modules.users.models import User
from app.modules.watchlists.models import Watchlist, WatchlistItem

MAX_WATCHLISTS_PER_USER = 20
MAX_ITEMS_PER_WATCHLIST = 100


def _watchlist_query():
    return select(Watchlist).options(
        selectinload(Watchlist.items).joinedload(WatchlistItem.instrument)
    )


def _as_response(row: Watchlist) -> dict:
    items = []
    for item in row.items:
        instrument = item.instrument
        items.append({
            "id": item.id,
            "instrument_id": instrument.id,
            "symbol": instrument.symbol,
            "trading_symbol": instrument.trading_symbol,
            "name": instrument.name,
            "exchange": instrument.exchange,
            "segment": instrument.segment,
            "instrument_type": instrument.instrument_type,
            "logo_url": instrument.logo_url,
            "expiry_date": instrument.expiry_date,
            "strike_price": instrument.strike_price,
            "option_type": instrument.option_type,
            "ltp": None,
            "change": None,
            "change_pct": None,
            "sparkline": [],
            "added_at": item.created_at,
        })
    return {
        "id": row.id,
        "name": row.name,
        "item_count": len(items),
        "items": items,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


async def _load(db: AsyncSession, watchlist_id: UUID, user_id: UUID | None = None) -> Watchlist:
    stmt = _watchlist_query().where(Watchlist.id == watchlist_id)
    if user_id is not None:
        stmt = stmt.where(Watchlist.user_id == user_id)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Watchlist not found.")
    return row


async def _check_name_available(db: AsyncSession, user_id: UUID, name: str, exclude_id: UUID | None = None):
    stmt = select(Watchlist.id).where(
        Watchlist.user_id == user_id,
        func.lower(Watchlist.name) == name.casefold(),
    )
    if exclude_id is not None:
        stmt = stmt.where(Watchlist.id != exclude_id)
    if await db.scalar(stmt) is not None:
        raise HTTPException(409, "A watchlist with this name already exists.")


async def list_user_watchlists(db: AsyncSession, user_id: UUID) -> list[dict]:
    rows = (await db.execute(
        _watchlist_query().where(Watchlist.user_id == user_id)
        .order_by(Watchlist.updated_at.desc(), Watchlist.name)
    )).scalars().all()
    response = [_as_response(row) for row in rows]
    instruments = {
        item.instrument_id: item.instrument
        for row in rows
        for item in row.items
    }
    if not instruments:
        return response

    from app.modules.ra.engine.service import get_engine

    client = get_engine().client
    if not client.settings.configured:
        return response

    wanted: dict[str, list[str]] = {}
    for instrument in instruments.values():
        wanted.setdefault(instrument.exchange, []).append(str(instrument.provider_token))

    # The ORM rows are fully loaded above; release the DB connection while the
    # provider requests run, since quote and candle calls can take several seconds.
    await db.commit()
    try:
        quotes = await client.quote_snapshot(wanted)
    except Exception:
        quotes = {}

    now = datetime.now(IST)
    start = now - timedelta(days=7)
    for instrument_id, instrument in instruments.items():
        key = (instrument.exchange, str(instrument.provider_token))
        quote = quotes.get(key, {})
        ltp = _number(quote.get("ltp"))
        previous_close = _number(quote.get("close"))
        change = (ltp - previous_close) if ltp is not None and previous_close else _number(quote.get("net_change"))
        change_pct = (
            change / previous_close * 100
            if change is not None and previous_close
            else _number(quote.get("percent_change"))
        )
        sparkline: list[float] = []
        try:
            candles = await client.candles(
                instrument.exchange, str(instrument.provider_token),
                "FIVE_MINUTE", start, now,
            )
            if candles:
                last_session = candles[-1].ts.astimezone(IST).date()
                sparkline = [
                    float(candle.close) for candle in candles
                    if candle.ts.astimezone(IST).date() == last_session
                ][-60:]
        except Exception:
            # Price cards still render when historical candles are unavailable.
            sparkline = []
        for watchlist in response:
            for item in watchlist["items"]:
                if item["instrument_id"] == instrument_id:
                    item["ltp"] = ltp
                    item["change"] = change
                    item["change_pct"] = change_pct
                    item["sparkline"] = sparkline
    return response


def _number(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def create_watchlist(db: AsyncSession, user_id: UUID, name: str) -> dict:
    count = await db.scalar(select(func.count(Watchlist.id)).where(Watchlist.user_id == user_id))
    if (count or 0) >= MAX_WATCHLISTS_PER_USER:
        raise HTTPException(409, f"You can have at most {MAX_WATCHLISTS_PER_USER} watchlists.")
    await _check_name_available(db, user_id, name)
    row = Watchlist(user_id=user_id, name=name)
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "A watchlist with this name already exists.") from exc
    return _as_response(await _load(db, row.id))


async def rename_watchlist(db: AsyncSession, watchlist_id: UUID, name: str, user_id: UUID | None = None) -> dict:
    row = await _load(db, watchlist_id, user_id)
    await _check_name_available(db, row.user_id, name, row.id)
    row.name = name
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "A watchlist with this name already exists.") from exc
    return _as_response(await _load(db, row.id, user_id))


async def delete_watchlist(db: AsyncSession, watchlist_id: UUID, user_id: UUID | None = None) -> None:
    row = await _load(db, watchlist_id, user_id)
    await db.delete(row)
    await db.commit()


async def add_item(db: AsyncSession, watchlist_id: UUID, instrument_id: UUID, user_id: UUID | None = None) -> dict:
    row = await _load(db, watchlist_id, user_id)
    if len(row.items) >= MAX_ITEMS_PER_WATCHLIST:
        raise HTTPException(409, f"A watchlist can have at most {MAX_ITEMS_PER_WATCHLIST} instruments.")
    instrument = await db.scalar(select(Instrument).where(
        Instrument.id == instrument_id, Instrument.is_active.is_(True)
    ))
    if instrument is None:
        raise HTTPException(404, "Active instrument not found.")
    if any(item.instrument_id == instrument_id for item in row.items):
        raise HTTPException(409, "This instrument is already in the watchlist.")
    row.items.append(WatchlistItem(instrument_id=instrument_id))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "This instrument is already in the watchlist.") from exc
    return _as_response(await _load(db, row.id, user_id))


async def remove_item(db: AsyncSession, watchlist_id: UUID, instrument_id: UUID, user_id: UUID | None = None) -> dict:
    row = await _load(db, watchlist_id, user_id)
    item = next((item for item in row.items if item.instrument_id == instrument_id), None)
    if item is None:
        raise HTTPException(404, "Instrument is not in this watchlist.")
    await db.delete(item)
    await db.commit()
    return _as_response(await _load(db, row.id, user_id))


async def list_admin_watchlists(db: AsyncSession, search: str | None, page: int, page_size: int):
    stmt = _watchlist_query().options(joinedload(Watchlist.user))
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.join(User, Watchlist.user_id == User.id).where(
            (User.email.ilike(pattern)) | (User.full_name.ilike(pattern))
        )
    count_stmt = select(func.count(Watchlist.id)).join(User, Watchlist.user_id == User.id)
    if search:
        pattern = f"%{search.strip()}%"
        count_stmt = count_stmt.where((User.email.ilike(pattern)) | (User.full_name.ilike(pattern)))
    total = await db.scalar(count_stmt) or 0
    rows = (await db.execute(
        stmt.order_by(Watchlist.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )).scalars().unique().all()
    data = []
    for row in rows:
        data.append({
            **_as_response(row),
            "user_id": row.user_id,
            "user_name": row.user.full_name,
            "user_email": row.user.email,
        })
    return {"total": total, "page": page, "page_size": page_size, "data": data}
