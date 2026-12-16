from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ScannerCriteria(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segment: Literal["EQUITY", "FO", "COMMODITY"] | None = None
    exchange: str | None = Field(default=None, max_length=20)
    instrument_types: list[str] | None = Field(default=None, max_length=30)
    symbol_contains: str | None = Field(default=None, max_length=100)
    underlying_symbol: str | None = Field(default=None, max_length=100)
    symbols: list[str] | None = Field(default=None, max_length=100)
    underlying_symbols: list[str] | None = Field(default=None, max_length=100)
    option_type: Literal["CE", "PE"] | None = None
    min_price: Decimal | None = Field(default=None, ge=0)
    max_price: Decimal | None = Field(default=None, ge=0)
    min_change_percent: Decimal | None = None
    max_change_percent: Decimal | None = None
    min_volume: int | None = Field(default=None, ge=0)
    active_only: bool = True

    @model_validator(mode="after")
    def normalize(self):
        if self.exchange:
            self.exchange = self.exchange.strip().upper()
        if self.instrument_types is not None:
            self.instrument_types = [v.strip().upper() for v in self.instrument_types if v.strip()]
        if self.symbol_contains:
            self.symbol_contains = self.symbol_contains.strip()
        if self.underlying_symbol:
            self.underlying_symbol = self.underlying_symbol.strip().upper()
        if self.symbols is not None:
            self.symbols = [value.strip().upper() for value in self.symbols if value.strip()]
        if self.underlying_symbols is not None:
            self.underlying_symbols = [value.strip().upper() for value in self.underlying_symbols if value.strip()]
        if self.min_price is not None and self.max_price is not None and self.min_price > self.max_price:
            raise ValueError("min_price must be less than or equal to max_price")
        if self.min_change_percent is not None and self.max_change_percent is not None and self.min_change_percent > self.max_change_percent:
            raise ValueError("min_change_percent must be less than or equal to max_change_percent")
        return self


class ScannerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    criteria: ScannerCriteria = Field(default_factory=ScannerCriteria)


class ScannerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    criteria: ScannerCriteria | None = None
    is_active: bool | None = None


class ScannerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner_id: UUID | None
    name: str
    description: str | None
    criteria: dict[str, Any]
    is_active: bool
    is_system_managed: bool = False
    created_at: datetime
    updated_at: datetime


class ScannerRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    scanner_id: UUID
    status: str
    matched_count: int
    results: list[dict[str, Any]]
    quote_summary: dict[str, Any]
    created_at: datetime


class ScannerListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[ScannerResponse]
