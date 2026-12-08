
from pydantic import BaseModel, ConfigDict, Field
from typing import Any
from datetime import date
from decimal import Decimal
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

class FOInstrument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = "angel_one"
    provider_token: str
    raw_data: dict[str, Any]

    exchange: str
    symbol: str
    trading_symbol: str
    name: str | None = None

    segment: str
    instrument_type: str
    series: str = "DERIVATIVE"

    underlying_symbol: str | None = None
    expiry_date: date
    strike_price: Decimal | None = None
    option_type: str | None = None

    lot_size: int = Field(ge=1)
    raw_tick_size: str