"""Redis cache for chart candles, isolated from chart calculation logic."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.modules.ra.engine.config import IST

log = logging.getLogger(__name__)

CACHE_PREFIX = "trading:chart-candles:v1:"
TTL_SECONDS = {
    "1m": 15,
    "3m": 20,
    "5m": 30,
    "10m": 40,
    "15m": 60,
    "30m": 90,
    "1h": 180,
    "1d": 300,
    "1w": 900,
}
_client: Redis | None = None


def _redis() -> Redis:
    global _client
    if _client is None:
        _client = Redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
    return _client


def _bucket(value: datetime, interval: str) -> datetime:
    if interval in {"1d", "1w"}:
        local = value.astimezone(IST)
        day = local.replace(hour=0, minute=0, second=0, microsecond=0)
        if interval == "1w":
            day -= timedelta(days=day.weekday())
        return day.astimezone(timezone.utc)
    seconds = {"1m": 60, "3m": 180, "5m": 300, "10m": 600, "15m": 900,
               "30m": 1800, "1h": 3600}[interval]
    timestamp = int(value.timestamp())
    return datetime.fromtimestamp(timestamp - timestamp % seconds, tz=timezone.utc)


def _cache_key(instrument_id: str, interval: str, start: datetime, end: datetime) -> str:
    # Round request bounds to candle buckets so repeated default-range requests
    # share a key even though their `end=now` timestamps differ slightly.
    start_key = _bucket(start, "1d" if interval == "1w" else interval).isoformat()
    end_key = _bucket(end, interval).isoformat()
    raw = json.dumps([instrument_id, interval, start_key, end_key], separators=(",", ":"))
    return CACHE_PREFIX + hashlib.sha256(raw.encode()).hexdigest()


async def initialize_chart_cache() -> None:
    """Check Redis at startup and log whether the chart cache is available."""
    try:
        await _redis().ping()
    except (RedisError, ValueError) as exc:
        log.warning("Chart Redis cache disabled: %s", type(exc).__name__)
    else:
        log.info("Chart Redis cache enabled")


async def get_or_fetch_candles(
    instrument_id: str,
    interval: str,
    start: datetime,
    end: datetime,
    fetch: Callable[[], Awaitable[list[dict]]],
) -> tuple[list[dict], bool]:
    """Return cached candles or fetch and cache them; Redis failures fail open."""
    key = _cache_key(instrument_id, interval, start, end)
    try:
        client = _redis()
    except (RedisError, ValueError) as exc:
        log.warning("Chart Redis cache configuration unavailable: %s", type(exc).__name__)
        return await fetch(), False

    try:
        cached = await client.get(key)
        if cached is not None:
            log.info("Chart candle cache hit interval=%s", interval)
            return json.loads(cached), True
    except (RedisError, ValueError) as exc:
        log.warning("Chart Redis cache read failed: %s", type(exc).__name__)

    lock = client.lock(f"{key}:lock", timeout=90, blocking_timeout=20)
    acquired = False
    try:
        acquired = await lock.acquire()
        if acquired:
            try:
                cached = await client.get(key)
                if cached is not None:
                    log.info("Chart candle cache hit interval=%s", interval)
                    return json.loads(cached), True
            except (RedisError, ValueError) as exc:
                log.warning("Chart Redis cache recheck failed: %s", type(exc).__name__)

        if not acquired:
            try:
                cached = await client.get(key)
                if cached is not None:
                    log.info("Chart candle cache hit interval=%s", interval)
                    return json.loads(cached), True
            except (RedisError, ValueError) as exc:
                log.warning("Chart Redis cache recheck failed: %s", type(exc).__name__)

        log.info("Chart candle cache miss interval=%s", interval)
        candles = await fetch()
        try:
            await client.set(key, json.dumps(candles, separators=(",", ":")), ex=TTL_SECONDS[interval])
        except RedisError as exc:
            log.warning("Chart Redis cache write failed: %s", type(exc).__name__)
        return candles, False
    except RedisError as exc:
        # Keep charts usable if Redis is unavailable; the provider remains the
        # source of truth and the cache is an optimization only.
        log.warning("Chart Redis cache unavailable: %s", type(exc).__name__)
        return await fetch(), False
    finally:
        if acquired:
            try:
                await lock.release()
            except RedisError:
                pass


async def close_chart_cache() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
