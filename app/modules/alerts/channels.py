"""Delivery adapters. Providers can be registered per channel when configured."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass
class DeliveryResult:
    status: str
    detail: str | None = None


class DeliveryProvider(Protocol):
    async def deliver(
        self, title: str, message: str, payload: dict
    ) -> DeliveryResult: ...


class InAppProvider:
    async def deliver(self, title: str, message: str, payload: dict) -> DeliveryResult:
        return DeliveryResult("delivered")


class UnconfiguredProvider:
    def __init__(self, channel: str):
        self.channel = channel

    async def deliver(self, title: str, message: str, payload: dict) -> DeliveryResult:
        return DeliveryResult(
            "unavailable", f"{self.channel} provider is not configured"
        )


DELIVERY_PROVIDERS: dict[str, DeliveryProvider] = {
    "in_app": InAppProvider(),
    "push": UnconfiguredProvider("push"),
    "sms": UnconfiguredProvider("sms"),
}


def is_quiet(settings) -> bool:
    if not settings or not settings.quiet_start or not settings.quiet_end:
        return False
    try:
        local = (
            datetime.now(timezone.utc)
            .astimezone(ZoneInfo(settings.timezone))
            .strftime("%H:%M")
        )
    except ZoneInfoNotFoundError:
        return False
    if settings.quiet_start <= settings.quiet_end:
        return settings.quiet_start <= local < settings.quiet_end
    return local >= settings.quiet_start or local < settings.quiet_end
