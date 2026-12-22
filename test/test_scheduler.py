import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core import scheduler as scheduler_module


class FakeConnection:
    def __init__(self, acquired=True):
        self.acquired = acquired
        self.closed = False
        self.statement = None

    async def scalar(self, statement, params):
        self.statement = str(statement)
        assert params["lock_key"] == scheduler_module.SCHEDULER_LOCK_KEY
        return self.acquired

    async def close(self):
        self.closed = True


class FakeDatabaseEngine:
    def __init__(self, connection):
        self.connection = connection
        self.disposed = False

    async def connect(self):
        return self.connection

    async def dispose(self):
        self.disposed = True


class FakeRAService:
    def __init__(self):
        self.last = {"instruments": None}
        self.calls = []

    async def run_prices(self):
        self.calls.append("prices")

    async def run_signals(self, **kwargs):
        self.calls.append(("signals", kwargs.get("segment")))

    async def ensure_system_research_templates(self):
        self.calls.append("templates")
        return {"scanners_created": 3, "algos_created": 3}

    async def run_instrument_sync(self):
        self.calls.append("instruments")

    async def run_scanner_algo_cycle(self, **kwargs):
        self.calls.append(("scanner_algo", kwargs))


def test_scheduler_import_registers_all_fk_target_models():
    from app.db.base import Base

    assert "users" in Base.metadata.tables
    assert "scanners" in Base.metadata.tables
    assert "algos" in Base.metadata.tables


def test_scheduler_registers_stable_jobs_and_uses_environment_intervals(monkeypatch):
    monkeypatch.setenv("ALGO_INTERVAL", "77")
    config = scheduler_module.SchedulerSettings(
        _env_file=None,
        PRICE_REFRESH_INTERVAL=13,
        CLOSED_MARKET_REFRESH_INTERVAL=29,
        RA_SIGNAL_INTERVAL=31,
        SCANNER_INTERVAL=37,
        INSTRUMENT_REFRESH_INTERVAL=41,
        SCHEDULER_MAX_INSTANCES=1,
        SCHEDULER_MISFIRE_GRACE_TIME=17,
        SCHEDULER_COALESCE=True,
    )
    assert config.ALGO_INTERVAL == 77
    monkeypatch.setattr(
        scheduler_module,
        "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=True),
    )

    scheduler = scheduler_module.build_scheduler(FakeRAService(), config)
    jobs = {job.id: job for job in scheduler.get_jobs()}

    assert set(jobs) == {
        "price_refresh_open", "price_refresh_closed", "ra_signal_generation",
        "scanner_refresh", "algo_execution", "instrument_master_refresh",
    }
    expected = {
        "price_refresh_open": 13,
        "price_refresh_closed": 29,
        "ra_signal_generation": 31,
        "scanner_refresh": 37,
        "algo_execution": 77,
        "instrument_master_refresh": 41,
    }
    for job_id, seconds in expected.items():
        job = jobs[job_id]
        assert job.trigger.interval.total_seconds() == seconds
        assert job.max_instances == 1
        assert job.coalesce is True
        assert job.misfire_grace_time == 17


def test_scheduler_settings_reject_invalid_intervals_and_timezones():
    with pytest.raises(ValueError):
        scheduler_module.SchedulerSettings(_env_file=None, ALGO_INTERVAL=0)
    with pytest.raises(ValueError):
        scheduler_module.SchedulerSettings(_env_file=None, SCHEDULER_TIMEZONE="Mars/Olympus")


def test_scheduler_executes_async_jobs_and_isolates_job_failures():
    async def check():
        service = FakeRAService()
        config = scheduler_module.SchedulerSettings(_env_file=None)
        scheduler = scheduler_module.build_scheduler(service, config)
        await scheduler.get_job("algo_execution").func()
        assert service.calls == [(
            "scanner_algo", {"run_scanners": False, "run_algos": True},
        )]

        async def fail():
            raise RuntimeError("controlled job failure")

        assert await scheduler_module._logged_job("isolated_failure", fail) is None
        assert service.calls == [(
            "scanner_algo", {"run_scanners": False, "run_algos": True},
        )]

    asyncio.run(check())


def test_scanner_refresh_does_not_duplicate_ra_signal_generation():
    async def check():
        service = FakeRAService()
        scheduler = scheduler_module.build_scheduler(
            service, scheduler_module.SchedulerSettings(_env_file=None),
        )
        result = await scheduler.get_job("scanner_refresh").func()

        assert service.calls == [
            "templates",
            ("scanner_algo", {"run_scanners": True, "run_algos": False}),
        ]
        assert "signals" not in result
        assert result["templates"] == {"scanners_created": 3, "algos_created": 3}

    asyncio.run(check())


def test_ra_signal_job_runs_once_when_segments_are_open(monkeypatch):
    monkeypatch.setattr(scheduler_module, "can_enter", lambda segment, now: True)
    monkeypatch.setattr(
        scheduler_module, "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=False),
    )

    async def check():
        service = FakeRAService()
        scheduler = scheduler_module.build_scheduler(
            service, scheduler_module.SchedulerSettings(_env_file=None),
        )
        result = await scheduler.get_job("ra_signal_generation").func()

        assert service.calls == [("signals", None)]
        assert result is None

    asyncio.run(check())


def test_scheduler_runtime_holds_lock_and_shuts_down_gracefully(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=True),
    )

    async def check():
        connection = FakeConnection()
        database = FakeDatabaseEngine(connection)
        runtime = scheduler_module.SchedulerRuntime(
            database, FakeRAService(), scheduler_module.SchedulerSettings(_env_file=None),
        )
        await runtime.start()
        assert runtime.scheduler.running
        assert len(runtime.scheduler.get_jobs()) == 6
        await runtime.stop()
        assert not runtime.scheduler.running
        assert connection.closed
        assert database.disposed

        restarted_connection = FakeConnection()
        restarted = scheduler_module.SchedulerRuntime(
            database, FakeRAService(), scheduler_module.SchedulerSettings(_env_file=None),
        )
        restarted.db_engine.connection = restarted_connection
        await restarted.start()
        assert restarted.scheduler.running
        await restarted.stop()
        assert restarted_connection.closed

    asyncio.run(check())


def test_instrument_refresh_failure_schedules_configured_retry(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_engine_settings",
        lambda: SimpleNamespace(enabled=True, scanner_auto_refresh_enabled=False),
    )

    class FlakyService(FakeRAService):
        async def run_instrument_sync(self):
            self.calls.append("instruments")
            if self.calls.count("instruments") == 1:
                raise RuntimeError("temporary provider failure")
            return {"updated": True}

    async def check():
        config = scheduler_module.SchedulerSettings(
            _env_file=None, INSTRUMENT_RETRY_INTERVAL=23,
        )
        service = FlakyService()
        scheduler = scheduler_module.build_scheduler(service, config)
        await scheduler.get_job("instrument_master_refresh").func()

        retry = scheduler.get_job("instrument_master_retry")
        assert retry is not None
        assert retry.trigger.run_date.tzinfo is not None
        assert 0 < (retry.trigger.run_date - scheduler_module.datetime.now(
            scheduler_module.ZoneInfo(config.SCHEDULER_TIMEZONE)
        )).total_seconds() <= 23

        await retry.func()
        assert service.calls == ["instruments", "instruments"]
        assert scheduler.get_job("instrument_master_retry") is None

    asyncio.run(check())


def test_second_scheduler_process_is_rejected():
    async def check():
        connection = FakeConnection(acquired=False)
        with pytest.raises(RuntimeError, match="Another trading scheduler"):
            await scheduler_module._acquire_single_instance_lock(
                FakeDatabaseEngine(connection),
            )
        assert connection.closed

    asyncio.run(check())


def test_scheduler_shutdown_waits_for_active_async_jobs(monkeypatch):
    monkeypatch.setattr(
        scheduler_module,
        "get_engine_settings",
        lambda: SimpleNamespace(enabled=False, scanner_auto_refresh_enabled=False),
    )

    async def check():
        connection = FakeConnection()
        database = FakeDatabaseEngine(connection)
        runtime = scheduler_module.SchedulerRuntime(
            database,
            FakeRAService(),
            scheduler_module.SchedulerSettings(
                _env_file=None, SCHEDULER_SHUTDOWN_TIMEOUT_SECONDS=2,
            ),
        )
        await runtime.start()
        release = asyncio.Event()

        async def job():
            await release.wait()

        task = asyncio.create_task(scheduler_module._async_job("controlled", job)())
        await asyncio.sleep(0)
        asyncio.get_running_loop().call_later(0.01, release.set)
        await runtime.stop()

        assert task.done()
        assert not task.cancelled()

    asyncio.run(check())


def test_api_health_starts_without_scheduler(monkeypatch):
    from app import main

    def scheduler_must_not_start(*_args, **_kwargs):
        raise AssertionError("API lifespan must not start APScheduler")

    monkeypatch.setattr(scheduler_module.AsyncIOScheduler, "start", scheduler_must_not_start)
    monkeypatch.setattr(
        main, "db_engine", SimpleNamespace(dispose=lambda: asyncio.sleep(0)),
    )
    with TestClient(main.app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"

