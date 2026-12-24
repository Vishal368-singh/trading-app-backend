import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from contextlib import asynccontextmanager

from app.modules.algo.models import Algo
from app.modules.ra.instruments.call_service import CallService
from app.modules.ra.instruments.call_service import to_response
from app.modules.ra.instruments.models import Instrument
from app.modules.ra.instruments.logos import (
    bind_request_origin,
    logo_url_for,
    reset_request_origin,
)
from app.modules.algo.service import AlgoService
from app.modules.ra.engine import service as engine_service_module
from app.modules.ra.engine import admin_router as admin_router_module
from app.modules.ra.engine.service import RAEngine
from app.modules.scanner.models import Scanner
from app.modules.scanner.models import ScannerRun
from app.modules.scanner.service import ScannerService


def test_scanner_run_persists_quote_snapshot(monkeypatch):
    instrument = SimpleNamespace(
        id=uuid4(), provider_token="123", exchange="NSE", symbol="TEST",
        trading_symbol="TEST-EQ", segment="EQUITY", instrument_type="CASH",
        underlying_symbol="TEST", expiry_date=None, strike_price=None,
        option_type=None,
    )

    class FakeScalars:
        def all(self):
            return [instrument]

    class FakeDB:
        def __init__(self):
            self.row = None
            self.commits = 0

        async def scalars(self, _statement):
            return FakeScalars()

        def add(self, row):
            self.row = row

        async def commit(self):
            self.commits += 1

        async def refresh(self, _row):
            pass

    class FakeClient:
        settings = SimpleNamespace(configured=True)

        async def quote_snapshot(self, wanted):
            assert wanted == {"NSE": ["123"]}
            return {("NSE", "123"): {"ltp": 101.25, "percent_change": 1.25}}

    monkeypatch.setattr(
        "app.modules.ra.engine.service.get_engine",
        lambda: SimpleNamespace(client=FakeClient()),
    )

    async def check():
        db = FakeDB()
        scanner = SimpleNamespace(
            id=uuid4(), criteria={"active_only": True},
        )
        result = await ScannerService(db).run(scanner)

        assert isinstance(db.row, ScannerRun)
        assert db.row.scanner_id == scanner.id
        assert db.row.status == "completed"
        assert db.row.matched_count == 1
        assert db.row.results[0]["last_traded_price"] == "101.25"
        assert result is db.row
        assert db.commits == 2

    asyncio.run(check())


def test_call_edit_updates_call_fields_and_leg_prices():
    leg_id = uuid4()
    leg = SimpleNamespace(
        id=leg_id, entry_price=Decimal("100"),
        target_price=Decimal("110"), stop_loss=Decimal("95"), action="BUY",
    )
    call = SimpleNamespace(
        id=uuid4(), status="live", legs=[leg], symbol="OLD", sentiment="bullish",
    )

    class FakeDB:
        commits = 0

        async def commit(self):
            self.commits += 1

    async def check():
        db = FakeDB()
        service = CallService(db)

        async def load(_call_id):
            return call

        service.load = load
        updated = await service.update_call(
            call.id,
            {"symbol": "NEW", "sentiment": "bearish"},
            [{
                "id": leg_id,
                "entry_price": Decimal("101"),
                "target_price": Decimal("112"),
                "stop_loss": Decimal("96"),
            }],
        )

        assert updated is call
        assert (call.symbol, call.sentiment) == ("NEW", "bearish")
        assert (leg.entry_price, leg.target_price, leg.stop_loss) == (
            Decimal("101"), Decimal("112"), Decimal("96"),
        )
        assert db.commits == 1

    asyncio.run(check())


def test_call_response_falls_back_to_instrument_logo_url():
    instrument = SimpleNamespace(
        logo_url="https://assets.example.test/RELIANCE.png",
        instrument_type="EQ", lot_size=1, expiry_date=None, strike_price=None, option_type=None,
    )
    call = SimpleNamespace(
        id=uuid4(), status="live", pnl=None, return_pct=None, legs=[SimpleNamespace(
            instrument=instrument, instrument_id=uuid4(), action="BUY", lots=1, expiry_date=None,
            strike_price=None, option_type=None, entry_price=Decimal("100"),
            target_price=None, stop_loss=None, current_price=Decimal("100"), exit_price=None,
        )], strategy="test", sentiment="bullish", symbol="RELIANCE", logo_url=None,
        time_horizon=None, rationale=None, price_updated_at=None,
        recommended_at=datetime.now(timezone.utc), exited_at=None, source="admin",
    )

    assert to_response(call)["logo_url"] == "https://assets.example.test/RELIANCE.png"


def test_equity_and_commodity_logo_catalog_returns_absolute_urls():
    assert logo_url_for("EQUITY", "RELIANCE") == (
        "http://localhost:8000/static/logos/equity/RELIANCE.svg"
    )
    assert logo_url_for("COMMODITY", "GOLD") == (
        "http://localhost:8000/static/logos/commodity/GOLD.svg"
    )
    assert logo_url_for("COMMODITY", "CRUDEOIL") == (
        "http://localhost:8000/static/logos/commodity/CRUDEOIL.svg"
    )
    assert logo_url_for("EQUITY", "AXISBANK").startswith("http://localhost:8000/")
    assert logo_url_for("COMMODITY", "COPPER").startswith("http://localhost:8000/")
    assert logo_url_for("COMMODITY", "NATURALGAS").startswith("http://localhost:8000/")
    assert logo_url_for("COMMODITY", "SILVER").startswith("http://localhost:8000/")


def test_call_response_includes_catalog_logo_for_instrument():
    instrument = Instrument(
        segment="COMMODITY", symbol="GOLD", underlying_symbol="GOLD",
        raw_data={}, instrument_type="FUTCOM", lot_size=1,
        expiry_date=None, strike_price=None, option_type=None,
    )
    call = SimpleNamespace(
        id=uuid4(), status="live", pnl=None, return_pct=None,
        legs=[SimpleNamespace(
            instrument=instrument, instrument_id=uuid4(), action="BUY", lots=1,
            expiry_date=None, strike_price=None, option_type=None,
            entry_price=Decimal("100"), target_price=None, stop_loss=None,
            current_price=Decimal("100"), exit_price=None,
        )],
        strategy="test", sentiment="bullish", symbol="GOLD", logo_url=None,
        time_horizon=None, rationale=None, price_updated_at=None,
        recommended_at=datetime.now(timezone.utc), exited_at=None, source="admin",
    )

    assert to_response(call)["logo_url"] == logo_url_for("COMMODITY", "GOLD")


def test_logo_url_uses_current_mobile_api_request_host():
    token = bind_request_origin("https://api.example.test/")
    try:
        assert logo_url_for("EQUITY", "INFY") == (
            "https://api.example.test/static/logos/equity/INFY.svg"
        )
    finally:
        reset_request_origin(token)


def test_system_algo_records_only_fresh_ra_call_signals():
    now = datetime.now(timezone.utc)
    call_id = uuid4()
    ra_call = SimpleNamespace(
        id=call_id, symbol="RELIANCE", source="engine", status="live", approval_status="approved",
        recommended_at=now, price_updated_at=now,
        legs=[SimpleNamespace(action="SELL", lots=1)],
    )

    class FakeScalars:
        def all(self):
            return [ra_call]

    class FakeDB:
        def __init__(self):
            self.row = None

        async def scalars(self, _statement):
            return FakeScalars()

        def add(self, row):
            self.row = row

        async def commit(self):
            pass

        async def refresh(self, _row):
            pass

    async def check():
        db = FakeDB()
        algo = SimpleNamespace(
            id=uuid4(), scanner_id=uuid4(), is_system_managed=True, config={},
        )
        scan = SimpleNamespace(
            id=uuid4(), scanner_id=algo.scanner_id,
            created_at=now,
            results=[{
                "segment": "EQUITY", "symbol": "RELIANCE",
                "last_traded_price": "100",
            }],
        )

        run = await AlgoService(db).run_from_scan(algo, scan)

        assert run.status == "completed"
        assert run.signal_count == 1
        assert run.signals[0]["ra_call_id"] == str(call_id)
        assert run.signals[0]["direction"] == "SELL"
        assert run.signals[0]["source_data_stale"] is False

    asyncio.run(check())


def test_system_algo_links_only_approved_fresh_admin_ra_calls_from_scanner_refresh():
    now = datetime.now(timezone.utc)
    symbols = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK"]
    calls = [SimpleNamespace(
        id=uuid4(), symbol=symbol, source="admin", status="live",
        approval_status="approved", recommended_at=now, price_updated_at=now,
        legs=[SimpleNamespace(action="BUY", lots=1)],
    ) for symbol in symbols]

    class FakeScalars:
        def all(self):
            return calls

    class FakeDB:
        def __init__(self):
            self.row = None

        async def scalars(self, statement):
            compiled = statement.compile()
            assert "approval_status" in str(compiled)
            assert "approved" in compiled.params.values()
            assert "pending" not in compiled.params.values()
            return FakeScalars()

        def add(self, row):
            self.row = row

        async def commit(self):
            pass

        async def refresh(self, _row):
            pass

    async def check():
        db = FakeDB()
        algo = SimpleNamespace(
            id=uuid4(), scanner_id=uuid4(), is_system_managed=True, config={},
        )
        # Represents a successful refreshed scanner snapshot containing those symbols.
        scan = SimpleNamespace(
            id=uuid4(), scanner_id=algo.scanner_id, created_at=now,
            results=[{
                "segment": "EQUITY", "symbol": symbol,
                "last_traded_price": "100", "instrument_id": str(uuid4()),
            } for symbol in symbols],
        )
        run = await AlgoService(db).run_from_scan(algo, scan)
        assert run.signal_count == 5
        assert {signal["ra_source"] for signal in run.signals} == {"admin"}
        assert {signal["ra_call_id"] for signal in run.signals} == {
            str(call.id) for call in calls
        }

    asyncio.run(check())


def test_admin_create_refreshes_scanners_and_algos(monkeypatch):
    calls = []

    class FakeEngine:
        async def ensure_system_research_templates(self):
            return {"scanners_created": 0, "algos_created": 0}

        async def run_scanner_algo_cycle(self, *, run_scanners, run_algos, force_algos=False, force_scanners=False):
            calls.append((run_scanners, run_algos, force_algos))
            return {
                "scanners_refreshed": 2,
                "algos_run": 2,
                "algos_failed": 0,
                "errors": [],
            }

    monkeypatch.setattr(admin_router_module, "get_engine", lambda: FakeEngine())

    async def check():
        await admin_router_module._refresh_after_admin_call(uuid4())
        response = await admin_router_module.refresh_scanners_and_algos("admin")
        assert response["scanners_refreshed"] == 2
        assert response["algos_run"] == 2

    asyncio.run(check())
    assert calls == [(True, True, True), (True, True, True)]


def test_admin_can_refresh_instrument_master_and_read_status(monkeypatch):
    class FakeEngine:
        last = {}

        async def run_instrument_sync(self):
            self.last["instruments"] = {
                "saved_or_updated": 12,
                "active_by_segment": {"EQUITY": 10, "FO": 2, "COMMODITY": 0},
            }
            return self.last["instruments"]

    engine = FakeEngine()
    monkeypatch.setattr(admin_router_module, "get_engine", lambda: engine)

    async def check():
        result = await admin_router_module.refresh_instrument_master("admin")
        assert result["saved_or_updated"] == 12
        assert (await admin_router_module.instrument_master_status("admin"))["active_by_segment"]["EQUITY"] == 10

    asyncio.run(check())


def test_ra_approve_reject_and_edit_each_schedule_refresh(monkeypatch):
    from fastapi import BackgroundTasks
    from app.modules.ra.engine.admin_schemas import CallUpdate

    call = SimpleNamespace(id=uuid4())
    transitions = []

    class FakeCallService:
        def __init__(self, _db):
            pass

        async def approve_call(self, _call_id, _reviewer):
            transitions.append("approve")
            return call

        async def reject_call(self, _call_id, _reviewer, _reason):
            transitions.append("reject")
            return call

        async def update_call(self, _call_id, _fields, _legs, _reviewer):
            transitions.append("edit")
            return call

    refreshes = []

    class FakeEngine:
        async def ensure_system_research_templates(self):
            return {"scanners_created": 0, "algos_created": 0}

        async def run_scanner_algo_cycle(self, *, run_scanners, run_algos, force_algos=False, force_scanners=False):
            refreshes.append((run_scanners, run_algos, force_algos))
            return {"scanners_refreshed": 1, "algos_run": 1, "algos_failed": 0, "errors": []}

    monkeypatch.setattr(admin_router_module, "CallService", FakeCallService)
    monkeypatch.setattr(admin_router_module, "_admin", lambda value: value)
    monkeypatch.setattr(admin_router_module, "get_engine", lambda: FakeEngine())

    async def check():
        for endpoint, args in (
            (admin_router_module.approve, (call.id,)),
            (admin_router_module.reject, (call.id,)),
            (admin_router_module.edit, (call.id, CallUpdate(symbol="NEW"))),
        ):
            background = BackgroundTasks()
            await endpoint(*args, background_tasks=background, reviewer="admin", db=None)
            assert len(background.tasks) == 1
            await background()

    asyncio.run(check())
    assert transitions == ["approve", "reject", "edit"]
    assert refreshes == [(True, True, True)] * 3


def test_scheduler_registers_automatic_scanner_and_algo_refresh(monkeypatch):
    from app.core import scheduler as scheduler_module
    monkeypatch.setattr(
        scheduler_module, "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=True),
    )

    class FakeService:
        async def ensure_system_research_templates(self):
            return {"created": 0}

        async def run_scanner_algo_cycle(self, *, run_scanners, run_algos, force_algos=False):
            return {"run_scanners": run_scanners, "run_algos": run_algos}

    async def check():
        scheduler = scheduler_module.build_scheduler(
            FakeService(), scheduler_module.SchedulerSettings(_env_file=None),
        )
        scanner_job = scheduler.get_job("scanner_refresh")
        algo_job = scheduler.get_job("algo_execution")
        assert scanner_job is not None and algo_job is not None
        assert (await scanner_job.func())["scanner_algo"] == {
            "run_scanners": True, "run_algos": False,
        }
        assert await algo_job.func() == {"run_scanners": False, "run_algos": True}

    asyncio.run(check())


def test_system_templates_bootstrap_three_segments_idempotently(monkeypatch):
    class FakeDB:
        def __init__(self):
            self.rows = []
            self.pending = []

        async def scalar(self, statement):
            entity = statement.column_descriptions[0]["entity"]
            params = statement.compile().params
            name = next(value for key, value in params.items() if key.startswith("name"))
            candidates = self.rows + self.pending
            if entity is Scanner:
                return next((row for row in candidates if isinstance(row, Scanner) and row.name == name), None)
            scanner_id = next(value for key, value in params.items() if key.startswith("scanner_id"))
            return next((row for row in candidates if isinstance(row, Algo) and row.name == name and row.scanner_id == scanner_id), None)

        def add(self, row):
            if getattr(row, "id", None) is None:
                row.id = uuid4()
            self.pending.append(row)

        async def flush(self):
            pass

        async def commit(self):
            self.rows.extend(self.pending)
            self.pending.clear()

    db = FakeDB()

    @asynccontextmanager
    async def fake_db_session():
        yield db

    monkeypatch.setattr(engine_service_module, "db_session", fake_db_session)

    async def check():
        engine = RAEngine()
        first = await engine.ensure_system_research_templates()
        second = await engine.ensure_system_research_templates()

        scanners = [row for row in db.rows if isinstance(row, Scanner)]
        algos = [row for row in db.rows if isinstance(row, Algo)]
        assert first == {"scanners_created": 3, "algos_created": 3}
        assert second == {"scanners_created": 0, "algos_created": 0}
        assert {row.criteria["segment"] for row in scanners} == {"EQUITY", "FO", "COMMODITY"}
        assert len(algos) == 3
        assert all(row.is_active and row.is_system_managed for row in scanners + algos)
        assert {row.scanner_id for row in algos} == {row.id for row in scanners}

    asyncio.run(check())
