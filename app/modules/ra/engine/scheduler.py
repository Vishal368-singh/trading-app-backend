"""Background loops. No extra dependency: plain asyncio tasks."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime

from app.db.session import get_db
from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.config import (
    IST, SESSIONS, can_enter, get_engine_settings, market_open,
)
from app.modules.ra.engine.generator import SignalGenerator
from app.modules.ra.engine.tracker import PriceTracker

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
        self.last: dict = {"signals": None, "prices": None}

    async def run_signals(self, segment: str | None = None, force: bool = False) -> dict:
        async with db_session() as db:
            result = await self.generator.run(db, segment=segment, force=force)
        self.last["signals"] = {"at": datetime.now(IST).isoformat(), **result}
        return result

    async def run_prices(self) -> dict:
        async with db_session() as db:
            result = await self.tracker.run(db)
        self.last["prices"] = {"at": datetime.now(IST).isoformat(), **result}
        return result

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
        self._tasks = [
            asyncio.create_task(self._price_loop(), name="ra-price-loop"),
            asyncio.create_task(self._signal_loop(), name="ra-signal-loop"),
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
