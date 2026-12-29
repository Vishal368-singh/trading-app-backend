from decimal import Decimal
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.paper_trading import router as paper_router
from app.modules.paper_trading.schemas import PaperOrderCreate
from app.modules.paper_trading.service import (
    _market_prices,
    _limit_is_marketable,
    _brackets_valid,
    _realized_for_fill,
    _validate_tick,
    margin_rate,
)
from fastapi import HTTPException


def test_paper_margin_model_is_explicit_by_segment_and_side():
    assert margin_rate(SimpleNamespace(segment="EQUITY", option_type=None, instrument_type="EQ"), "BUY") == Decimal("1.00")
    assert margin_rate(SimpleNamespace(segment="FO", option_type=None, instrument_type="FUTSTK"), "BUY") == Decimal("0.20")
    assert margin_rate(SimpleNamespace(segment="FO", option_type="CE", instrument_type="OPTSTK"), "BUY") == Decimal("1.00")
    assert margin_rate(SimpleNamespace(segment="FO", option_type="PE", instrument_type="OPTSTK"), "SELL") == Decimal("0.20")
    assert margin_rate(SimpleNamespace(segment="COMMODITY", option_type=None, instrument_type="FUTCOM"), "SELL") == Decimal("0.25")


def test_paper_realized_pnl_handles_long_and_short_closes():
    assert _realized_for_fill(10, Decimal("100"), "SELL", 4, Decimal("110")) == Decimal("40")
    assert _realized_for_fill(-10, Decimal("100"), "BUY", 4, Decimal("90")) == Decimal("40")
    assert _realized_for_fill(10, Decimal("100"), "BUY", 4, Decimal("110")) == Decimal("0")


def test_paper_limit_orders_fill_only_when_quote_crosses_limit():
    assert _limit_is_marketable("BUY", Decimal("100"), Decimal("99"))
    assert not _limit_is_marketable("BUY", Decimal("100"), Decimal("101"))
    assert _limit_is_marketable("SELL", Decimal("100"), Decimal("101"))
    assert not _limit_is_marketable("SELL", Decimal("100"), Decimal("99"))


def test_paper_brackets_are_checked_against_the_actual_entry_price():
    assert _brackets_valid("BUY", Decimal("90"), Decimal("85"), Decimal("100"))
    assert not _brackets_valid("BUY", Decimal("90"), Decimal("95"), Decimal("100"))
    assert _brackets_valid("SELL", Decimal("110"), Decimal("115"), Decimal("100"))
    assert not _brackets_valid("SELL", Decimal("110"), Decimal("115"), Decimal("120"))


def test_paper_market_data_uses_quote_only_client(monkeypatch):
    from app.modules.paper_trading import service

    instrument = SimpleNamespace(
        id=uuid4(), exchange="NSE", provider_token="12345",
    )
    calls = []

    class QuoteOnlyClient:
        settings = SimpleNamespace(configured=True)

        async def ltp(self, wanted):
            calls.append(wanted)
            return {("NSE", "12345"): 123.45}

    monkeypatch.setattr(service, "get_engine", lambda: SimpleNamespace(client=QuoteOnlyClient()))
    prices = asyncio.run(_market_prices([instrument]))
    assert prices == {instrument.id: Decimal("123.45")}
    assert calls == [{"NSE": ["12345"]}]


def test_paper_order_schema_requires_limit_price_only_for_limit_order():
    base = {"instrument_id": "2383e1f6-1a7d-4a3b-abc2-cc49df031572", "side": "BUY", "quantity": 1}
    with pytest.raises(ValueError):
        PaperOrderCreate(**base, order_type="LIMIT")
    with pytest.raises(ValueError):
        PaperOrderCreate(**base, order_type="MARKET", limit_price="100")
    assert PaperOrderCreate(**base, order_type="LIMIT", limit_price="100").limit_price == Decimal("100")


def test_paper_prices_respect_instrument_tick_size():
    _validate_tick(Decimal("100.05"), Decimal("0.05"), "limit_price")
    with pytest.raises(HTTPException) as exc:
        _validate_tick(Decimal("100.03"), Decimal("0.05"), "limit_price")
    assert exc.value.status_code == 422


def test_paper_routes_are_registered_behind_authenticated_api_router():
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/api/v1/paper-trading/account" in paths
    assert "/api/v1/paper-trading/orders" in paths
    assert "/api/v1/paper-trading/positions" in paths
    assert "/api/v1/paper-trading/fills" in paths
    assert "/api/v1/paper-trading/refresh" in paths
    assert "/api/v1/paper-trading/reset" in paths
    assert "/api/v1/paper-trading/orders/{order_id}/cancel" in paths
    assert "/api/v1/paper-trading/audit" in paths
    assert paths["/api/v1/paper-trading/orders/{order_id}/cancel"]["post"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/paper-trading/audit"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/paper-trading/orders"]["post"]["security"] == [{"BearerAuth": []}]


def test_paper_fill_updates_position_and_realized_cash(monkeypatch):
    from app.modules.paper_trading import service

    position = SimpleNamespace(
        signed_quantity=10, average_price=Decimal("100"), last_price=Decimal("105"),
        stop_loss=Decimal("90"), target=Decimal("120"),
    )
    account = SimpleNamespace(id=uuid4(), cash_balance=Decimal("1000"))
    order = SimpleNamespace(
        id=uuid4(), side="SELL", quantity=4, status="PENDING",
        fill_price=None, margin_reserved=Decimal("500"), stop_loss=None, target=None,
    )
    instrument = SimpleNamespace(id=uuid4())
    added = []

    class FakeDB:
        async def scalar(self, _statement):
            return position

        def add(self, value):
            added.append(value)

    async def no_audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "_write_audit", no_audit)
    fill = asyncio.run(service._fill_order(FakeDB(), account, uuid4(), order, instrument, Decimal("110")))

    assert position.signed_quantity == 6
    assert position.average_price == Decimal("100")
    assert account.cash_balance == Decimal("1040")
    assert order.status == "FILLED"
    assert order.margin_reserved == 0
    assert fill.realized_pnl == Decimal("40")
    assert fill.price == Decimal("110")
    assert fill in added


def test_paper_market_order_submission_fills_and_returns_quote(monkeypatch):
    from app.modules.paper_trading import service

    account = SimpleNamespace(id=uuid4(), cash_balance=Decimal("1000000"))
    instrument = SimpleNamespace(
        id=uuid4(), segment="EQUITY", lot_size=1, tick_size=Decimal("0.05"),
        option_type=None, instrument_type="EQ", trading_symbol="TEST", exchange="NSE",
    )
    added = []

    class FakeDB:
        def add(self, value):
            added.append(value)

        async def flush(self):
            for value in added:
                if getattr(value, "id", None) is None:
                    value.id = uuid4()

        async def commit(self):
            return None

        async def refresh(self, _value):
            return None

    async def fake_account(_db, _user_id):
        return account

    async def fake_instrument(_db, _instrument_id):
        return instrument

    async def fake_prices(_instruments):
        return {instrument.id: Decimal("100")}

    async def fake_margin(_db, _account_id):
        return Decimal("0")

    async def can_fill(*_args):
        return True

    async def fill(_db, _account, _user_id, order, _instrument, price):
        order.status = "FILLED"
        order.fill_price = price

    async def no_audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "get_account", fake_account)
    monkeypatch.setattr(service, "get_instrument", fake_instrument)
    monkeypatch.setattr(service, "_market_prices", fake_prices)
    monkeypatch.setattr(service, "_margin_used", fake_margin)
    monkeypatch.setattr(service, "_can_apply_fill", can_fill)
    monkeypatch.setattr(service, "_fill_order", fill)
    monkeypatch.setattr(service, "_write_audit", no_audit)

    response = asyncio.run(service.create_order(
        FakeDB(), uuid4(), PaperOrderCreate(
            instrument_id=instrument.id, side="BUY", quantity=2, order_type="MARKET",
        ),
    ))

    assert response["status"] == "FILLED"
    assert response["fill_price"] == Decimal("100")
    assert response["current_market_price"] == Decimal("100")
    assert response["margin_reserved"] == 0


def test_paper_non_marketable_limit_submission_reserves_margin(monkeypatch):
    from app.modules.paper_trading import service

    account = SimpleNamespace(id=uuid4(), cash_balance=Decimal("1000000"))
    instrument = SimpleNamespace(
        id=uuid4(), segment="EQUITY", lot_size=1, tick_size=Decimal("0.05"),
        option_type=None, instrument_type="EQ", trading_symbol="TEST", exchange="NSE",
    )
    added = []

    class FakeDB:
        def add(self, value):
            added.append(value)

        async def flush(self):
            for value in added:
                if getattr(value, "id", None) is None:
                    value.id = uuid4()

        async def commit(self):
            return None

        async def refresh(self, _value):
            return None

    async def fake_account(_db, _user_id):
        return account

    async def fake_instrument(_db, _instrument_id):
        return instrument

    async def fake_prices(_instruments):
        return {instrument.id: Decimal("110")}

    async def fake_margin(_db, _account_id):
        return Decimal("0")

    async def no_audit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "get_account", fake_account)
    monkeypatch.setattr(service, "get_instrument", fake_instrument)
    monkeypatch.setattr(service, "_market_prices", fake_prices)
    monkeypatch.setattr(service, "_margin_used", fake_margin)
    monkeypatch.setattr(service, "_write_audit", no_audit)

    response = asyncio.run(service.create_order(
        FakeDB(), uuid4(), PaperOrderCreate(
            instrument_id=instrument.id, side="BUY", quantity=2,
            order_type="LIMIT", limit_price=Decimal("100"),
        ),
    ))

    assert response["status"] == "PENDING"
    assert response["fill_price"] is None
    assert response["margin_reserved"] == Decimal("200")


def test_paper_refresh_rejects_limit_if_quote_makes_its_stop_invalid(monkeypatch):
    from app.modules.paper_trading import service

    user_id, account_id, instrument_id = uuid4(), uuid4(), uuid4()
    account = SimpleNamespace(id=account_id)
    instrument = SimpleNamespace(id=instrument_id)
    order = SimpleNamespace(
        id=uuid4(), order_type="LIMIT", side="BUY", limit_price=Decimal("100"),
        stop_loss=Decimal("95"), target=None, quantity=1,
        margin_reserved=Decimal("100"), status="PENDING", rejection_reason=None,
    )

    class Rows:
        def __init__(self, values):
            self.values = values

        def all(self):
            return self.values

    class FakeDB:
        calls = 0

        async def execute(self, _statement):
            self.calls += 1
            return Rows([(order, instrument)] if self.calls == 1 else [])

        async def commit(self):
            return None

    async def fake_get_account(_db, _user_id):
        return account

    async def fake_prices(_instruments):
        return {instrument_id: Decimal("90")}

    async def fake_summary(_db, _user_id):
        return {"pending_orders": 0}

    audit = []
    async def fake_audit(_db, _account_id, _user_id, event, details):
        audit.append((event, details))

    monkeypatch.setattr(service, "get_account", fake_get_account)
    monkeypatch.setattr(service, "_market_prices", fake_prices)
    monkeypatch.setattr(service, "account_summary", fake_summary)
    monkeypatch.setattr(service, "_write_audit", fake_audit)

    result = asyncio.run(service.refresh_market(FakeDB(), user_id))

    assert order.status == "REJECTED"
    assert order.margin_reserved == 0
    assert result["filled_pending_orders"] == 0
    assert audit[0][0] == "ORDER_REJECTED"


def test_paper_refresh_fills_crossed_limit_at_quote(monkeypatch):
    from app.modules.paper_trading import service

    user_id, account_id, instrument_id = uuid4(), uuid4(), uuid4()
    account = SimpleNamespace(id=account_id)
    instrument = SimpleNamespace(id=instrument_id)
    order = SimpleNamespace(
        id=uuid4(), order_type="LIMIT", side="BUY", limit_price=Decimal("100"),
        stop_loss=Decimal("80"), target=Decimal("120"), quantity=2,
        margin_reserved=Decimal("200"), status="PENDING", rejection_reason=None,
    )

    class Rows:
        def __init__(self, values):
            self.values = values

        def all(self):
            return self.values

    class FakeDB:
        calls = 0

        async def execute(self, _statement):
            self.calls += 1
            return Rows([(order, instrument)] if self.calls == 1 else [])

        async def commit(self):
            return None

    async def fake_get_account(_db, _user_id):
        return account

    async def fake_prices(_instruments):
        return {instrument_id: Decimal("90")}

    async def can_fill(*_args):
        return True

    async def fill(_db, _account, _user_id, filled_order, _instrument, price):
        filled_order.status = "FILLED"
        filled_order.fill_price = price
        filled_order.margin_reserved = Decimal("0")

    async def fake_summary(_db, _user_id):
        return {"pending_orders": 0}

    monkeypatch.setattr(service, "get_account", fake_get_account)
    monkeypatch.setattr(service, "_market_prices", fake_prices)
    monkeypatch.setattr(service, "_can_apply_fill", can_fill)
    monkeypatch.setattr(service, "_fill_order", fill)
    monkeypatch.setattr(service, "account_summary", fake_summary)

    result = asyncio.run(service.refresh_market(FakeDB(), user_id))

    assert order.status == "FILLED"
    assert order.fill_price == Decimal("90")
    assert result["filled_pending_orders"] == 1


def test_paper_cancel_releases_reservation_and_is_audited(monkeypatch):
    from app.modules.paper_trading import service

    user_id, account_id = uuid4(), uuid4()
    account = SimpleNamespace(id=account_id)
    order = SimpleNamespace(id=uuid4(), status="PENDING", margin_reserved=Decimal("250"))
    instrument = SimpleNamespace(id=uuid4())
    audit = []

    class Result:
        def first(self):
            return order, instrument

    class FakeDB:
        async def execute(self, _statement):
            return Result()

        async def commit(self):
            return None

    async def fake_get_account(_db, _user_id):
        return account

    async def fake_audit(_db, _account_id, _user_id, event, details):
        audit.append((event, details))

    monkeypatch.setattr(service, "get_account", fake_get_account)
    monkeypatch.setattr(service, "_write_audit", fake_audit)

    result = asyncio.run(service.cancel_order(FakeDB(), user_id, order.id))

    assert result == {"id": order.id, "status": "CANCELLED"}
    assert order.margin_reserved == 0
    assert audit[0][0] == "ORDER_CANCELLED"


def test_paper_reset_cancels_pending_orders_clears_positions_and_preserves_history(monkeypatch):
    from app.modules.paper_trading import service

    user_id, account_id = uuid4(), uuid4()
    account = SimpleNamespace(id=account_id, cash_balance=Decimal("10"))
    pending = SimpleNamespace(status="PENDING", margin_reserved=Decimal("30"))
    filled = SimpleNamespace(status="FILLED", margin_reserved=Decimal("0"))
    position = SimpleNamespace(
        signed_quantity=-3, average_price=Decimal("100"), last_price=Decimal("95"),
        stop_loss=Decimal("110"), target=Decimal("80"),
    )
    calls = 0
    audit = []

    class Rows:
        def __init__(self, values):
            self.values = values

        def all(self):
            return self.values

    class FakeDB:
        async def scalars(self, _statement):
            nonlocal calls
            calls += 1
            return Rows([pending] if calls == 1 else [position])

        async def commit(self):
            return None

    async def fake_get_account(_db, _user_id):
        return account

    async def fake_summary(_db, _user_id):
        return {"cash_balance": account.cash_balance, "open_positions": 0}

    async def fake_audit(_db, _account_id, _user_id, event, details):
        audit.append((event, details))

    monkeypatch.setattr(service, "get_account", fake_get_account)
    monkeypatch.setattr(service, "account_summary", fake_summary)
    monkeypatch.setattr(service, "_write_audit", fake_audit)

    result = asyncio.run(service.reset_account(FakeDB(), user_id))

    assert pending.status == "CANCELLED"
    assert pending.margin_reserved == 0
    assert filled.status == "FILLED"
    assert position.signed_quantity == 0
    assert position.average_price == 0
    assert position.last_price is None
    assert position.stop_loss is None and position.target is None
    assert account.cash_balance == service.INITIAL_BALANCE
    assert result["open_positions"] == 0
    assert audit[0][0] == "ACCOUNT_RESET"
    assert audit[0][1]["preserved_order_and_fill_history"] is True


def test_paper_order_http_contract_and_input_validation(monkeypatch):
    user = SimpleNamespace(id=uuid4())
    captured = {}

    async def user_dependency():
        return user

    async def db_dependency():
        yield object()

    async def fake_create_order(_db, user_id, body):
        captured["user_id"] = user_id
        captured["body"] = body
        return {"id": str(uuid4()), "side": body.side, "status": "FILLED", "fill_price": "100.0"}

    monkeypatch.setattr(paper_router, "create_order", fake_create_order)
    api = FastAPI()
    api.include_router(paper_router.router, prefix="/api/v1")
    api.dependency_overrides[get_current_user] = user_dependency
    api.dependency_overrides[get_db] = db_dependency

    with TestClient(api) as client:
        valid = client.post("/api/v1/paper-trading/orders", json={
            "instrument_id": str(uuid4()), "side": "BUY", "quantity": 2,
            "order_type": "MARKET",
        })
        invalid = client.post("/api/v1/paper-trading/orders", json={
            "instrument_id": str(uuid4()), "side": "BUY", "quantity": 0,
            "order_type": "MARKET",
        })

    assert valid.status_code == 201
    assert valid.json()["status"] == "FILLED"
    assert captured["user_id"] == user.id
    assert captured["body"].quantity == 2
    assert invalid.status_code == 422


def test_paper_reset_http_contract_requires_confirmation(monkeypatch):
    user = SimpleNamespace(id=uuid4())
    async def user_dependency():
        return user
    async def db_dependency():
        yield object()
    async def fake_reset(_db, user_id):
        assert user_id == user.id
        return {"cash_balance": "1000000.00", "open_positions": 0}

    monkeypatch.setattr(paper_router, "reset_account", fake_reset)
    api = FastAPI()
    api.include_router(paper_router.router, prefix="/api/v1")
    api.dependency_overrides[get_current_user] = user_dependency
    api.dependency_overrides[get_db] = db_dependency
    with TestClient(api) as client:
        invalid = client.post("/api/v1/paper-trading/reset", json={"confirmation": "yes"})
        valid = client.post("/api/v1/paper-trading/reset", json={"confirmation": "RESET"})
    assert invalid.status_code == 422
    assert valid.status_code == 200
    assert valid.json()["open_positions"] == 0
