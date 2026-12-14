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
from app.modules.algo.models import Algo, AlgoRun
from app.modules.algo.service import AlgoService
from app.modules.scanner.models import Scanner, ScannerRun
from app.modules.scanner.service import ScannerService
from sqlalchemy import select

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
        self.last: dict = {"signals": None, "prices": None, "instruments": None, "scanner_algo": None}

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

    async def _scanner_algo_loop(self):
        cfg = get_engine_settings()
        interval = max(cfg.scanner_refresh_interval_seconds, 1)
        while True:
            started_at = datetime.now(IST)
            open_segments = {
                segment for segment in SESSIONS if market_open(segment, started_at)
            }
            if not open_segments:
                self.last["scanner_algo"] = {
                    "at": started_at.isoformat(), "skipped": "all markets closed",
                    "interval_seconds": max(interval, 600),
                }
                log.info("scanner/algo cycle skipped: all markets closed")
                await asyncio.sleep(max(interval, 600))
                continue
            # scanner_id -> (successful snapshot, stale fallback, last refresh error)
            scanner_runs: dict = {}
            errors = []
            scanned = attempted_scans = generated = stale_algos = failed_algos = 0
            try:
                async with db_session() as db:
                    scanner_ids = (await db.scalars(
                        select(Scanner.id).where(Scanner.is_active.is_(True)).order_by(Scanner.created_at)
                    )).all()
            except Exception as exc:
                scanner_ids = []
                errors.append(f"scanner list: {exc}")
                log.exception("Scheduled scanner list failed")
            for scanner_id in scanner_ids:
                try:
                    async with db_session() as db:
                        scanner = await db.scalar(
                            select(Scanner).where(Scanner.id == scanner_id, Scanner.is_active.is_(True))
                        )
                        if scanner is None:
                            continue
                        criteria_segment = (scanner.criteria or {}).get("segment")
                        if criteria_segment and criteria_segment not in open_segments:
                            continue
                        attempted_scans += 1
                        scanner_run = await ScannerService(db).run(
                            scanner, cfg.scanner_max_candidates, active_segments=open_segments
                        )
                    scanner_runs[scanner_id] = (scanner_run, False, None)
                    scanned += 1
                except Exception as exc:
                    errors.append(f"scanner {scanner_id}: {exc}")
                    log.exception("Scheduled scanner refresh failed for %s", scanner_id)
                    failed_run = await self._record_scanner_failure(scanner_id, exc)
                    if failed_run is None:
                        errors.append(f"scanner {scanner_id}: failed run could not be persisted")
                    fallback = await self._latest_scanner_snapshot(scanner_id)
                    scanner_runs[scanner_id] = (fallback, True, str(exc))

            try:
                async with db_session() as db:
                    algo_ids = (await db.scalars(
                        select(Algo.id).where(Algo.is_active.is_(True)).order_by(Algo.created_at)
                    )).all()
            except Exception as exc:
                algo_ids = []
                errors.append(f"algo list: {exc}")
                log.exception("Scheduled algo list failed")
            for algo_id in algo_ids:
                try:
                    async with db_session() as db:
                        algo = await db.scalar(select(Algo).where(Algo.id == algo_id, Algo.is_active.is_(True)))
                        if algo is None:
                            continue
                        source = scanner_runs.get(algo.scanner_id)
                        if source is None:
                            # An active algo is an explicit request to use its scanner,
                            # even if that scanner is paused for standalone refreshes.
                            scanner = await db.scalar(
                                select(Scanner).where(Scanner.id == algo.scanner_id)
                            )
                            if scanner is None:
                                raise RuntimeError("linked scanner no longer exists")
                            criteria_segment = (scanner.criteria or {}).get("segment")
                            if criteria_segment and criteria_segment not in open_segments:
                                continue
                            try:
                                attempted_scans += 1
                                scanner_run = await ScannerService(db).run(
                                    scanner, cfg.scanner_max_candidates,
                                    active_segments=open_segments,
                                )
                                scanned += 1
                                source = (scanner_run, False, None)
                                scanner_runs[algo.scanner_id] = source
                            except Exception as exc:
                                errors.append(f"scanner {algo.scanner_id} for algo {algo_id}: {exc}")
                                log.exception(
                                    "On-demand scanner refresh failed for active algo %s", algo_id
                                )
                                await db.rollback()
                                failed_run = await self._record_scanner_failure(
                                    algo.scanner_id, exc
                                )
                                if failed_run is None:
                                    errors.append(
                                        f"scanner {algo.scanner_id}: failed run could not be persisted"
                                    )
                                scanner_runs[algo.scanner_id] = (
                                    await self._latest_scanner_snapshot(algo.scanner_id),
                                    True,
                                    str(exc),
                                )
                                source = scanner_runs[algo.scanner_id]
                                # Rollback expires ORM instances; reload the active algo
                                # before recording a failed or stale run below.
                                algo = await db.scalar(
                                    select(Algo).where(
                                        Algo.id == algo_id,
                                        Algo.is_active.is_(True),
                                    )
                                )
                                if algo is None:
                                    continue

                        scanner_run, stale, refresh_error = source
                        service = AlgoService(db)
                        if scanner_run is None:
                            await service.record_failure(algo)
                            failed_algos += 1
                            errors.append(
                                f"algo {algo_id}: no successful scanner snapshot is available"
                                + (f"; refresh failed: {refresh_error}" if refresh_error else "")
                            )
                        else:
                            await service.run_from_scan(algo, scanner_run, stale=stale)
                            generated += 1
                            stale_algos += int(stale)
                except Exception as exc:
                    failed_algos += 1
                    errors.append(f"algo {algo_id}: {exc}")
                    log.exception("Scheduled algo run failed for %s", algo_id)

            self.last["scanner_algo"] = {
                "at": started_at.isoformat(), "scanners_refreshed": scanned,
                "scanner_attempts": attempted_scans,
                "algos_run": generated, "algos_failed": failed_algos,
                "algos_using_stale_snapshot": stale_algos,
                "errors": errors,
                "interval_seconds": interval,
            }
            log.info(
                "scanner/algo cycle: scanners_active=%d scanner_attempts=%d "
                "scanners_refreshed=%d algos_active=%d algos_run=%d "
                "algos_failed=%d stale_algos=%d errors=%d",
                len(scanner_ids), attempted_scans, scanned, len(algo_ids),
                generated, failed_algos, stale_algos, len(errors),
            )
            await asyncio.sleep(interval)

    async def _latest_scanner_snapshot(self, scanner_id):
        """Return the latest successful snapshot, if one exists."""
        async with db_session() as db:
            return await db.scalar(
                select(ScannerRun)
                .where(
                    ScannerRun.scanner_id == scanner_id,
                    ScannerRun.status.in_(("completed", "partial")),
                )
                .order_by(ScannerRun.created_at.desc())
                .limit(1)
            )

    async def _record_scanner_failure(self, scanner_id, exc):
        """Keep provider/scan failures visible in the scanner run history."""
        try:
            async with db_session() as db:
                run = ScannerRun(
                    scanner_id=scanner_id,
                    status="failed",
                    matched_count=0,
                    results=[],
                    quote_summary={
                        "provider": "angel_one",
                        "error": str(exc),
                        "failed_at": datetime.now(IST).isoformat(),
                    },
                )
                db.add(run)
                await db.commit()
                await db.refresh(run)
                return run
        except Exception:
            log.exception("Could not persist failed scanner run for %s", scanner_id)
            return None

    async def start(self):
        if self._tasks:
            return
        cfg = get_engine_settings()
        if cfg.enabled:
            self._tasks = [
                asyncio.create_task(self._price_loop(), name="ra-price-loop"),
                asyncio.create_task(self._signal_loop(), name="ra-signal-loop"),
                asyncio.create_task(self._instrument_sync_loop(), name="ra-instrument-sync-loop"),
            ]
        else:
            log.info("RA research engine is disabled")
        if cfg.scanner_auto_refresh_enabled:
            self._tasks.append(asyncio.create_task(self._scanner_algo_loop(), name="ra-scanner-algo-loop"))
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
