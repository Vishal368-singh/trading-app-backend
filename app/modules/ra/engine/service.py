"""RA, scanner, and algo business entry points shared by API and scheduler."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from app.db.session import get_db
from app.modules.ra.engine.angel_client import AngelOneClient
from app.modules.ra.engine.backfill import Backfiller
from app.modules.ra.engine.config import (
    IST, SESSIONS, get_engine_settings, market_open,
)
from app.modules.ra.engine.generator import SignalGenerator
from app.modules.ra.engine.tracker import PriceTracker
from app.modules.ra.instruments.service import InstrumentMasterService
from app.modules.ra.engine.config import (
    COMMODITY_FUTURES, COMMODITY_OPTIONS, EQUITY_SYMBOLS, INDEX_OPTIONS,
    STOCK_FUTURES,
)
from app.modules.algo.models import Algo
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
        self._instrument_lock = asyncio.Lock()
        self._price_lock = asyncio.Lock()
        self._scanner_algo_lock = asyncio.Lock()
        self._last_algo_snapshot: dict = {}
        self.scheduler_started_at: datetime | None = None
        self.scanner_interval_seconds: int | None = None
        self._backfill_task: asyncio.Task | None = None
        self.last: dict = {"signals": None, "prices": None, "instruments": None, "scanner_algo": None}

    async def run_signals(self, segment: str | None = None, force: bool = False) -> dict:
        async with db_session() as db:
            result = await self.generator.run(db, segment=segment, force=force)
        self.last["signals"] = {"at": datetime.now(IST).isoformat(), **result}
        return result

    async def run_instrument_sync(self) -> dict:
        async with self._instrument_lock:
            async with db_session() as db:
                result = await InstrumentMasterService(db).sync_all_instruments()
            self.last["instruments"] = {
                "at": datetime.now(IST).isoformat(), **result,
            }
            return result

    async def run_prices(self) -> dict:
        async with self._price_lock:
            async with db_session() as db:
                result = await self.tracker.run(db)
            self.last["prices"] = {"at": datetime.now(IST).isoformat(), **result}
            return result

    async def ensure_system_research_templates(self) -> dict:
        """Idempotently provision the RA-backed scanner/algo set for the scheduler."""
        definitions = (
            ("EQUITY", {
                "segment": "EQUITY", "symbols": EQUITY_SYMBOLS,
                "instrument_types": ["EQ"], "active_only": True,
            }),
            ("FO", {
                "segment": "FO",
                "underlying_symbols": sorted(set(INDEX_OPTIONS + STOCK_FUTURES)),
                "instrument_types": ["FUTIDX", "FUTSTK"], "active_only": True,
            }),
            ("COMMODITY", {
                "segment": "COMMODITY",
                "underlying_symbols": sorted(set(COMMODITY_FUTURES + COMMODITY_OPTIONS)),
                "instrument_types": ["FUTCOM"], "active_only": True,
            }),
        )
        created_scanners = created_algos = 0
        async with db_session() as db:
            for segment, criteria in definitions:
                scanner_name = f"RA Auto Scanner - {segment}"
                scanner = await db.scalar(
                    select(Scanner).where(
                        Scanner.is_system_managed.is_(True),
                        Scanner.name == scanner_name,
                    )
                )
                if scanner is None:
                    scanner = Scanner(
                        owner_id=None, name=scanner_name,
                        description="System-managed scanner using the RA target universe.",
                        criteria=criteria, is_active=True, is_system_managed=True,
                    )
                    db.add(scanner)
                    await db.flush()
                    created_scanners += 1
                else:
                    scanner.criteria = criteria
                    scanner.is_active = True

                algo_name = f"RA Auto Algo - {segment}"
                algo = await db.scalar(
                    select(Algo).where(
                        Algo.is_system_managed.is_(True),
                        Algo.scanner_id == scanner.id,
                        Algo.name == algo_name,
                    )
                )
                if algo is None:
                    algo = Algo(
                        owner_id=None, name=algo_name,
                        description="System-managed algo that records fresh RA signals.",
                        scanner_id=scanner.id,
                        config={"direction": "BUY", "quantity": 1},
                        is_active=True, is_system_managed=True,
                    )
                    db.add(algo)
                    created_algos += 1
                else:
                    algo.is_active = True
            await db.commit()
        log.info(
            "system research templates ready: scanners_created=%d algos_created=%d",
            created_scanners, created_algos,
        )
        return {"scanners_created": created_scanners, "algos_created": created_algos}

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

    async def run_scanner_algo_cycle(
        self,
        *,
        run_scanners: bool,
        run_algos: bool,
        force_algos: bool = False,
        force_scanners: bool = False,
    ):
        if self._scanner_algo_lock.locked():
            return {"skipped": "a scanner/algo cycle is already running"}
        async with self._scanner_algo_lock:
            return await self._run_scanner_algo_cycle(
                run_scanners=run_scanners, run_algos=run_algos,
                force_algos=force_algos, force_scanners=force_scanners,
            )

    async def _run_scanner_algo_cycle(
        self,
        *,
        run_scanners: bool,
        run_algos: bool,
        force_algos: bool = False,
        force_scanners: bool = False,
    ):
        cfg = get_engine_settings()
        started_at = datetime.now(IST)
        open_segments = {
            segment for segment in SESSIONS if market_open(segment, started_at)
        }
        if not open_segments:
            self.last["scanner_algo"] = {
                "at": started_at.isoformat(), "skipped": "all markets closed",
            }
            log.info("scanner/algo cycle skipped: all markets closed")
            return self.last["scanner_algo"]
        # scanner_id -> (successful snapshot, stale fallback, last refresh error)
        scanner_runs: dict = {}
        errors = []
        scanned = attempted_scans = generated = stale_algos = failed_algos = 0
        try:
            async with db_session() as db:
                scanner_ids = (await db.scalars(
                    select(Scanner.id).where(Scanner.is_active.is_(True)).order_by(Scanner.created_at)
                )).all() if run_scanners else []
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
                    schedule = (scanner.criteria or {}).get("schedule") or {}
                    if not scanner.is_system_managed:
                        if not schedule.get("enabled"):
                            continue
                        last_run = await db.scalar(
                            select(ScannerRun.created_at)
                            .where(ScannerRun.scanner_id == scanner.id)
                            .order_by(ScannerRun.created_at.desc()).limit(1)
                        )
                        interval = max(1, int(schedule.get("interval_minutes", 15)))
                        if (
                            not force_scanners and last_run is not None
                            and datetime.now(timezone.utc) - last_run.astimezone(timezone.utc)
                            < timedelta(minutes=interval)
                        ):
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
                )).all() if run_algos else []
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
                    if source is None and not run_scanners:
                        scanner = await db.scalar(
                            select(Scanner).where(Scanner.id == algo.scanner_id)
                        )
                        if scanner is None:
                            raise RuntimeError("linked scanner no longer exists")
                        criteria_segment = (scanner.criteria or {}).get("segment")
                        if criteria_segment and criteria_segment not in open_segments:
                            continue
                        scanner_run = await db.scalar(
                            select(ScannerRun)
                            .where(
                                ScannerRun.scanner_id == algo.scanner_id,
                                ScannerRun.status.in_(("completed", "partial")),
                            )
                            .order_by(ScannerRun.created_at.desc())
                            .limit(1)
                        )
                        if (
                            scanner_run is not None
                            and self.scheduler_started_at is not None
                            and scanner_run.created_at < self.scheduler_started_at
                        ):
                            continue
                        refresh_interval = self.scanner_interval_seconds or cfg.scanner_refresh_interval_seconds
                        snapshot_age = (
                            datetime.now(timezone.utc) - scanner_run.created_at.astimezone(timezone.utc)
                            if scanner_run.created_at else timedelta.max
                        )
                        source = (
                            scanner_run,
                            snapshot_age > timedelta(seconds=refresh_interval * 2),
                            None,
                        )
                        scanner_runs[algo.scanner_id] = source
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
                        if (
                            not force_algos
                            and self._last_algo_snapshot.get(algo_id) == scanner_run.id
                        ):
                            continue
                        await service.run_from_scan(algo, scanner_run, stale=stale)
                        self._last_algo_snapshot[algo_id] = scanner_run.id
                        generated += 1
                        stale_algos += int(stale)
            except Exception as exc:
                failed_algos += 1
                errors.append(f"algo {algo_id}: {exc}")
                log.exception("Scheduled algo run failed for %s", algo_id)
                # Keep failures visible in algo history. Use a new session
                # because the failed operation may have invalidated its one.
                try:
                    async with db_session() as failure_db:
                        failed_algo = await failure_db.scalar(
                            select(Algo).where(Algo.id == algo_id, Algo.is_active.is_(True))
                        )
                        if failed_algo is not None:
                            await AlgoService(failure_db).record_failure(failed_algo, str(exc))
                except Exception:
                    log.exception("Could not persist failed algo run for %s", algo_id)

        self.last["scanner_algo"] = {
            "at": started_at.isoformat(), "scanners_refreshed": scanned,
            "scanner_attempts": attempted_scans,
            "algos_run": generated, "algos_failed": failed_algos,
            "algos_using_stale_snapshot": stale_algos,
            "errors": errors,
        }
        log.info(
            "scanner/algo cycle: scanners_active=%d scanner_attempts=%d "
            "scanners_refreshed=%d algos_active=%d algos_run=%d "
            "algos_failed=%d stale_algos=%d errors=%d",
            len(scanner_ids), attempted_scans, scanned, len(algo_ids),
            generated, failed_algos, stale_algos, len(errors),
        )
        return self.last["scanner_algo"]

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



_engine: RAEngine | None = None


def get_engine() -> RAEngine:
    global _engine
    if _engine is None:
        _engine = RAEngine()
    return _engine
