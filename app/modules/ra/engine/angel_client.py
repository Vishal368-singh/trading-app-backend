"""Async Angel One SmartAPI client: TOTP login, LTP quotes, candles."""
import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime

import httpx
import pyotp

from app.modules.ra.engine.config import AngelSettings, get_angel_settings

log = logging.getLogger(__name__)

LOGIN_PATH = "/rest/auth/angelbroking/user/v1/loginByPassword"
QUOTE_PATH = "/rest/secure/angelbroking/market/v1/quote/"
CANDLE_PATH = "/rest/secure/angelbroking/historical/v1/getCandleData"

AUTH_ERROR_CODES = {"AG8001", "AG8002", "AG8003", "AB8050", "AB8051"}
MAX_TOKENS_PER_QUOTE = 50          # Angel One limit per request


class AngelOneError(Exception):
    pass


@dataclass(frozen=True)
class Candle:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class _Throttle:
    """Keeps a minimum gap between calls (Angel One: quote 1/s, candles 3/s)."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self):
        async with self._lock:
            delay = self._last + self.min_interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class AngelOneClient:

    def __init__(
        self,
        settings: AngelSettings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings or get_angel_settings()
        self._transport = transport
        self._jwt: str | None = None
        self._login_lock = asyncio.Lock()
        self._quote_gate = _Throttle(self.settings.quote_min_interval_seconds)
        self._candle_gate = _Throttle(self.settings.candle_min_interval_seconds)

    # ---------------- auth ----------------
    def _headers(self, auth: bool) -> dict:
        s = self.settings
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": s.client_local_ip,
            "X-ClientPublicIP": s.client_public_ip,
            "X-MACAddress": s.mac_address,
            "X-PrivateKey": s.api_key,
        }
        if auth and self._jwt:
            headers["Authorization"] = f"Bearer {self._jwt}"
        return headers

    async def login(self, force: bool = False) -> None:
        async with self._login_lock:
            if self._jwt and not force:
                return
            if not self.settings.configured:
                raise AngelOneError(
                    "Angel One credentials missing: set ANGEL_API_KEY, "
                    "ANGEL_CLIENT_CODE, ANGEL_PIN and ANGEL_TOTP_SECRET."
                )
            payload = {
                "clientcode": self.settings.client_code,
                "password": self.settings.pin,
                "totp": pyotp.TOTP(self.settings.totp_secret).now(),
            }
            data = await self._post(LOGIN_PATH, payload, auth=False)
            token = (data or {}).get("jwtToken")
            if not token:
                raise AngelOneError("Login succeeded but no jwtToken returned.")
            self._jwt = token.removeprefix("Bearer ").strip()
            log.info("Angel One login OK")

    # ---------------- transport ----------------
    async def _post(self, path: str, payload: dict, *, gate=None, auth: bool = True):
        last_error = "unknown error"
        for attempt in range(4):
            if auth:
                await self.login()
            if gate:
                await gate.wait()

            try:
                async with httpx.AsyncClient(
                    base_url=self.settings.base_url,
                    timeout=self.settings.timeout_seconds,
                    transport=self._transport,
                ) as http:
                    resp = await http.post(path, json=payload, headers=self._headers(auth))
            except httpx.HTTPError as exc:
                raise AngelOneError("Unable to connect to Angel One market data service.") from exc

            text = resp.text
            if "exceeding access rate" in text.lower() or resp.status_code == 429:
                last_error = "rate limited"
                await asyncio.sleep(1.5 * (attempt + 1))
                continue

            if auth and resp.status_code in (401, 403):
                self._jwt = None            # session expired, log in again
                last_error = f"HTTP {resp.status_code}"
                continue

            try:
                body = resp.json()
            except ValueError:
                raise AngelOneError(f"Non-JSON response (HTTP {resp.status_code})")

            if body.get("status") is False or body.get("success") is False:
                code = str(body.get("errorcode") or body.get("errorCode") or "")
                message = str(body.get("message") or "")
                if auth and (code in AUTH_ERROR_CODES or "token" in message.lower()):
                    self._jwt = None
                    last_error = f"{code} {message}"
                    continue
                raise AngelOneError(f"{code} {message}".strip())

            return body.get("data")

        raise AngelOneError(f"Angel One request failed after retries: {last_error}")

    # ---------------- market data ----------------
    async def ltp(
        self, exchange_tokens: dict[str, list[str]]
    ) -> dict[tuple[str, str], float]:
        """Returns {(exchange, token): last traded price}. Batches of 50."""
        flat = [
            (ex, str(tok))
            for ex, tokens in exchange_tokens.items()
            for tok in dict.fromkeys(tokens)
        ]
        result: dict[tuple[str, str], float] = {}

        for i in range(0, len(flat), MAX_TOKENS_PER_QUOTE):
            grouped: dict[str, list[str]] = {}
            for ex, tok in flat[i : i + MAX_TOKENS_PER_QUOTE]:
                grouped.setdefault(ex, []).append(tok)

            data = await self._post(
                QUOTE_PATH,
                {"mode": "LTP", "exchangeTokens": grouped},
                gate=self._quote_gate,
            )
            for row in (data or {}).get("fetched", []):
                price = row.get("ltp")
                if price is None:
                    continue
                result[(row["exchange"], str(row["symbolToken"]))] = float(price)

        return result

    async def quote_snapshot(
        self, exchange_tokens: dict[str, list[str]]
    ) -> dict[tuple[str, str], dict]:
        """Return Angel One FULL quote fields, in batches of 50 tokens."""
        flat = [
            (exchange, str(token))
            for exchange, tokens in exchange_tokens.items()
            for token in dict.fromkeys(tokens)
        ]
        result: dict[tuple[str, str], dict] = {}
        for offset in range(0, len(flat), MAX_TOKENS_PER_QUOTE):
            grouped: dict[str, list[str]] = {}
            for exchange, token in flat[offset : offset + MAX_TOKENS_PER_QUOTE]:
                grouped.setdefault(exchange, []).append(token)
            data = await self._post(
                QUOTE_PATH,
                {"mode": "FULL", "exchangeTokens": grouped},
                gate=self._quote_gate,
            )
            for row in (data or {}).get("fetched", []):
                token = str(row.get("symbolToken", ""))
                exchange = row.get("exchange")
                if not exchange or not token:
                    continue
                result[(exchange, token)] = {
                    "ltp": row.get("ltp"),
                    "open": row.get("open"),
                    "high": row.get("high"),
                    "low": row.get("low"),
                    "close": row.get("close"),
                    "net_change": row.get("netChange"),
                    "percent_change": row.get("percentChange"),
                    "volume": row.get("tradeVolume"),
                    "provider_quote_time": row.get("exchFeedTime"),
                }
        return result

    async def candles(
        self,
        exchange: str,
        token: str,
        interval: str,
        start: datetime,
        end: datetime,
    ) -> list[Candle]:
        """interval: ONE_DAY, FIFTEEN_MINUTE, ... Oldest candle first."""
        payload = {
            "exchange": exchange,
            "symboltoken": str(token),
            "interval": interval,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
            "todate": end.strftime("%Y-%m-%d %H:%M"),
        }
        data = await self._post(CANDLE_PATH, payload, gate=self._candle_gate)

        candles = []
        for row in data or []:
            candles.append(
                Candle(
                    ts=datetime.fromisoformat(row[0]),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
            )
        return candles
