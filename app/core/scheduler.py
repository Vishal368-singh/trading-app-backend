"""Dedicated APScheduler process for recurring market and research jobs."""
import asyncio
import logging
import os
import signal
from datetime import datetime, timedelta
from time import perf_counter
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text

# The scheduler is a separate process from the API. Register every mapped
# table (including users) before SQLAlchemy configures FK dependencies for
# system-managed scanner/algo inserts.
import app.db.model_registry  # noqa: F401

from app.modules.ra.engine.config import (
    IST, SESSIONS, can_enter, get_engine_settings, market_open,
)
from app.modules.ra.engine.logging_setup import setup_ra_logging

log = logging.getLogger(__name__)
SCHEDULER_LOCK_KEY = 7_141_213_342_829_001
_ACTIVE_JOB_TASKS: set[asyncio.Task] = set()


class SchedulerSettings(BaseSettings):
    """Validated scheduling settings, independent of the RA business settings."""

    SCHEDULER_ENABLED: bool = True
    SCHEDULER_TIMEZONE: str = "Asia/Kolkata"
    PRICE_REFRESH_INTERVAL: int = Field(default=20, ge=1)
    CLOSED_MARKET_REFRESH_INTERVAL: int = Field(default=600, ge=1)
    RA_SIGNAL_INTERVAL: int = Field(default=900, ge=1)
    SCANNER_INTERVAL: int = Field(default=300, ge=1)
    ALGO_INTERVAL: int = Field(default=60, ge=1)
    INSTRUMENT_REFRESH_INTERVAL: int = Field(default=86400, ge=1)
    INSTRUMENT_RETRY_INTERVAL: int = Field(default=3600, ge=1)
    SCHEDULER_MAX_INSTANCES: int = Field(default=1, ge=1)
    SCHEDULER_MISFIRE_GRACE_TIME: int = Field(default=60, ge=1)
    SCHEDULER_COALESCE: bool = True
    # The advisory lock owns one connection for the scheduler lifetime. Keep
    # additional capacity for overlapping scanner, price, and signal jobs.
    SCHEDULER_DB_POOL_SIZE: int = Field(default=4, ge=1)
    SCHEDULER_DB_MAX_OVERFLOW: int = Field(default=2, ge=0)
    SCHEDULER_SHUTDOWN_TIMEOUT_SECONDS: int = Field(default=50, ge=1)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("SCHEDULER_TIMEZONE")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("SCHEDULER_TIMEZONE must be a valid IANA timezone") from exc
        return value


async def _logged_job(job_id: str, func):
    started = perf_counter()
    log.info("scheduler job started: %s", job_id)
    try:
        result = await func()
    except Exception:
        log.exception("scheduler job failed: %s duration_seconds=%.3f", job_id, perf_counter() - started)
        return None
    log.info("scheduler job completed: %s duration_seconds=%.3f", job_id, perf_counter() - started)
    return result


def _async_job(job_id: str, func):
    async def run():
        task = asyncio.current_task()
        if task is not None:
            _ACTIVE_JOB_TASKS.add(task)
        try:
            return await _logged_job(job_id, func)
        finally:
            if task is not None:
                _ACTIVE_JOB_TASKS.discard(task)
    return run


def build_scheduler(engine_service, config: SchedulerSettings | None = None) -> AsyncIOScheduler:
    """Register each stable job ID once and return an unstarted scheduler."""
    cfg = config or SchedulerSettings()
    timezone = ZoneInfo(cfg.SCHEDULER_TIMEZONE)
    scheduler = AsyncIOScheduler(
        timezone=timezone,
        job_defaults={
            "max_instances": cfg.SCHEDULER_MAX_INSTANCES,
            "coalesce": cfg.SCHEDULER_COALESCE,
            "misfire_grace_time": cfg.SCHEDULER_MISFIRE_GRACE_TIME,
        },
    )

    async def refresh_prices(when_open: bool):
        now = datetime.now(IST)
        is_open = any(market_open(segment, now) for segment in SESSIONS)
        if is_open != when_open:
            return {"skipped": "market session does not match this refresh job"}
        return await engine_service.run_prices()

    async def generate_signals():
        now = datetime.now(IST)
        if not any(can_enter(segment, now) for segment in SESSIONS):
            log.info("RA signal job skipped: outside all segment entry windows at %s", now.isoformat())
            return {}
        try:
            # One combined run shares candle-cache entries across segments.
            result = await engine_service.run_signals()
            result_data = result if isinstance(result, dict) else {}
            if result_data.get("skipped"):
                log.info("RA signal job did not run: %s", result_data["skipped"])
            else:
                log.info(
                    "RA signal job result: scanned=%s created=%s skipped=%s errors=%s",
                    result_data.get("scanned", 0),
                    len(result_data.get("created", [])),
                    result_data.get("skipped", {}),
                    len(result_data.get("errors", [])),
                )
            return result
        except Exception:
            log.exception("RA signal job failed")
            return {"error": "signal generation failed; see scheduler log"}

    async def scanner_refresh():
        # Keep quote refreshes separate from candle-based RA signal generation.
        # The dedicated RA job below owns candle requests; running them here as
        # well would duplicate historical requests on every scanner interval.
        provision = await engine_service.ensure_system_research_templates()
        result = await engine_service.run_scanner_algo_cycle(
            run_scanners=True, run_algos=False,
        )
        return {"templates": provision, "scanner_algo": result}

    async def algo_execution():
        return await engine_service.run_scanner_algo_cycle(run_scanners=False, run_algos=True)

    async def instrument_refresh():
        try:
            result = await engine_service.run_instrument_sync()
        except Exception as exc:
            engine_service.last["instruments"] = {
                "at": datetime.now(IST).isoformat(), "error": str(exc),
            }
            scheduler.add_job(
                _async_job("instrument_master_retry", instrument_refresh),
                trigger=DateTrigger(
                    run_date=datetime.now(timezone) + timedelta(seconds=cfg.INSTRUMENT_RETRY_INTERVAL),
                    timezone=timezone,
                ),
                id="instrument_master_retry",
                replace_existing=True,
                max_instances=cfg.SCHEDULER_MAX_INSTANCES,
                coalesce=cfg.SCHEDULER_COALESCE,
                misfire_grace_time=cfg.SCHEDULER_MISFIRE_GRACE_TIME,
            )
            raise exc
        else:
            retry = scheduler.get_job("instrument_master_retry")
            if retry is not None:
                scheduler.remove_job("instrument_master_retry")
            return result

    defaults = {
        "replace_existing": True,
        "max_instances": cfg.SCHEDULER_MAX_INSTANCES,
        "coalesce": cfg.SCHEDULER_COALESCE,
        "misfire_grace_time": cfg.SCHEDULER_MISFIRE_GRACE_TIME,
    }

    def add_interval(job_id, seconds, func, *, run_immediately=False):
        scheduler.add_job(
            _async_job(job_id, func),
            trigger=IntervalTrigger(seconds=seconds, timezone=timezone),
            id=job_id,
            next_run_time=datetime.now(timezone) if run_immediately else None,
            **defaults,
        )

    ra_cfg = get_engine_settings()
    log.info(
        "scheduler feature settings: ra_enabled=%s scanner_auto_refresh_enabled=%s",
        ra_cfg.enabled, ra_cfg.scanner_auto_refresh_enabled,
    )
    if ra_cfg.enabled:
        add_interval("price_refresh_open", cfg.PRICE_REFRESH_INTERVAL,
                     lambda: refresh_prices(when_open=True))
        add_interval("price_refresh_closed", cfg.CLOSED_MARKET_REFRESH_INTERVAL,
                     lambda: refresh_prices(when_open=False))
        add_interval("ra_signal_generation", cfg.RA_SIGNAL_INTERVAL, generate_signals)
        add_interval("instrument_master_refresh", cfg.INSTRUMENT_REFRESH_INTERVAL,
                     instrument_refresh, run_immediately=True)
    else:
        log.warning(
            "RA signal generation is disabled by RA_ENABLED=false; "
            "no RA calls will be generated by the scheduler"
        )
    if ra_cfg.scanner_auto_refresh_enabled:
        add_interval("scanner_refresh", cfg.SCANNER_INTERVAL, scanner_refresh,
                     run_immediately=True)
        add_interval("algo_execution", cfg.ALGO_INTERVAL, algo_execution)

    return scheduler


async def _acquire_single_instance_lock(engine):
    """Hold a PostgreSQL advisory lock on a dedicated connection for this process."""
    connection = await engine.connect()
    try:
        acquired = await connection.scalar(
            text("SELECT pg_try_advisory_lock(:lock_key)"),
            {"lock_key": SCHEDULER_LOCK_KEY},
        )
    except Exception:
        await connection.close()
        raise
    if not acquired:
        await connection.close()
        raise RuntimeError("Another trading scheduler process holds the PostgreSQL advisory lock")
    return connection


class SchedulerRuntime:
    """Own the scheduler and PostgreSQL lock for one process lifetime."""

    def __init__(self, db_engine, engine_service, config: SchedulerSettings):
        self.db_engine = db_engine
        self.engine_service = engine_service
        self.config = config
        self.lock_connection = None
        self.scheduler = None

    async def start(self):
        self.lock_connection = await _acquire_single_instance_lock(self.db_engine)
        try:
            self.engine_service.scheduler_started_at = datetime.now(IST)
            self.engine_service.scanner_interval_seconds = self.config.SCANNER_INTERVAL
            self.scheduler = build_scheduler(self.engine_service, self.config)
            self.scheduler.start()
        except Exception:
            await self.lock_connection.close()
            self.lock_connection = None
            raise
        jobs = self.scheduler.get_jobs()
        log.info(
            "APScheduler started with %d jobs: %s",
            len(jobs),
            ", ".join(
                f"{job.id} next_run={job.next_run_time.isoformat() if job.next_run_time else 'pending'}"
                for job in jobs
            ),
        )

    async def stop(self):
        if self.scheduler is not None and self.scheduler.running:
            self.scheduler.pause()
            await asyncio.sleep(0)
            active = tuple(task for task in _ACTIVE_JOB_TASKS if not task.done())
            if active:
                _, pending = await asyncio.wait(
                    active, timeout=self.config.SCHEDULER_SHUTDOWN_TIMEOUT_SECONDS,
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
            # APScheduler 3.x cancels outstanding executor futures on shutdown,
            # so wait for our tracked coroutines above before stopping it.
            self.scheduler.shutdown(wait=False)
            await asyncio.sleep(0)
        if self.lock_connection is not None:
            await self.lock_connection.close()
            self.lock_connection = None
        await self.db_engine.dispose()
        log.info("APScheduler stopped and scheduler lock released")


async def run_scheduler(stop_event: asyncio.Event | None = None):
    """Run APScheduler until SIGINT/SIGTERM, then release DB resources cleanly."""
    cfg = SchedulerSettings()
    if not cfg.SCHEDULER_ENABLED:
        log.info("scheduler disabled by SCHEDULER_ENABLED")
        return

    setup_ra_logging()
    # These defaults are applied before the shared SQLAlchemy engine is built;
    # an explicit process environment can still override them.
    os.environ.setdefault("DB_POOL_SIZE", str(cfg.SCHEDULER_DB_POOL_SIZE))
    os.environ.setdefault("DB_MAX_OVERFLOW", str(cfg.SCHEDULER_DB_MAX_OVERFLOW))
    from app.db.session import engine as db_engine
    from app.modules.ra.engine.service import get_engine

    runtime = SchedulerRuntime(db_engine, get_engine(), cfg)
    event = stop_event or asyncio.Event()
    loop = asyncio.get_running_loop()
    installed_signals = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, event.set)
            installed_signals.append(sig)
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await runtime.start()
        await event.wait()
    finally:
        await runtime.stop()
        for sig in installed_signals:
            loop.remove_signal_handler(sig)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
