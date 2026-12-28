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
    assert paths["/api/v1/paper-trading/orders"]["post"]["security"] == [{"BearerAuth": []}]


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
