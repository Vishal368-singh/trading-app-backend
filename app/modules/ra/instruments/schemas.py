
from pydantic import BaseModel, ConfigDict, Field
from typing import Any


class EquityInstrument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "angel_one"
    provider_token: str
    raw_data: dict[str, Any]

    exchange: str
    symbol: str
    trading_symbol: str
    name: str | None = None

    segment: str = "EQUITY"
    instrument_type: str = "EQ"
    series: str = "REGULAR"

    lot_size: int = Field(ge=1)
    raw_tick_size: str
