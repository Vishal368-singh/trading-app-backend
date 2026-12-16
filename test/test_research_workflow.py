import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from contextlib import asynccontextmanager

from app.modules.algo.models import Algo
from app.modules.ra.instruments.call_service import CallService
from app.modules.algo.service import AlgoService
from app.modules.ra.engine import service as engine_service_module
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


def test_system_algo_records_only_fresh_ra_call_signals():
    now = datetime.now(timezone.utc)
    call_id = uuid4()
    ra_call = SimpleNamespace(
        id=call_id, symbol="RELIANCE", status="live", approval_status="approved",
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
