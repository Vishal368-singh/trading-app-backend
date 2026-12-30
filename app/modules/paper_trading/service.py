from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.engine.angel_client import AngelOneError
from app.modules.ra.engine.service import get_engine
from app.modules.ra.instruments.models import Instrument
from app.modules.paper_trading.models import PaperAccount, PaperAuditEvent, PaperFill, PaperOrder, PaperPosition
from app.modules.alerts.models import AlertDelivery, AlertEvent, AlertRule, AlertSettings
from app.modules.alerts.channels import DELIVERY_PROVIDERS, UnconfiguredProvider, is_quiet

INITIAL_BALANCE = Decimal("1000000.00")
SUPPORTED_SEGMENTS = {"EQUITY", "FO", "COMMODITY"}
STATUS_OPEN = {"PENDING"}


def margin_rate(instrument: Instrument, side: str) -> Decimal:
    """Simple disclosed virtual margin model; this is not broker margin."""
    segment = instrument.segment.upper()
    if segment == "EQUITY":
        return Decimal("1.00")
    if segment == "COMMODITY":
        return Decimal("0.25")
    if segment == "FO":
        is_option = bool(instrument.option_type) or "OPT" in instrument.instrument_type.upper()
        if is_option and side == "BUY":
            return Decimal("1.00")
        return Decimal("0.20")
    raise ValueError("Unsupported instrument segment")


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _validate_tick(value: Decimal | None, tick_size: Any, field: str) -> None:
    if value is None:
        return
    tick = _decimal(tick_size)
    if tick > 0 and value % tick != 0:
        raise HTTPException(422, f"{field} must be a multiple of the instrument tick size ({tick})")


def _realized_for_fill(old_quantity: int, old_average: Decimal, side: str, quantity: int, price: Decimal) -> Decimal:
    delta = quantity if side == "BUY" else -quantity
    if old_quantity == 0 or (old_quantity > 0) == (delta > 0):
        return Decimal("0")
    closed = min(abs(old_quantity), abs(delta))
    direction = Decimal("1") if old_quantity > 0 else Decimal("-1")
    return (price - old_average) * closed * direction


async def get_account(db: AsyncSession, user_id: UUID, *, create: bool = True) -> PaperAccount:
    account = await db.scalar(select(PaperAccount).where(PaperAccount.user_id == user_id).with_for_update())
    if account is not None:
        return account
    if not create:
        raise HTTPException(404, "Paper account not found")
    account = PaperAccount(user_id=user_id, cash_balance=INITIAL_BALANCE)
    db.add(account)
    try:
        await db.commit()
        await db.refresh(account)
    except IntegrityError:
        await db.rollback()
        account = await db.scalar(select(PaperAccount).where(PaperAccount.user_id == user_id))
        if account is None:
            raise
    return account


async def get_instrument(db: AsyncSession, instrument_id: UUID) -> Instrument:
    instrument = await db.scalar(select(Instrument).where(
        Instrument.id == instrument_id,
        Instrument.provider == "angel_one",
        Instrument.is_active.is_(True),
    ))
    if instrument is None:
        raise HTTPException(404, "Active instrument not found")
    if instrument.segment.upper() not in SUPPORTED_SEGMENTS:
        raise HTTPException(422, "This instrument segment is not supported for paper trading")
    return instrument


async def _market_prices(instruments: list[Instrument]) -> dict[UUID, Decimal]:
    engine = get_engine()
    if not engine.client.settings.configured:
        raise HTTPException(503, "Live quote data is unavailable: Angel One credentials are not configured")
    wanted: dict[str, list[str]] = {}
    for instrument in instruments:
        wanted.setdefault(instrument.exchange, []).append(str(instrument.provider_token))
    try:
        quotes = await engine.client.ltp(wanted)
    except AngelOneError as exc:
        raise HTTPException(502, "Market quote request failed; no paper order was sent") from exc
    prices = {}
    for instrument in instruments:
        value = quotes.get((instrument.exchange, str(instrument.provider_token)))
        if value is not None and _decimal(value) > 0:
            prices[instrument.id] = _decimal(value)
    return prices


async def _margin_used(db: AsyncSession, account_id: UUID) -> Decimal:
    positions = (await db.scalars(select(PaperPosition).where(
        PaperPosition.account_id == account_id, PaperPosition.signed_quantity != 0,
    ))).all()
    instruments = {row.id: row for row in (await db.scalars(select(Instrument).where(
        Instrument.id.in_([position.instrument_id for position in positions]) if positions else False
    ))).all()}
    total = Decimal("0")
    for position in positions:
        instrument = instruments.get(position.instrument_id)
        if instrument is None:
            continue
        price = position.last_price or position.average_price
        rate = margin_rate(instrument, "BUY" if position.signed_quantity > 0 else "SELL")
        total += price * abs(position.signed_quantity) * rate
    pending = (await db.scalars(select(PaperOrder.margin_reserved).where(
        PaperOrder.account_id == account_id, PaperOrder.status == "PENDING",
    ))).all()
    return total + sum((value or Decimal("0") for value in pending), Decimal("0"))


async def account_summary(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    account = await get_account(db, user_id)
    await db.flush()
    positions = (await db.scalars(select(PaperPosition).where(
        PaperPosition.account_id == account.id, PaperPosition.signed_quantity != 0,
    ))).all()
    unrealized = Decimal("0")
    for position in positions:
        mark = position.last_price or position.average_price
        unrealized += (mark - position.average_price) * position.signed_quantity
    used = await _margin_used(db, account.id)
    return {
        "id": account.id,
        "currency": "INR",
        "initial_balance": INITIAL_BALANCE,
        "cash_balance": account.cash_balance,
        "available_cash": account.cash_balance - used,
        "simulated_margin_used": used,
        "unrealized_pnl": unrealized,
        "simulated_fees": Decimal("0"),
        "account_equity": account.cash_balance + unrealized,
        "open_positions": len(positions),
        "pending_orders": await db.scalar(select(func.count(PaperOrder.id)).where(
            PaperOrder.account_id == account.id, PaperOrder.status == "PENDING",
        )) or 0,
        "margin_model": {
            "EQUITY": "100% notional",
            "FO_FUTURE": "20% notional",
            "FO_OPTION_BUY": "100% premium notional",
            "FO_OPTION_SELL": "20% notional",
            "COMMODITY": "25% notional",
        },
        "data_source": "Angel One LTP quotes; orders and fills are paper-only",
    }


def _limit_is_marketable(side: str, limit_price: Decimal, ltp: Decimal) -> bool:
    return ltp <= limit_price if side == "BUY" else ltp >= limit_price


def _brackets_valid(side: str, reference: Decimal, stop_loss: Decimal | None, target: Decimal | None) -> bool:
    """Return whether protective prices are on the correct side of an entry price."""
    if stop_loss is not None and not (stop_loss < reference if side == "BUY" else stop_loss > reference):
        return False
    if target is not None and not (target > reference if side == "BUY" else target < reference):
        return False
    return True


async def _can_apply_fill(
    db: AsyncSession,
    account: PaperAccount,
    instrument: Instrument,
    side: str,
    quantity: int,
    price: Decimal,
    reservation_to_release: Decimal = Decimal("0"),
) -> bool:
    position = await db.scalar(select(PaperPosition).where(
        PaperPosition.account_id == account.id,
        PaperPosition.instrument_id == instrument.id,
    ).with_for_update())
    old_quantity = position.signed_quantity if position else 0
    old_price = (position.last_price or position.average_price) if position else Decimal("0")
    delta = quantity if side == "BUY" else -quantity
    new_quantity = old_quantity + delta
    old_margin = old_price * abs(old_quantity) * margin_rate(
        instrument, "BUY" if old_quantity >= 0 else "SELL"
    ) if old_quantity else Decimal("0")
    new_margin = price * abs(new_quantity) * margin_rate(
        instrument, "BUY" if new_quantity > 0 else "SELL"
    ) if new_quantity else Decimal("0")
    other_reserved = max(Decimal("0"), await _margin_used(db, account.id) - old_margin - reservation_to_release)
    return new_margin <= account.cash_balance - other_reserved


async def _write_audit(db: AsyncSession, account_id: UUID, user_id: UUID, event: str, details: dict[str, Any]) -> None:
    db.add(PaperAuditEvent(account_id=account_id, user_id=user_id, event_type=event, details=details))


async def _fill_order(
    db: AsyncSession,
    account: PaperAccount,
    user_id: UUID,
    order: PaperOrder,
    instrument: Instrument,
    price: Decimal,
) -> PaperFill:
    position = await db.scalar(select(PaperPosition).where(
        PaperPosition.account_id == account.id,
        PaperPosition.instrument_id == instrument.id,
    ).with_for_update())
    if position is None:
        position = PaperPosition(
            account_id=account.id, instrument_id=instrument.id,
            signed_quantity=0, average_price=Decimal("0"),
        )
        db.add(position)
        await db.flush()

    old_quantity = position.signed_quantity
    delta = order.quantity if order.side == "BUY" else -order.quantity
    realized = _realized_for_fill(old_quantity, position.average_price, order.side, order.quantity, price)
    new_quantity = old_quantity + delta
    if old_quantity == 0 or (old_quantity > 0) == (delta > 0):
        total = abs(old_quantity) + abs(delta)
        position.average_price = (
            (position.average_price * abs(old_quantity) + price * abs(delta)) / total
            if total else Decimal("0")
        )
    elif new_quantity == 0:
        position.average_price = Decimal("0")
        position.stop_loss = None
        position.target = None
    elif (new_quantity > 0) != (old_quantity > 0):
        position.average_price = price
        position.stop_loss = order.stop_loss
        position.target = order.target
    position.signed_quantity = new_quantity
    position.last_price = price
    if new_quantity != 0 and (old_quantity == 0 or (old_quantity > 0) == (delta > 0)):
        if order.stop_loss is not None:
            position.stop_loss = order.stop_loss
        if order.target is not None:
            position.target = order.target

    account.cash_balance += realized
    order.status = "FILLED"
    order.fill_price = price
    order.margin_reserved = Decimal("0")
    fill = PaperFill(
        id=uuid4(),
        account_id=account.id, order_id=order.id, instrument_id=instrument.id,
        side=order.side, quantity=order.quantity, price=price, realized_pnl=realized,
    )
    db.add(fill)
    rule_candidate = await db.scalar(select(AlertRule).where(
        AlertRule.user_id == user_id, AlertRule.kind == "paper_fill", AlertRule.is_active.is_(True),
    ).order_by(AlertRule.created_at.desc()))
    rule = rule_candidate if isinstance(rule_candidate, AlertRule) else None
    get_settings = getattr(db, "get", None)
    alert_settings = await get_settings(AlertSettings, user_id) if get_settings else None
    channels = rule.channels if rule else [name for name, enabled in (alert_settings.channels.items() if alert_settings else {"in_app": True}.items()) if enabled]
    event = AlertEvent(
        id=uuid4(),
        user_id=user_id, rule_id=rule.id if rule else None, kind="paper_fill",
        title="Paper order filled", message=f"{order.side} {order.quantity} filled at {price}",
        payload={"order_id": str(order.id), "fill_id": str(fill.id), "instrument_id": str(instrument.id), "realized_pnl": str(realized)},
        dedupe_key=f"paper-fill:{fill.id}",
    )
    db.add(event)
    for channel in channels:
        if alert_settings is not None and not alert_settings.channels.get(channel, channel == "in_app"):
            continue
        delivery = await DELIVERY_PROVIDERS.get(channel, UnconfiguredProvider(channel)).deliver(event.title, event.message, event.payload)
        status, detail = delivery.status, delivery.detail
        if channel != "in_app" and is_quiet(alert_settings):
            status, detail = "suppressed", "Quiet hours"
        db.add(AlertDelivery(event_id=event.id, channel=channel, status=status, detail=detail))
    await _write_audit(db, account.id, user_id, "ORDER_FILLED", {
        "order_id": str(order.id), "instrument_id": str(instrument.id),
        "side": order.side, "quantity": order.quantity, "price": str(price),
        "realized_pnl": str(realized),
    })
    return fill


async def create_order(db: AsyncSession, user_id: UUID, payload) -> dict[str, Any]:
    account = await get_account(db, user_id)
    instrument = await get_instrument(db, payload.instrument_id)
    if instrument.segment.upper() in {"FO", "COMMODITY"} and payload.quantity % max(1, instrument.lot_size) != 0:
        raise HTTPException(422, f"Quantity must be a multiple of the instrument lot size ({instrument.lot_size})")
    _validate_tick(payload.limit_price, instrument.tick_size, "limit_price")
    _validate_tick(payload.stop_loss, instrument.tick_size, "stop_loss")
    _validate_tick(payload.target, instrument.tick_size, "target")
    prices = await _market_prices([instrument])
    ltp = prices.get(instrument.id)
    if ltp is None:
        raise HTTPException(502, "No current market price returned; no paper order was created")
    marketable = payload.order_type == "MARKET" or _limit_is_marketable(payload.side, payload.limit_price, ltp)
    reference = ltp if marketable else payload.limit_price
    if not _brackets_valid(payload.side, reference, payload.stop_loss, payload.target):
        raise HTTPException(422, "stop_loss and target must be on the correct side of the expected entry price")
    reserve_price = ltp if marketable else payload.limit_price
    rate = margin_rate(instrument, payload.side)
    reservation = reserve_price * payload.quantity * rate
    used = await _margin_used(db, account.id)
    if marketable:
        if not await _can_apply_fill(db, account, instrument, payload.side, payload.quantity, ltp):
            raise HTTPException(409, "Insufficient available paper cash for the simulated margin")
    elif reservation > account.cash_balance - used:
        raise HTTPException(409, "Insufficient available paper cash to reserve simulated margin")

    order = PaperOrder(
        account_id=account.id, instrument_id=instrument.id, side=payload.side,
        quantity=payload.quantity, order_type=payload.order_type,
        limit_price=payload.limit_price, stop_loss=payload.stop_loss,
        target=payload.target, status="PENDING",
        margin_reserved=Decimal("0") if marketable else reservation,
    )
    db.add(order)
    await db.flush()
    await _write_audit(db, account.id, user_id, "ORDER_CREATED", {
        "order_id": str(order.id), "instrument_id": str(instrument.id),
        "side": order.side, "quantity": order.quantity, "order_type": order.order_type,
        "limit_price": str(order.limit_price) if order.limit_price is not None else None,
    })
    if marketable:
        fill_price = min(ltp, payload.limit_price) if payload.order_type == "LIMIT" and payload.side == "BUY" else ltp
        if payload.order_type == "LIMIT" and payload.side == "SELL":
            fill_price = max(ltp, payload.limit_price)
        await _fill_order(db, account, user_id, order, instrument, fill_price)
    await db.commit()
    await db.refresh(order)
    return {**_order_dict(order, instrument), "current_market_price": ltp}


def _order_dict(order: PaperOrder, instrument: Instrument) -> dict[str, Any]:
    return {
        "id": order.id, "instrument_id": instrument.id,
        "symbol": instrument.trading_symbol, "exchange": instrument.exchange,
        "segment": instrument.segment, "side": order.side, "quantity": order.quantity,
        "order_type": order.order_type, "limit_price": order.limit_price,
        "stop_loss": order.stop_loss, "target": order.target,
        "status": order.status, "fill_price": order.fill_price,
        "margin_reserved": order.margin_reserved,
        "rejection_reason": order.rejection_reason,
        "created_at": order.created_at, "updated_at": order.updated_at,
    }


async def list_orders(db: AsyncSession, user_id: UUID, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    account = await get_account(db, user_id)
    stmt = select(PaperOrder, Instrument).join(Instrument, Instrument.id == PaperOrder.instrument_id).where(
        PaperOrder.account_id == account.id,
    )
    if status:
        stmt = stmt.where(PaperOrder.status == status)
    rows = (await db.execute(stmt.order_by(PaperOrder.created_at.desc()).limit(limit))).all()
    return [_order_dict(order, instrument) for order, instrument in rows]


async def cancel_order(db: AsyncSession, user_id: UUID, order_id: UUID) -> dict[str, Any]:
    account = await get_account(db, user_id)
    row = (await db.execute(select(PaperOrder, Instrument).join(
        Instrument, Instrument.id == PaperOrder.instrument_id,
    ).where(PaperOrder.id == order_id, PaperOrder.account_id == account.id).with_for_update())).first()
    if row is None:
        raise HTTPException(404, "Paper order not found")
    order, instrument = row
    if order.status != "PENDING":
        raise HTTPException(409, "Only pending paper orders can be cancelled")
    order.status = "CANCELLED"
    order.margin_reserved = Decimal("0")
    await _write_audit(db, account.id, user_id, "ORDER_CANCELLED", {"order_id": str(order.id)})
    await db.commit()
    return {"id": order.id, "status": order.status}


async def list_positions(db: AsyncSession, user_id: UUID) -> list[dict[str, Any]]:
    account = await get_account(db, user_id)
    rows = (await db.execute(select(PaperPosition, Instrument).join(
        Instrument, Instrument.id == PaperPosition.instrument_id,
    ).where(PaperPosition.account_id == account.id, PaperPosition.signed_quantity != 0)
      .order_by(Instrument.trading_symbol))).all()
    result = []
    for position, instrument in rows:
        last = position.last_price or position.average_price
        result.append({
            "id": position.id, "instrument_id": instrument.id,
            "symbol": instrument.trading_symbol, "exchange": instrument.exchange,
            "segment": instrument.segment,
            "side": "LONG" if position.signed_quantity > 0 else "SHORT",
            "quantity": abs(position.signed_quantity), "signed_quantity": position.signed_quantity,
            "average_price": position.average_price, "last_price": last,
            "unrealized_pnl": (last - position.average_price) * position.signed_quantity,
            "stop_loss": position.stop_loss, "target": position.target,
            "simulated_margin": last * abs(position.signed_quantity) * margin_rate(
                instrument, "BUY" if position.signed_quantity > 0 else "SELL"
            ),
            "updated_at": position.updated_at,
        })
    return result


async def list_fills(db: AsyncSession, user_id: UUID, limit: int = 100) -> list[dict[str, Any]]:
    account = await get_account(db, user_id)
    rows = (await db.execute(select(PaperFill, Instrument).join(
        Instrument, Instrument.id == PaperFill.instrument_id,
    ).where(PaperFill.account_id == account.id)
      .order_by(PaperFill.created_at.desc()).limit(limit))).all()
    return [{
        "id": fill.id, "order_id": fill.order_id, "instrument_id": instrument.id,
        "symbol": instrument.trading_symbol, "side": fill.side,
        "quantity": fill.quantity, "price": fill.price,
        "realized_pnl": fill.realized_pnl, "created_at": fill.created_at,
    } for fill, instrument in rows]


async def list_audit_events(db: AsyncSession, user_id: UUID, limit: int = 100) -> list[dict[str, Any]]:
    account = await get_account(db, user_id)
    rows = (await db.scalars(select(PaperAuditEvent).where(
        PaperAuditEvent.account_id == account.id,
    ).order_by(PaperAuditEvent.created_at.desc()).limit(limit))).all()
    return [{
        "id": row.id, "event_type": row.event_type,
        "details": row.details, "created_at": row.created_at,
    } for row in rows]


async def refresh_market(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    account = await get_account(db, user_id)
    pending = (await db.execute(select(PaperOrder, Instrument).join(
        Instrument, Instrument.id == PaperOrder.instrument_id,
    ).where(PaperOrder.account_id == account.id, PaperOrder.status == "PENDING").with_for_update())).all()
    open_rows = (await db.execute(select(PaperPosition, Instrument).join(
        Instrument, Instrument.id == PaperPosition.instrument_id,
    ).where(PaperPosition.account_id == account.id, PaperPosition.signed_quantity != 0).with_for_update())).all()
    instruments = {instrument.id: instrument for _, instrument in pending + open_rows}
    prices = await _market_prices(list(instruments.values())) if instruments else {}
    filled = 0
    triggered = 0
    for order, instrument in pending:
        ltp = prices.get(instrument.id)
        if ltp is None:
            continue
        if order.order_type == "MARKET" or _limit_is_marketable(order.side, order.limit_price, ltp):
            fill_price = ltp
            if order.order_type == "LIMIT":
                fill_price = min(ltp, order.limit_price) if order.side == "BUY" else max(ltp, order.limit_price)
            if not _brackets_valid(order.side, fill_price, order.stop_loss, order.target):
                order.status = "REJECTED"
                order.rejection_reason = "Protective prices are invalid at the simulated fill price"
                order.margin_reserved = Decimal("0")
                await _write_audit(db, account.id, user_id, "ORDER_REJECTED", {
                    "order_id": str(order.id), "reason": order.rejection_reason,
                })
                continue
            if not await _can_apply_fill(
                db, account, instrument, order.side, order.quantity, fill_price, order.margin_reserved,
            ):
                order.status = "REJECTED"
                order.rejection_reason = "Available paper cash no longer covers simulated margin"
                order.margin_reserved = Decimal("0")
                await _write_audit(db, account.id, user_id, "ORDER_REJECTED", {
                    "order_id": str(order.id), "reason": order.rejection_reason,
                })
                continue
            await _fill_order(db, account, user_id, order, instrument, fill_price)
            filled += 1

    for position, instrument in open_rows:
        ltp = prices.get(instrument.id)
        if ltp is None:
            continue
        position.last_price = ltp
        stop_hit = position.stop_loss is not None and (
            ltp <= position.stop_loss if position.signed_quantity > 0 else ltp >= position.stop_loss
        )
        target_hit = position.target is not None and (
            ltp >= position.target if position.signed_quantity > 0 else ltp <= position.target
        )
        if stop_hit or target_hit:
            side = "SELL" if position.signed_quantity > 0 else "BUY"
            exit_order = PaperOrder(
                account_id=account.id, instrument_id=instrument.id, side=side,
                quantity=abs(position.signed_quantity), order_type="MARKET", status="PENDING",
                margin_reserved=Decimal("0"),
            )
            db.add(exit_order)
            await db.flush()
            await _write_audit(db, account.id, user_id, "PROTECTIVE_EXIT_TRIGGERED", {
                "order_id": str(exit_order.id), "instrument_id": str(instrument.id),
                "reason": "STOP_LOSS" if stop_hit else "TARGET", "price": str(ltp),
            })
            await _fill_order(db, account, user_id, exit_order, instrument, ltp)
            triggered += 1

    await db.commit()
    summary = await account_summary(db, user_id)
    return {"account": summary, "filled_pending_orders": filled, "triggered_exits": triggered}


async def reset_account(db: AsyncSession, user_id: UUID) -> dict[str, Any]:
    account = await get_account(db, user_id)
    pending = (await db.scalars(select(PaperOrder).where(
        PaperOrder.account_id == account.id, PaperOrder.status == "PENDING",
    ).with_for_update())).all()
    for order in pending:
        order.status = "CANCELLED"
        order.margin_reserved = Decimal("0")
    positions = (await db.scalars(select(PaperPosition).where(
        PaperPosition.account_id == account.id,
    ).with_for_update())).all()
    for position in positions:
        position.signed_quantity = 0
        position.average_price = Decimal("0")
        position.last_price = None
        position.stop_loss = None
        position.target = None
    account.cash_balance = INITIAL_BALANCE
    await _write_audit(db, account.id, user_id, "ACCOUNT_RESET", {
        "confirmation": "RESET", "starting_balance": str(INITIAL_BALANCE),
        "cancelled_pending_orders": len(pending), "preserved_order_and_fill_history": True,
    })
    await db.commit()
    return await account_summary(db, user_id)
