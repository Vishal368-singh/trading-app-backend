"""Resolve stable instrument logos from the backend-maintained CDN catalog."""
import json
from functools import lru_cache
from pathlib import Path
from contextvars import ContextVar, Token
from urllib.parse import quote

from app.core.config import settings

CATALOG_PATH = Path(__file__).resolve().parents[3] / "static" / "logos" / "logo-map.json"
_request_origin: ContextVar[str | None] = ContextVar("public_logo_origin", default=None)


def bind_request_origin(origin: str) -> Token:
    return _request_origin.set(origin.rstrip("/"))


def reset_request_origin(token: Token) -> None:
    _request_origin.reset(token)


def public_base_url() -> str:
    configured = settings.PUBLIC_BASE_URL.strip().rstrip("/")
    if configured:
        return configured
    return (_request_origin.get() or f"http://localhost:{settings.PORT}").rstrip("/")


@lru_cache(maxsize=1)
def _catalog() -> dict[str, dict[str, str]]:
    try:
        with CATALOG_PATH.open(encoding="utf-8") as catalog_file:
            value = json.load(catalog_file)
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def logo_url_for(segment: str | None, *symbols: str | None) -> str | None:
    if not segment:
        return None
    segment_logos = _catalog().get(segment.upper(), {})
    if not isinstance(segment_logos, dict):
        return None
    for symbol in symbols:
        key = (symbol or "").strip().upper()
        value = segment_logos.get(key)
        if isinstance(value, str) and value:
            path = quote(value, safe="/")
            return f"{public_base_url()}/static/logos/{path}"
    return None
