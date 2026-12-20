import asyncio
import json
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine import angel_client as angel_client_module
from app.modules.ra.engine.config import AngelSettings
from app.modules.ra.engine.rate_limiter import angel_one_gates
from app.modules.ra.engine.generator import SignalGenerator
from app.modules.ra.engine import resolver
from app.modules.algo.service import AlgoService
from app.modules.ra.engine.tracker import PriceTracker


def test_angel_one_gates_share_client_code_and_enforce_documented_ceilings():
    async def check():
        client_code = f"rate-limit-test-{uuid4()}"
        login, quote, candle = angel_one_gates(client_code, 0.0, 0.0)
        login_again, quote_again, candle_again = angel_one_gates(client_code, 0.0, 0.0)

        assert (login, quote, candle) == (login_again, quote_again, candle_again)
        assert login.windows == ((1, 1.0),)
        assert quote.windows == ((10, 1.0), (500, 60.0), (5000, 3600.0))
        assert candle.windows == ((2, 1.0), (40, 60.0), (2000, 3600.0))
        assert quote.min_interval >= 0.1
        assert candle.min_interval >= 0.5

    asyncio.run(check())


def test_ltp_batches_more_than_fifty_tokens_and_shares_the_quote_gate():
    async def check():
        batches = []
        candle_calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("loginByPassword"):
                return httpx.Response(
                    200,
                    json={"status": True, "data": {"jwtToken": "Bearer test-token"}},
                )

            if request.url.path.endswith("getCandleData"):
                candle_calls.append(request.url.path)
                return httpx.Response(
                    200,
                    json={
                        "status": True,
                        "data": [["2026-12-14T10:00:00+05:30", 100, 101, 99, 100.5, 1000]],
                    },
                )

            payload = json.loads(request.content)
            tokens = payload["exchangeTokens"]["NSE"]
            batches.append(tokens)
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": {
                        "fetched": [
                            {"exchange": "NSE", "symbolToken": token, "ltp": 100}
                            for token in tokens
                        ]
                    },
                },
            )

        settings = AngelSettings(
            api_key="test-api-key",
            client_code=f"mock-client-{uuid4()}",
            pin="test-pin",
            totp_secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
            quote_min_interval_seconds=0.1,
            candle_min_interval_seconds=0.5,
        )
        client = AngelOneClient(settings=settings, transport=httpx.MockTransport(handler))
        second_client = AngelOneClient(
            settings=settings, transport=httpx.MockTransport(handler)
        )

        tokens = [str(token) for token in range(51)]
        prices = await client.ltp({"NSE": tokens})
        quotes = await second_client.quote_snapshot({"NSE": tokens})
        candles = await client.candles(
            "NSE",
            "1",
            "ONE_DAY",
            datetime.fromisoformat("2026-12-01T00:00:00+05:30"),
            datetime.fromisoformat("2026-12-14T00:00:00+05:30"),
        )

        assert [len(batch) for batch in batches] == [50, 1, 50, 1]
        assert set(prices) == {("NSE", token) for token in tokens}
        assert set(quotes) == {("NSE", token) for token in tokens}
        assert len(candles) == 1
        assert len(candle_calls) == 1
        assert client._quote_gate is second_client._quote_gate
        assert client._candle_gate is second_client._candle_gate

    asyncio.run(check())


def test_algo_run_preserves_stale_snapshot_provenance():
    class FakeSession:
        def add(self, row):
            self.row = row

        async def commit(self):
            pass

        async def refresh(self, row):
            pass

    async def check():
        scanner_id = uuid4()
        algo = SimpleNamespace(
            id=uuid4(),
            scanner_id=scanner_id,
            config={"direction": "SELL", "quantity": 2},
        )
        scan = SimpleNamespace(
            id=uuid4(),
            scanner_id=scanner_id,
            created_at=datetime.fromisoformat("2026-12-14T10:00:00+05:30"),
            results=[{"trading_symbol": "TEST-EQ", "last_traded_price": "100"}],
        )

        run = await AlgoService(FakeSession()).run_from_scan(algo, scan, stale=True)

        assert run.status == "stale"
        assert run.signal_count == 1
        assert run.signals[0]["source_data_stale"] is True
        assert run.signals[0]["source_snapshot_created_at"] == scan.created_at.isoformat()
        assert run.signals[0]["execution_mode"] == "signal_only"
        assert run.signals[0]["direction"] == "SELL"

        failed = await AlgoService(FakeSession()).record_failure(algo)
        assert failed.status == "failed"
        assert failed.signal_count == 0
        assert failed.signals == []

    asyncio.run(check())


def test_ra_reuses_candles_within_a_run():
    class FakeClient:
        def __init__(self):
            self.calls = 0

        async def candles(self, *args):
            self.calls += 1
            return ["candle"]

    async def check():
        client = FakeClient()
        generator = SignalGenerator(client)
        instrument = SimpleNamespace(exchange="NSE", provider_token="123")
        profile = SimpleNamespace(interval="ONE_DAY")
        start = datetime.fromisoformat("2026-12-01T00:00:00+05:30")
        end = datetime.fromisoformat("2026-12-14T00:00:00+05:30")

        first = await generator._candles(instrument, profile, start, end)
        second = await generator._candles(instrument, profile, start, end)

        assert first is second
        assert client.calls == 1

    asyncio.run(check())


def test_ra_fetches_fresh_candles_on_the_next_run(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    class FakeClient:
        def __init__(self):
            self.calls = 0

        async def candles(self, *args):
            self.calls += 1
            return [self.calls]

    class FakeDB:
        async def execute(self, _statement):
            return SimpleNamespace(scalar_one=lambda: 0)

    target = SimpleNamespace(segment="EQUITY", underlying="TEST")
    instrument = SimpleNamespace(exchange="NSE", provider_token="123")
    profile = SimpleNamespace(interval="ONE_DAY")
    config = SimpleNamespace(max_new_per_run=3, max_live_per_segment=8)
    monkeypatch.setattr(generator_module, "TARGETS", [target])
    monkeypatch.setattr(generator_module, "get_engine_settings", lambda: config)

    async def check():
        client = FakeClient()
        generator = SignalGenerator(client)

        async def process(_db, _target, now, _force):
            await generator._candles(instrument, profile, now, now)
            return "no_signal"

        generator._process = process
        await generator.run(FakeDB(), segment="EQUITY", force=True)
        await generator.run(FakeDB(), segment="EQUITY", force=True)
        assert client.calls == 2

    asyncio.run(check())


def test_equity_resolver_accepts_normalized_no_suffix_rows():
    class Result:
        def scalar_one_or_none(self):
            return None

    class FakeSession:
        async def execute(self, statement):
            self.sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
            return Result()

    async def check():
        db = FakeSession()
        await resolver.equity(db, "RELIANCE")
        assert "series IN ('EQ', 'REGULAR')" in db.sql

    asyncio.run(check())


def test_angel_one_rate_limit_response_retries_after_cooldown(monkeypatch):
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(angel_client_module.asyncio, "sleep", no_sleep)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
        return httpx.Response(200, json={"status": True, "data": {"ok": True}})

    async def check():
        settings = AngelSettings(
            api_key="test-api-key",
            client_code=f"retry-test-{uuid4()}",
            pin="test-pin",
            totp_secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        )
        client = AngelOneClient(settings=settings, transport=httpx.MockTransport(handler))
        assert await client._post("/test", {}, auth=False) == {"ok": True}
        assert len(requests) == 2

    asyncio.run(check())


def test_angel_one_http_failure_has_one_line_diagnostic(caplog):
    from app.modules.ra.engine.angel_client import AUTH_ERROR_CODES, AngelOneError

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"status": True, "message": "request rejected", "data": {}},
        )

    async def check():
        settings = AngelSettings(
            api_key="test-api-key", client_code=f"log-test-{uuid4()}",
            pin="test-pin", totp_secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        )
        client = AngelOneClient(settings=settings, transport=httpx.MockTransport(handler))
        try:
            await client._post("/test", {}, auth=False)
        except AngelOneError as exc:
            assert "request rejected" in str(exc)
        else:
            raise AssertionError("HTTP 400 response must fail even if body.status is true")

    asyncio.run(check())
    records = [
        record for record in caplog.records
        if "Angel One API failure" in record.getMessage()
    ]
    assert len(records) == 1
    assert "path=/test status=400 attempt=1 category=http_error" in records[0].getMessage()
    assert "AB1010" in AUTH_ERROR_CODES
    assert "AB1011" in AUTH_ERROR_CODES


def test_angel_one_success_has_one_line_diagnostic(caplog):
    caplog.set_level("INFO", logger="app.modules.ra.engine.angel_client")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": True, "data": {"ok": True}})

    async def check():
        settings = AngelSettings(
            api_key="test-api-key", client_code=f"log-test-{uuid4()}",
            pin="test-pin", totp_secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        )
        client = AngelOneClient(settings=settings, transport=httpx.MockTransport(handler))
        assert await client._post("/test", {}, auth=False) == {"ok": True}

    asyncio.run(check())
    records = [
        record for record in caplog.records
        if "Angel One API success" in record.getMessage()
    ]
    assert len(records) == 1
    assert "path=/test status=200 attempt=1" in records[0].getMessage()


def test_price_tracker_updates_prices_and_exits_at_levels():
    class FakeClient:
        async def ltp(self, _wanted):
            return {("NSE", "123"): 90.0, ("NSE", "456"): 110.0}

    class FakeDB:
        def __init__(self, calls):
            self.calls = calls
            self.commits = 0

        async def execute(self, _statement):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.calls))

        async def commit(self):
            self.commits += 1

    def make_call(token, entry, target, stop, action):
        instrument = SimpleNamespace(
            exchange="NSE", provider_token=token, expiry_date=None, lot_size=1,
        )
        leg = SimpleNamespace(
            instrument=instrument, action=action, lots=1,
            entry_price=Decimal(str(entry)), target_price=Decimal(str(target)),
            stop_loss=Decimal(str(stop)), current_price=Decimal(str(entry)),
            exit_price=None,
        )
        return SimpleNamespace(
            id=uuid4(), symbol="TEST", status="live", approval_status="approved",
            time_horizon="Swing", segment="EQUITY",
            recommended_at=datetime.fromisoformat("2026-12-14T10:00:00+05:30"),
            legs=[leg], pnl=None, return_pct=None,
        )

    async def check():
        stop_call = make_call("123", 100, 120, 95, "BUY")
        target_call = make_call("456", 100, 105, 90, "BUY")
        db = FakeDB([stop_call, target_call])

        result = await PriceTracker(FakeClient()).run(db)

        assert result["prices_updated"] == 2
        assert [item["reason"] for item in result["exited"]] == [
            "stop_loss_hit", "target_hit",
        ]
        assert stop_call.legs[0].current_price == Decimal("90.0")
        assert target_call.legs[0].current_price == Decimal("110.0")
        assert all(call.status == "exited" for call in (stop_call, target_call))
        # One commit releases the connection before LTP; the second persists
        # the price and exit updates afterward.
        assert db.commits == 2

    asyncio.run(check())


def test_signal_generation_builds_equity_fo_and_commodity_calls(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    captured = []

    def instrument(token, exchange, segment):
        return SimpleNamespace(
            id=uuid4(), provider_token=token, exchange=exchange,
            segment=segment, tick_size=5, lot_size=1,
            trading_symbol=f"{token}-TEST",
        )

    equity = instrument("eq", "NSE", "EQUITY")
    fo_future = instrument("fo-fut", "NFO", "FO")
    mcx_future = instrument("mcx-fut", "MCX", "COMMODITY")
    fo_option = instrument("fo-opt", "NFO", "FO")
    mcx_option = instrument("mcx-opt", "MCX", "COMMODITY")
    signal = SimpleNamespace(
        direction="BUY", sentiment="bullish", tgt_distance=5.0,
        sl_distance=2.0, rationale="controlled test signal",
    )
    config = SimpleNamespace(
        auto_approve=True, equity_quantity=1, cooldown_hours=24,
    )

    class FakeDB:
        def __init__(self):
            self.commits = 0

        async def execute(self, _statement):
            return SimpleNamespace(first=lambda: None)

        async def commit(self):
            self.commits += 1

    class FakeClient:
        async def candles(self, *_args):
            return [object()]

        async def ltp(self, wanted):
            return {
                (exchange, token): 100.0 if token not in ("fo-opt", "mcx-opt") else 10.0
                for exchange, tokens in wanted.items() for token in tokens
            }

    class FakeCallService:
        def __init__(self, _db):
            pass

        async def create_call(self, **fields):
            captured.append(fields)
            return SimpleNamespace(id=uuid4())

    async def equity_lookup(_db, _symbol):
        return equity

    async def future_lookup(_db, segment, _symbol, _today):
        return fo_future if segment == "FO" else mcx_future

    async def option_lookup(_db, segment, _symbol, _kind, _price, _today):
        return fo_option if segment == "FO" else mcx_option

    monkeypatch.setattr(generator_module.resolver, "equity", equity_lookup)
    monkeypatch.setattr(generator_module.resolver, "near_future", future_lookup)
    monkeypatch.setattr(generator_module.resolver, "atm_option", option_lookup)
    monkeypatch.setattr(generator_module, "evaluate", lambda *_args: signal)
    monkeypatch.setattr(generator_module, "CallService", FakeCallService)
    monkeypatch.setattr(generator_module, "get_engine_settings", lambda: config)

    async def check():
        generator = SignalGenerator(FakeClient())
        now = datetime.fromisoformat("2026-12-15T11:00:00+05:30")
        targets = [
            SimpleNamespace(segment="EQUITY", product="CASH", underlying="TEST", profile="DAILY"),
            SimpleNamespace(segment="FO", product="FUTURE", underlying="TEST", profile="DAILY"),
            SimpleNamespace(segment="FO", product="OPTION", underlying="NIFTY", profile="INTRADAY"),
            SimpleNamespace(segment="COMMODITY", product="FUTURE", underlying="GOLD", profile="HOURLY"),
            SimpleNamespace(segment="COMMODITY", product="OPTION", underlying="GOLD", profile="INTRADAY"),
        ]
        db = FakeDB()
        results = [await generator._process(db, target, now, True) for target in targets]

        assert all(isinstance(result, dict) for result in results)
        assert [(call["segment"], call["strategy"]) for call in captured] == [
            ("EQUITY", "Equity delivery trade"),
            ("FO", "Futures trade"),
            ("FO", "Single strike option trade"),
            ("COMMODITY", "Commodity futures trade"),
            ("COMMODITY", "Commodity option trade"),
        ]
        assert captured[0]["legs"][0]["action"] == "BUY"
        assert captured[2]["legs"][0]["instrument_id"] == fo_option.id
        assert captured[4]["legs"][0]["instrument_id"] == mcx_option.id
        assert db.commits > 0

    asyncio.run(check())


def test_unlimited_call_settings_do_not_skip_generation_for_capacity(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    target = SimpleNamespace(segment="EQUITY", product="CASH", underlying="TEST", profile="DAILY")
    config = SimpleNamespace(max_new_per_run=0, max_live_per_segment=0)

    class FakeDB:
        async def execute(self, _statement):
            raise AssertionError("capacity query should be disabled")

    monkeypatch.setattr(generator_module, "TARGETS", [target])
    monkeypatch.setattr(generator_module, "get_engine_settings", lambda: config)

    async def check():
        generator = SignalGenerator(SimpleNamespace())
        async def process(*_args):
            return {"id": "call-1", "symbol": "TEST"}
        generator._process = process

        result = await generator.run(FakeDB(), segment="EQUITY", force=True)
        assert result["scanned"] == 1
        assert result["created"] == [{"id": "call-1", "symbol": "TEST"}]
        assert "max_live_for_segment" not in result["skipped"]
        assert "max_new_per_run_reached" not in result["skipped"]

    asyncio.run(check())


def test_recent_call_query_suppresses_duplicate_ra_calls(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    config = SimpleNamespace(cooldown_hours=24)

    class FakeDB:
        async def execute(self, statement):
            self.sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
            return SimpleNamespace(first=lambda: ("existing-call",))

    monkeypatch.setattr(generator_module, "get_engine_settings", lambda: config)

    async def check():
        db = FakeDB()
        generator = SignalGenerator(SimpleNamespace())
        target = SimpleNamespace(segment="FO", underlying="NIFTY")
        duplicate = await generator._recent_exists(
            db, target, "Single strike option trade",
            datetime.fromisoformat("2026-12-15T11:00:00+05:30"),
        )
        assert duplicate is True
        assert "calls.symbol = 'NIFTY'" in db.sql
        assert "calls.strategy = 'Single strike option trade'" in db.sql
        assert "calls.recommended_at >=" in db.sql

    asyncio.run(check())


def test_zero_cooldown_does_not_skip_a_fresh_signal(monkeypatch):
    import app.modules.ra.engine.generator as generator_module

    monkeypatch.setattr(
        generator_module, "get_engine_settings",
        lambda: SimpleNamespace(cooldown_hours=0),
    )

    class FakeDB:
        async def execute(self, _statement):
            raise AssertionError("cooldown query should be disabled")

    async def check():
        duplicate = await SignalGenerator(SimpleNamespace())._recent_exists(
            FakeDB(), SimpleNamespace(segment="FO", underlying="NIFTY"),
            "Single strike option trade",
            datetime.fromisoformat("2026-12-15T11:00:00+05:30"),
        )
        assert duplicate is False

    asyncio.run(check())
