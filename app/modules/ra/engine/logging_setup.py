"""File logging for the RA module.

logs/ra_engine.log : engine activity, warnings, errors (everything under app.modules.ra)
logs/ra_audit.log  : one JSON line per change to a call (who / what / when)

Search a call's whole history:   findstr <call-id> logs\\ra_audit.log
"""
import json
import logging
import os
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler

from app.modules.ra.engine.config import IST, get_engine_settings

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
_audit_logger = logging.getLogger("ra.audit")


class _ISTFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, IST).isoformat(timespec="seconds")


def _handler(path: str, level: int, tag: str) -> TimedRotatingFileHandler:
    # new file every midnight, last 30 days kept
    handler = TimedRotatingFileHandler(path, when="midnight", backupCount=30, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(_ISTFormatter(_FORMAT))
    handler._ra_tag = tag
    return handler


def _has(logger: logging.Logger, tag: str) -> bool:
    return any(getattr(h, "_ra_tag", None) == tag for h in logger.handlers)


def setup_ra_logging() -> None:
    """Call once at startup. Safe to call again (no duplicate handlers)."""
    cfg = get_engine_settings()
    os.makedirs(cfg.log_dir, exist_ok=True)
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)

    main = logging.getLogger("app.modules.ra")
    main.setLevel(level)
    if not _has(main, "main"):
        main.addHandler(_handler(os.path.join(cfg.log_dir, "ra_engine.log"), level, "main"))

    chart_cache = logging.getLogger("app.modules.charts.cache")
    chart_cache.setLevel(level)
    chart_cache.propagate = False
    if not _has(chart_cache, "chart-cache-file"):
        chart_cache.addHandler(
            _handler(os.path.join(cfg.log_dir, "ra_engine.log"), level, "chart-cache-file")
        )
    if not _has(chart_cache, "chart-cache-console"):
        console = logging.StreamHandler()
        console.setLevel(level)
        console.setFormatter(_ISTFormatter(_FORMAT))
        console._ra_tag = "chart-cache-console"
        chart_cache.addHandler(console)

    api = logging.getLogger("app.api")
    api.setLevel(level)
    if not _has(api, "api"):
        api.addHandler(_handler(os.path.join(cfg.log_dir, "api_requests.log"), level, "api"))

    _audit_logger.setLevel(logging.INFO)
    _audit_logger.propagate = False          # audit lines go only to the audit file
    if not _has(_audit_logger, "audit"):
        _audit_logger.addHandler(_handler(os.path.join(cfg.log_dir, "ra_audit.log"), logging.INFO, "audit"))


def log_inserts(source: str, calls: int, legs: int) -> None:
    """Record how many call records and legs a workflow inserted."""
    logging.getLogger("app.modules.ra").info(
        "Inserted calls source=%s calls=%d legs=%d", source, calls, legs
    )


def audit(event: str, **fields) -> None:
    """One line per change:  call_approved | {"call_id": "...", "by": "rahul"}"""
    _audit_logger.info("%s | %s", event, json.dumps(fields, default=str, ensure_ascii=False))
