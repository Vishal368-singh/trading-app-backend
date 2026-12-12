"""Rule-based trend signals computed from real Angel One candles."""
from dataclasses import dataclass

from app.modules.ra.engine.angel_client import Candle


@dataclass(frozen=True)
class Profile:
    name: str
    interval: str
    lookback_days: int
    fast: int
    slow: int
    rsi_bull: tuple[float, float]
    rsi_bear: tuple[float, float]
    sl_mult: float          # stop distance  = sl_mult  x ATR
    tgt_mult: float         # target distance = tgt_mult x ATR
    horizon: str            # saved in calls.time_horizon
    bar_label: str


PROFILES = {
    "DAILY": Profile("DAILY", "ONE_DAY", 150, 20, 50, (52, 70), (30, 48),
                     1.5, 3.0, "Swing", "daily"),
    "HOURLY": Profile("HOURLY", "ONE_HOUR", 45, 20, 50, (52, 70), (30, 48),
                      1.5, 3.0, "Short term", "hourly"),
    "INTRADAY": Profile("INTRADAY", "FIFTEEN_MINUTE", 10, 9, 21, (52, 70), (30, 48),
                        1.2, 2.4, "Intraday", "15-minute"),
}


@dataclass(frozen=True)
class Signal:
    direction: str          # BUY / SELL on the underlying
    sentiment: str          # bullish / bearish
    close: float
    atr: float
    rsi: float
    sl_distance: float
    tgt_distance: float
    rationale: str


# ---------------- indicators ----------------
def ema(values: list[float], period: int) -> list[float]:
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    gains = losses = 0.0
    for i in range(1, period + 1):
        change = closes[i] - closes[i - 1]
        gains += max(change, 0)
        losses += max(-change, 0)
    avg_gain, avg_loss = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0)) / period
    if avg_loss == 0:
        return 100.0
    return 100 - 100 / (1 + avg_gain / avg_loss)


def atr(candles: list[Candle], period: int = 14) -> float | None:
    if len(candles) <= period:
        return None
    ranges = []
    for i in range(1, len(candles)):
        c, prev = candles[i], candles[i - 1]
        ranges.append(max(c.high - c.low, abs(c.high - prev.close), abs(c.low - prev.close)))
    value = sum(ranges[:period]) / period
    for tr in ranges[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def min_bars(p: Profile) -> int:
    """Candles needed before the rule can be trusted (slow EMA + RSI/ATR warm-up)."""
    return max(p.slow + 30, 60)


# ---------------- signal rule ----------------
def evaluate(candles: list[Candle], p: Profile) -> Signal | None:
    """
    BUY  : close > fast EMA > slow EMA, fast EMA rising, RSI(14) in bull band
    SELL : close < fast EMA < slow EMA, fast EMA falling, RSI(14) in bear band
    """
    if len(candles) < min_bars(p):
        return None

    closes = [c.close for c in candles]
    fast = ema(closes, p.fast)
    slow = ema(closes, p.slow)
    r = rsi(closes)
    a = atr(candles)
    if r is None or a is None or a <= 0:
        return None

    close, f, s, f_prev = closes[-1], fast[-1], slow[-1], fast[-4]

    if close > f > s and f > f_prev and p.rsi_bull[0] <= r <= p.rsi_bull[1]:
        direction, sentiment, word = "BUY", "bullish", "above"
        trend = "rising"
    elif close < f < s and f < f_prev and p.rsi_bear[0] <= r <= p.rsi_bear[1]:
        direction, sentiment, word = "SELL", "bearish", "below"
        trend = "falling"
    else:
        return None

    rationale = (
        f"On the {p.bar_label} chart, price {close:,.2f} is {word} its "
        f"{p.fast}-period EMA ({f:,.2f}) and {p.slow}-period EMA ({s:,.2f}); "
        f"the fast average is {trend} and RSI(14) is {r:.1f}. "
        f"Trend and momentum both point {sentiment}. "
        f"Stop is {p.sl_mult}x ATR and target is {p.tgt_mult}x ATR."
    )
    return Signal(
        direction=direction,
        sentiment=sentiment,
        close=close,
        atr=a,
        rsi=r,
        sl_distance=a * p.sl_mult,
        tgt_distance=a * p.tgt_mult,
        rationale=rationale,
    )
