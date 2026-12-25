import asyncio
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.modules.ra.engine.generator import SignalGenerator
from app.modules.ra.engine.tracker import PriceTracker
from app.modules.scanner.models import ScannerRun
from app.modules.scanner.service import ScannerService


def test_ra_run_generates_and_persists_one_equity_call(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    instrument = SimpleNamespace(
        id=uuid4(), exchange="NSE", provider_token="eq-token", tick_size=5,
        lot_size=1, trading_symbol="TEST-EQ",
    )
    captured = []
    config = SimpleNamespace(
        auto_approve=True, equity_quantity=1, cooldown_hours=24,
        max_new_per_run=1, max_live_per_segment=12,
    )

    class Result:
        def scalar_one(self):
            return 0

        def first(self):
            return None

    class FakeDB:
        async def execute(self, _statement):
            return Result()

        async def commit(self):
            pass

    class FakeClient:
        async def candles(self, *_args):
            return [object()]

        async def ltp(self, wanted):
            assert wanted == {"NSE": ["eq-token"]}
            return {("NSE", "eq-token"): 100.0}

    class FakeCallService:
        def __init__(self, _db):
            pass

        async def create_call(self, **fields):
            captured.append(fields)
            return SimpleNamespace(id=uuid4())

    async def equity_lookup(_db, symbol):
        assert symbol == "TEST"
        return instrument

    monkeypatch.setattr(generator_module, "TARGETS", [
        SimpleNamespace(segment="EQUITY", product="CASH", underlying="TEST", profile="DAILY"),
    ])
    monkeypatch.setattr(generator_module, "get_engine_settings", lambda: config)
    monkeypatch.setattr(generator_module.resolver, "equity", equity_lookup)
    monkeypatch.setattr(generator_module, "evaluate", lambda *_args: SimpleNamespace(
        direction="BUY", sentiment="bullish", tgt_distance=5.0,
        sl_distance=2.0, rationale="test signal",
    ))
    monkeypatch.setattr(generator_module, "CallService", FakeCallService)

    async def check():
        result = await SignalGenerator(FakeClient()).run(FakeDB(), force=True)

        assert result["scanned"] == 1
        assert len(result["created"]) == 1
        assert result["created"][0]["segment"] == "EQUITY"
        assert captured[0]["source"] == "engine"
        assert captured[0]["approval_status"] == "approved"
        assert captured[0]["legs"][0]["instrument_id"] == instrument.id
        assert captured[0]["legs"][0]["entry_price"] == Decimal("100.0")

    asyncio.run(check())


def test_scanner_custom_and_or_rules_and_unavailable_market_fields():
    service = ScannerService(None)
    result = {"change_percent": 1.4, "volume": 250000, "vwap": None}
    rules = [
        {"field": "change_percent", "operator": "gte", "value": 1},
        {"field": "volume", "operator": "gte", "value": 200000},
    ]
    matched, checks, unavailable = service.rule_result(
        result, {"rules": rules, "rule_logic": "AND"},
    )
    assert matched is True
    assert all(row["matched"] for row in checks)
    assert unavailable == set()

    matched, _, unavailable = service.rule_result(
        result,
        {"rules": [
            {"field": "change_percent", "operator": "gte", "value": 2},
            {"field": "volume", "operator": "gte", "value": 200000},
        ], "rule_logic": "OR"},
    )
    assert matched is True
    assert unavailable == set()

    matched, _, unavailable = service.rule_result(
        result,
        {"rules": [{"field": "price", "operator": "gt", "value": "$vwap"}]},
    )
    assert matched is False
    assert unavailable == {"vwap"}


def test_scanner_manual_run_route_and_field_status(monkeypatch):
    import app.modules.scanner.router as scanner_router
    from app.modules.scanner.service import ScannerService as RealScannerService

    scanner_id = uuid4()
    run = SimpleNamespace(id=uuid4(), scanner_id=scanner_id, matched_count=1)
    calls = []

    class FakeScannerService:
        def __init__(self, _db):
            pass

        async def get(self, requested_id, owner_id):
            assert requested_id == scanner_id
            assert owner_id == user.id
            return SimpleNamespace(id=scanner_id, is_active=True)

        async def run(self, scanner, limit):
            calls.append((scanner.id, limit))
            return run

    user = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(scanner_router, "ScannerService", FakeScannerService)

    async def check():
        response = await scanner_router.run_scanner(
            scanner_id, limit=75, user=user, db=None,
        )
        assert response is run
        fields = RealScannerService.field_catalog()["data"]
        assert next(field for field in fields if field["field"] == "rsi")["status"] == "unavailable"

    asyncio.run(check())
    assert calls == [(scanner_id, 75)]


def test_scanner_meta_only_advertises_supported_operators():
    import app.modules.scanner.router as scanner_router
    from app.modules.scanner.service import SUPPORTED_OPERATORS

    async def check():
        response = await scanner_router.scanner_meta(SimpleNamespace(id=uuid4()))
        expected = list(SUPPORTED_OPERATORS)
        assert response["indicators"]
        assert all(item["operators"] == expected for item in response["indicators"])

    asyncio.run(check())


def test_scanner_refresh_saves_partial_quote_results(monkeypatch):
    import app.modules.ra.engine.service as engine_service_module

    first = SimpleNamespace(
        id=uuid4(), provider_token="token-1", exchange="NSE", symbol="AAA",
        trading_symbol="AAA-EQ", segment="EQUITY", instrument_type="EQ",
        underlying_symbol=None, expiry_date=None, strike_price=None, option_type=None,
    )
    second = SimpleNamespace(
        id=uuid4(), provider_token="token-2", exchange="NSE", symbol="BBB",
        trading_symbol="BBB-EQ", segment="EQUITY", instrument_type="EQ",
        underlying_symbol=None, expiry_date=None, strike_price=None, option_type=None,
    )
    scanner = SimpleNamespace(
        id=uuid4(), criteria={"segment": "EQUITY", "active_only": True},
    )

    class FakeDB:
        def __init__(self):
            self.added = None
            self.commits = 0

        async def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [first, second])

        async def commit(self):
            self.commits += 1

        def add(self, row):
            self.added = row

        async def refresh(self, _row):
            pass

    class FakeMarketClient:
        settings = SimpleNamespace(configured=True)

        async def quote_snapshot(self, wanted):
            assert wanted == {"NSE": ["token-1", "token-2"]}
            return {
                ("NSE", "token-1"): {
                    "ltp": 125.5, "open": 124, "high": 126, "low": 123,
                    "close": 124.5, "net_change": 1, "percent_change": 0.8,
                    "volume": 5000, "provider_quote_time": "09:45:00",
                },
            }

    monkeypatch.setattr(
        engine_service_module, "get_engine",
        lambda: SimpleNamespace(client=FakeMarketClient()),
    )

    async def check():
        db = FakeDB()
        run = await ScannerService(db).run(scanner, limit=10, active_segments={"EQUITY"})

        assert isinstance(run, ScannerRun)
        assert db.added is run
        assert db.commits == 2
        assert run.status == "partial"
        assert run.matched_count == 1
        assert run.quote_summary["candidate_count"] == 2
        assert run.quote_summary["quoted_count"] == 1
        assert run.quote_summary["unquoted_count"] == 1
        assert run.results[0]["symbol"] == "AAA"
        assert run.results[0]["last_traded_price"] == "125.5"

    asyncio.run(check())


def test_scanner_refresh_with_no_candidates_completes_without_quote_call(monkeypatch):
    import app.modules.ra.engine.service as engine_service_module

    scanner = SimpleNamespace(id=uuid4(), criteria={"segment": "COMMODITY"})

    class FakeDB:
        async def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [])

        async def commit(self):
            pass

        def add(self, row):
            self.added = row

        async def refresh(self, _row):
            pass

    class FakeMarketClient:
        settings = SimpleNamespace(configured=True)

        async def quote_snapshot(self, wanted):
            assert wanted == {}
            return {}

    monkeypatch.setattr(
        engine_service_module, "get_engine",
        lambda: SimpleNamespace(client=FakeMarketClient()),
    )

    async def check():
        db = FakeDB()
        run = await ScannerService(db).run(scanner, active_segments={"COMMODITY"})
        assert run.status == "completed"
        assert run.matched_count == 0
        assert run.quote_summary["candidate_count"] == 0
        assert run.quote_summary["quoted_count"] == 0

    asyncio.run(check())


def test_price_refresh_with_no_live_calls_does_not_request_angel_quotes():
    class FakeDB:
        async def execute(self, _statement):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    class FakeClient:
        def __init__(self):
            self.requested = False

        async def ltp(self, _wanted):
            self.requested = True
            raise AssertionError("no quote request should be made without live calls")

    async def check():
        client = FakeClient()
        result = await PriceTracker(client).run(FakeDB())
        assert result == {
            "live_calls": 0, "prices_updated": 0, "exited": [],
            "expired_unapproved": [],
        }
        assert client.requested is False

    asyncio.run(check())


def test_scheduler_price_refresh_dispatches_to_ra_tracker(monkeypatch):
    from app.core import scheduler as scheduler_module

    monkeypatch.setattr(scheduler_module, "market_open", lambda _segment, _now: True)
    monkeypatch.setattr(
        scheduler_module, "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=False),
    )

    class FakeService:
        def __init__(self):
            self.price_calls = 0

        async def run_prices(self):
            self.price_calls += 1
            return {"live_calls": 3, "prices_updated": 3}

    async def check():
        service = FakeService()
        scheduler = scheduler_module.build_scheduler(
            service, scheduler_module.SchedulerSettings(_env_file=None),
        )
        result = await scheduler.get_job("price_refresh_open").func()
        assert result == {"live_calls": 3, "prices_updated": 3}
        assert service.price_calls == 1

    asyncio.run(check())
