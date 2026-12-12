"""Background loops. No extra dependency: plain asyncio tasks."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime

from app.db.session import get_db
from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.backfill import Backfiller
from app.modules.ra.engine.config import (
    IST, SESSIONS, can_enter, get_engine_settings, market_open,
)
from app.modules.ra.engine.generator import SignalGenerator
from app.modules.ra.engine.tracker import PriceTracker
from app.modules.ra.instruments.service import InstrumentMasterService

log = logging.getLogger(__name__)


@asynccontextmanager
async def db_session():
    """Uses your existing get_db dependency outside a request."""
    gen = get_db()
    db = await gen.__anext__()
    try:
        yield db
    finally:
        await gen.aclose()


class RAEngine:

    def __init__(self):
        self.client = AngelOneClient()
        self.generator = SignalGenerator(self.client)
        self.tracker = PriceTracker(self.client)
        self._tasks: list[asyncio.Task] = []
        self._backfill_task: asyncio.Task | None = None
        self.last: dict = {"signals": None, "prices": None, "instruments": None}

    async def run_signals(self, segment: str | None = None, force: bool = False) -> dict:
        async with db_session() as db:
            result = await self.generator.run(db, segment=segment, force=force)
        self.last["signals"] = {"at": datetime.now(IST).isoformat(), **result}
        return result

    async def run_instrument_sync(self) -> dict:
        async with db_session() as db:
            result = await InstrumentMasterService(db).sync_all_instruments()
        self.last["instruments"] = {
            "at": datetime.now(IST).isoformat(), **result,
        }
        return result

    async def _instrument_sync_loop(self):
        cfg = get_engine_settings()
        while True:
            try:
                result = await self.run_instrument_sync()
                log.info("Instrument master refreshed: %s", result)
            except Exception as exc:
                self.last["instruments"] = {
                    "at": datetime.now(IST).isoformat(), "error": str(exc),
                }
                log.exception("Instrument master refresh failed")
                await asyncio.sleep(cfg.instrument_sync_retry_seconds)
                continue
            await asyncio.sleep(cfg.instrument_sync_interval_seconds)

    async def run_prices(self) -> dict:
        async with db_session() as db:
            result = await self.tracker.run(db)
        self.last["prices"] = {"at": datetime.now(IST).isoformat(), **result}
        return result

    async def start_backfill(self, days: int, segment: str | None, dry_run: bool) -> bool:
        if self._backfill_task and not self._backfill_task.done():
            return False
        progress = {
            "state": "running", "started_at": datetime.now(IST).isoformat(),
            "days": days, "segment": segment, "dry_run": dry_run, "done": 0, "total": 0,
        }
        self.last["backfill"] = progress

        async def job():
            try:
                async with db_session() as db:
                    result = await Backfiller(self.client).run(db, days, segment, dry_run, progress)
                progress.update(state="finished", result=result)
            except Exception as exc:
                log.exception("Backfill failed")
                progress.update(state="failed", error=str(exc))

        self._backfill_task = asyncio.create_task(job(), name="ra-backfill")
        return True

    async def _price_loop(self):
        cfg = get_engine_settings()
        while True:
            try:
                await self.run_prices()
            except Exception:
                log.exception("Price refresh failed")
            now = datetime.now(IST)
            open_now = any(market_open(seg, now) for seg in SESSIONS)
            await asyncio.sleep(
                cfg.price_interval_seconds if open_now else cfg.idle_interval_seconds
            )

    async def _signal_loop(self):
        cfg = get_engine_settings()
        while True:
            now = datetime.now(IST)
            for segment in SESSIONS:
                if can_enter(segment, now):
                    try:
                        await self.run_signals(segment=segment)
                    except Exception:
                        log.exception("Signal run failed for %s", segment)
            await asyncio.sleep(cfg.signal_interval_seconds)

    async def start(self):
        if self._tasks:
            return
        if not get_engine_settings().enabled:
            log.info("RA engine is disabled; background loops not started")
            return
        self._tasks = [
            asyncio.create_task(self._price_loop(), name="ra-price-loop"),
            asyncio.create_task(self._signal_loop(), name="ra-signal-loop"),
            asyncio.create_task(self._instrument_sync_loop(), name="ra-instrument-sync-loop"),
        ]
        log.info("RA engine started")

    async def stop(self):
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []


_engine: RAEngine | None = None


def get_engine() -> RAEngine:
    global _engine
    if _engine is None:
        _engine = RAEngine()
    return _engine
