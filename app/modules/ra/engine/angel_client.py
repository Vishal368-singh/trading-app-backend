"""Async Angel One SmartAPI client: TOTP login, LTP quotes, candles."""
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

import httpx
import pyotp

from app.core.tls import system_ssl_context
from app.modules.ra.engine.config import AngelSettings, get_angel_settings
from app.modules.ra.engine.rate_limiter import angel_one_gates

log = logging.getLogger(__name__)

LOGIN_PATH = "/rest/auth/angelbroking/user/v1/loginByPassword"
QUOTE_PATH = "/rest/secure/angelbroking/market/v1/quote/"
CANDLE_PATH = "/rest/secure/angelbroking/historical/v1/getCandleData"

AUTH_ERROR_CODES = {
    "AG8001", "AG8002", "AG8003", "AB1010", "AB1011", "AB8050", "AB8051",
}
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
        (
            self._login_gate,
            self._quote_gate,
            self._candle_gate,
        ) = angel_one_gates(
            self.settings.client_code,
            self.settings.quote_min_interval_seconds,
            self.settings.candle_min_interval_seconds,
        )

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

    @staticmethod
    def _api_failure(path: str, attempt: int, status: int | str, category: str, detail: str):
        """Log one credential-free, single-line summary for a failed request."""
        safe_detail = " ".join(str(detail).split())[:200] or "no provider detail"
        log.error(
            "Angel One API failure path=%s status=%s attempt=%d category=%s detail=%s",
            path, status, attempt, category, safe_detail,
        )
        return AngelOneError(f"Angel One {category} on {path}: {safe_detail}")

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
            data = await self._post(
                LOGIN_PATH, payload, gate=self._login_gate, auth=False
            )
            token = (data or {}).get("jwtToken")
            if not token:
                raise AngelOneError("Login succeeded but no jwtToken returned.")
            self._jwt = token.removeprefix("Bearer ").strip()

    # ---------------- transport ----------------
        
    async def _post(self, path: str, payload: dict, *, gate=None, auth: bool = True):
        last_error = "unknown error"

        max_attempts = 4
        retry_delays = [2, 4, 8, 16]

        for attempt in range(max_attempts):

            if auth:
                await self.login()

            # Every attempt must pass through the throttle.
            if gate:
                await gate.wait()

            try:
                async with httpx.AsyncClient(
                    base_url=self.settings.base_url,
                    timeout=self.settings.timeout_seconds,
                    transport=self._transport,
                    verify=system_ssl_context(self.settings.ca_bundle or None),
                ) as http:

                    resp = await http.post(
                        path,
                        json=payload,
                        headers=self._headers(auth),
                    )

            except httpx.HTTPError as exc:
                error = self._api_failure(
                    path, attempt + 1, "network", "transport_error", str(exc)
                )
                raise error from exc

            response_text = resp.text.lower()

            # ---------------- RATE LIMIT ----------------
            if (
                resp.status_code == 429
                or "exceeding access rate" in response_text
                or "too many requests" in response_text
            ):
                detail = " ".join(resp.text.split())[:240]
                last_error = (
                    f"HTTP {resp.status_code} rate limited"
                    + (f": {detail}" if detail else "")
                )

                retry_after = resp.headers.get("Retry-After")

                try:
                    delay = float(retry_after) if retry_after else retry_delays[attempt]
                except (ValueError, TypeError):
                    delay = retry_delays[attempt]

                log.warning(
                    "Angel One rate limited: path=%s attempt=%d/%d cooldown=%.1fs",
                    path,
                    attempt + 1,
                    max_attempts,
                    delay,
                )

                if gate:
                    await gate.cooldown(delay)
                else:
                    await asyncio.sleep(delay)

                continue

            # Angel One can return transient gateway errors while its market
            # data service is under load. Retry these with the same backoff
            # used for rate limits instead of failing the whole signal scan.
            if resp.status_code in (408, 500, 502, 503, 504):
                detail = " ".join(resp.text.split())[:240]
                last_error = f"HTTP {resp.status_code}"
                if detail:
                    last_error += f": {detail}"
                delay = retry_delays[attempt]
                log.warning(
                    "Angel One transient response: path=%s attempt=%d/%d "
                    "status=%d retry_in=%.1fs body=%s",
                    path,
                    attempt + 1,
                    max_attempts,
                    resp.status_code,
                    delay,
                    detail,
                )
                if gate:
                    await gate.cooldown(delay)
                else:
                    await asyncio.sleep(delay)
                continue

            # ---------------- AUTH ERROR ----------------
            if auth and resp.status_code in (401, 403):
                self._jwt = None
                last_error = f"HTTP {resp.status_code}"

                if attempt < max_attempts - 1:
                    await asyncio.sleep(1)
                    continue

                break

            # ---------------- RESPONSE ----------------
            try:
                body = resp.json()
            except ValueError as exc:
                raise self._api_failure(
                    path, attempt + 1, resp.status_code, "invalid_json", "response was not JSON"
                ) from exc

            if not isinstance(body, dict):
                raise self._api_failure(
                    path, attempt + 1, resp.status_code, "invalid_response",
                    f"expected JSON object, received {type(body).__name__}",
                )

            if not resp.is_success:
                message = body.get("message") or body.get("error") or f"HTTP {resp.status_code}"
                raise self._api_failure(
                    path, attempt + 1, resp.status_code, "http_error", str(message)
                )

            if body.get("status") is False or body.get("success") is False:

                code = str(
                    body.get("errorcode")
                    or body.get("errorCode")
                    or ""
                )

                message = str(body.get("message") or "")

                if auth and (
                    code in AUTH_ERROR_CODES
                    or "token" in message.lower()
                ):
                    self._jwt = None
                    last_error = f"{code} {message}"

                    if attempt < max_attempts - 1:
                        await asyncio.sleep(1)
                        continue

                    break

                raise self._api_failure(
                    path, attempt + 1, resp.status_code, "provider_error",
                    f"{code} {message}".strip(),
                )

            if body.get("status") is not True and body.get("success") is not True:
                raise self._api_failure(
                    path, attempt + 1, resp.status_code, "invalid_response",
                    "missing successful status flag",
                )

            log.info(
                "Angel One API success path=%s status=%d attempt=%d",
                path, resp.status_code, attempt + 1,
            )
            return body.get("data")

        raise self._api_failure(
            path, max_attempts, "retry_exhausted", "retries_exhausted", last_error
        )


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
            if not isinstance(data, dict) or not isinstance(data.get("fetched", []), list):
                raise self._api_failure(
                    QUOTE_PATH, 1, 200, "invalid_payload", "LTP data.fetched must be an array",
                )
            for row in data.get("fetched", []):
                if not isinstance(row, dict):
                    continue
                price = row.get("ltp")
                if price is None:
                    continue
                exchange, token = row.get("exchange"), row.get("symbolToken")
                if not exchange or token is None:
                    continue
                try:
                    result[(exchange, str(token))] = float(price)
                except (TypeError, ValueError):
                    log.warning(
                        "Angel One quote row ignored path=%s reason=invalid_ltp exchange=%s token=%s",
                        QUOTE_PATH, exchange, token,
                    )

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
            if not isinstance(data, dict) or not isinstance(data.get("fetched", []), list):
                raise self._api_failure(
                    QUOTE_PATH, 1, 200, "invalid_payload", "FULL data.fetched must be an array",
                )
            for row in data.get("fetched", []):
                if not isinstance(row, dict):
                    continue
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
                    "oi": row.get("opnInterest", row.get("openInterest")),
                    "vwap": row.get("avgPrice"),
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

        if data is not None and not isinstance(data, list):
            raise self._api_failure(
                CANDLE_PATH, 1, 200, "invalid_payload", "candle data must be an array",
            )
        candles = []
        for row in data or []:
            try:
                if not isinstance(row, (list, tuple)) or len(row) < 6:
                    raise ValueError("expected [timestamp, open, high, low, close, volume]")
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
            except (TypeError, ValueError, IndexError) as exc:
                raise self._api_failure(
                    CANDLE_PATH, 1, 200, "invalid_payload", str(exc),
                ) from exc
        return candles
