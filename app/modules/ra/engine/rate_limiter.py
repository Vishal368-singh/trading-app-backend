"""Shared in-process pacing for Angel One SmartAPI endpoints."""
import asyncio
import time
from collections import deque


class RequestThrottle:
    """Apply minimum spacing and rolling request-window limits."""

    def __init__(self, min_interval: float, windows: tuple[tuple[int, float], ...]):
        self.min_interval = max(0.0, min_interval)
        self.windows = windows
        self._requests = {period: deque() for _, period in windows}
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def wait(self):
        async with self._lock:
            while True:
                now = time.monotonic()
                delays = [max(0.0, self._next_allowed - now)]

                for limit, period in self.windows:
                    requests = self._requests[period]
                    while requests and now - requests[0] >= period:
                        requests.popleft()
                    if len(requests) >= limit:
                        delays.append(max(0.0, requests[0] + period - now))

                delay = max(delays)
                if delay <= 0:
                    for requests in self._requests.values():
                        requests.append(now)
                    self._next_allowed = now + self.min_interval
                    return

                await asyncio.sleep(delay)

    async def cooldown(self, seconds: float):
        """Pause requests after the provider reports throttling."""
        async with self._lock:
            self._next_allowed = max(
                self._next_allowed,
                time.monotonic() + max(0.0, seconds),
            )


_GATES: dict[tuple[str, str, int], RequestThrottle] = {}


def _shared_gate(
    client_code: str,
    endpoint: str,
    min_interval: float,
    windows: tuple[tuple[int, float], ...],
) -> RequestThrottle:
    key = (
        client_code or "<unconfigured>",
        endpoint,
        id(asyncio.get_running_loop()),
    )
    gate = _GATES.get(key)
    if gate is None:
        gate = _GATES[key] = RequestThrottle(min_interval, windows)
    else:
        gate.min_interval = max(gate.min_interval, min_interval)
    return gate


def angel_one_gates(client_code: str, quote_interval: float, candle_interval: float):
    """Return per-client-code gates shared by Angel One clients in this loop."""
    login = _shared_gate(client_code, "login", 1.1, ((1, 1.0),))
    quote = _shared_gate(
        client_code,
        "quote",
        max(quote_interval, 0.1),
        ((10, 1.0), (500, 60.0), (5000, 3600.0)),
    )
    candle = _shared_gate(
        client_code,
        "candle",
        max(candle_interval, 0.5),
        ((2, 1.0), (40, 60.0), (2000, 3600.0)),
    )
    return login, quote, candle
