"""Settings, market sessions and the symbols the engine scans."""
from dataclasses import dataclass
from datetime import datetime, time
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict

IST = ZoneInfo("Asia/Kolkata")


class AngelSettings(BaseSettings):
    """Reads ANGEL_* variables from the environment / .env file."""

    model_config = SettingsConfigDict(
        env_prefix="ANGEL_", env_file=".env", extra="ignore"
    )

    api_key: str = ""
    client_code: str = ""
    pin: str = ""
    totp_secret: str = ""
    ca_bundle: str = ""  # Optional PEM bundle for a trusted corporate TLS inspection CA.

    base_url: str = "https://apiconnect.angelone.in"
    client_local_ip: str = "127.0.0.1"
    client_public_ip: str = "127.0.0.1"
    mac_address: str = "00:00:00:00:00:00"
    timeout_seconds: float = 30.0
    quote_min_interval_seconds: float = 1.1
    candle_min_interval_seconds: float = 2.0

    @property
    def configured(self) -> bool:
        return all([self.api_key, self.client_code, self.pin, self.totp_secret])


class EngineSettings(BaseSettings):
    """Reads RA_* variables from the environment / .env file."""

    model_config = SettingsConfigDict(
        env_prefix="RA_", env_file=".env", extra="ignore"
    )

    enabled: bool = True
    auto_approve: bool = True            # RA_AUTO_APPROVE controls immediate publication
    price_interval_seconds: int = 20        # live price refresh while market is open
    idle_interval_seconds: int = 600        # refresh while all markets are closed
    signal_interval_seconds: int = 900      # how often signals are scanned
    scanner_auto_refresh_enabled: bool = True
    scanner_refresh_interval_seconds: int = 60  # refresh user scanners and algos
    scanner_max_candidates: int = 200        # candidates per saved scanner per refresh
    instrument_sync_interval_seconds: int = 86400  # refresh the full instrument master daily
    instrument_sync_retry_seconds: int = 3600       # retry a failed master refresh hourly
    max_live_per_segment: int = 0           # 0 disables the segment capacity limit
    max_new_per_run: int = 0                # 0 disables the per-run creation limit
    cooldown_hours: int = 0                 # 0 allows a fresh call on every valid signal
    swing_max_hold_days: int = 10
    pending_ttl_hours: int = 12             # unapproved calls are dropped after this long
    equity_quantity: int = 1                # shares per equity call (P&L is per this quantity)
    admin_api_key: str = ""                 # required header X-Admin-Key for admin endpoints
    log_dir: str = "logs"                   # ra_engine.log and ra_audit.log are written here
    log_level: str = "INFO"


@lru_cache
def get_angel_settings() -> AngelSettings:
    return AngelSettings()


@lru_cache
def get_engine_settings() -> EngineSettings:
    return EngineSettings()


# ---------------------------------------------------------------
# Market sessions (IST)
# ---------------------------------------------------------------
@dataclass(frozen=True)
class Session:
    open: time
    close: time
    entry_from: time     # earliest time a new call may be created
    entry_until: time    # latest time a new call may be created
    square_off: time     # intraday calls are closed from this time


_NSE = Session(time(9, 15), time(15, 30), time(9, 30), time(14, 45), time(15, 15))
_MCX = Session(time(9, 0), time(23, 30), time(9, 30), time(21, 30), time(23, 15))

SESSIONS = {"EQUITY": _NSE, "FO": _NSE, "COMMODITY": _MCX}


def is_weekday(now: datetime) -> bool:
    return now.weekday() < 5


def market_open(segment: str, now: datetime) -> bool:
    s = SESSIONS[segment]
    return is_weekday(now) and s.open <= now.time() <= s.close


def can_enter(segment: str, now: datetime) -> bool:
    s = SESSIONS[segment]
    return is_weekday(now) and s.entry_from <= now.time() <= s.entry_until


def past_square_off(segment: str, now: datetime) -> bool:
    return is_weekday(now) and now.time() >= SESSIONS[segment].square_off


# ---------------------------------------------------------------
# What to scan. Edit these lists freely: a name that does not exist
# in the instruments table is simply skipped and reported.
# ---------------------------------------------------------------
@dataclass(frozen=True)
class Target:
    segment: str      # EQUITY / FO / COMMODITY
    product: str      # CASH / FUTURE / OPTION
    underlying: str
    profile: str      # DAILY (swing) / HOURLY (short term) / INTRADAY


EQUITY_SYMBOLS = [
    "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "BHARTIARTL",
    "ITC", "LT", "KOTAKBANK", "AXISBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI",
    "SUNPHARMA", "TITAN", "NTPC", "ONGC", "ASIANPAINT", "WIPRO",
]
INDEX_OPTIONS = ["NIFTY", "BANKNIFTY", "FINNIFTY"]
STOCK_FUTURES = ["RELIANCE", "HDFCBANK", "ICICIBANK", "SBIN", "INFY", "TCS", "TATASTEEL", "AXISBANK"]
COMMODITY_FUTURES = ["GOLD", "SILVER", "CRUDEOIL", "NATURALGAS", "COPPER"]
COMMODITY_OPTIONS = ["CRUDEOIL", "GOLD", "SILVER"]

TARGETS: list[Target] = (
    [Target("EQUITY", "CASH", s, "DAILY") for s in EQUITY_SYMBOLS]
    + [Target("FO", "OPTION", s, "INTRADAY") for s in INDEX_OPTIONS]
    + [Target("FO", "FUTURE", s, "DAILY") for s in STOCK_FUTURES]
    + [Target("COMMODITY", "FUTURE", s, "HOURLY") for s in COMMODITY_FUTURES]
    + [Target("COMMODITY", "OPTION", s, "INTRADAY") for s in COMMODITY_OPTIONS]
)
