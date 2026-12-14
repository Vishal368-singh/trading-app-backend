import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import httpx

from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.config import AngelSettings
from app.modules.ra.engine.rate_limiter import angel_one_gates
from app.modules.algo.service import AlgoService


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
