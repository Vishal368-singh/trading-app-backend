from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AlertKind = Literal[
    "price", "volume", "scanner", "strategy", "risk", "paper_fill", "subscription"
]


class AlertRuleWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: AlertKind
    name: str = Field(min_length=1, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    channels: list[Literal["in_app", "push", "sms"]] = Field(
        default_factory=lambda: ["in_app"]
    )
    is_active: bool = True


class AlertSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channels: dict[str, bool] = Field(
        default_factory=lambda: {"in_app": True, "push": False, "sms": False}
    )
    quiet_start: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str = Field(default="Asia/Kolkata", max_length=64)


class AlertEmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: AlertKind
    title: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=2000)
    dedupe_key: str = Field(min_length=1, max_length=180)
    payload: dict[str, Any] = Field(default_factory=dict)
