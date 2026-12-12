from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ra.instruments.call_schemas import CallListResponse
from app.modules.ra.instruments.call_service import CallService
from app.modules.ra.instruments.schemas import (
    InstrumentResponse,
    InstrumentSummaryResponse,
)
from app.modules.ra.instruments.service import InstrumentMasterService

router = APIRouter(
    prefix="/instruments",
    tags=["Instruments"],
)


# ---------------------------------------------------------------
# Subscription hook (placeholder)
# ---------------------------------------------------------------
# Later: read the logged-in user, check their Equity / F&O / Commodity
# subscription, and return False when they are not subscribed.
# While it returns True, everyone can see live calls.
async def allow_live_calls() -> bool:
    return True


# ---------------------------------------------------------------
# Shared query params for all three call APIs
# ---------------------------------------------------------------
def call_filters(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    status: Literal["live", "exited"] | None = None,
    instrument_type: str | None = Query(
        None,
        description="One or more comma separated types, e.g. OPTIDX,OPTSTK or FUTIDX",
    ),
) -> dict:
    types = (
        [t.strip().upper() for t in instrument_type.split(",") if t.strip()]
        if instrument_type
        else None
    )
    return {
        "page": page,
        "page_size": page_size,
        "status": status,
        "instrument_types": types,
    }


async def _list_calls(
    segment: str,
    filters: dict,
    db: AsyncSession,
    include_live: bool,
):
    result = await CallService(db).get_calls(
        segment=segment,
        include_live=include_live,
        **filters,
    )
    return {"success": True, **result}


# =========================
# INSTRUMENT SUMMARY (unchanged)
# =========================
@router.get("/summary", response_model=InstrumentSummaryResponse)
async def get_instrument_summary(db: AsyncSession = Depends(get_db)):
    result = await InstrumentMasterService(db).get_instrument_summary()
    return {"success": True, **result}


# =========================
# CALLS
# =========================
@router.get("/equity", response_model=CallListResponse)
async def get_equity_calls(
    filters: dict = Depends(call_filters),
    include_live: bool = Depends(allow_live_calls),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("EQUITY", filters, db, include_live)


@router.get("/fo", response_model=CallListResponse)
async def get_fo_calls(
    filters: dict = Depends(call_filters),
    include_live: bool = Depends(allow_live_calls),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("FO", filters, db, include_live)


@router.get("/commodities", response_model=CallListResponse)
async def get_commodity_calls(
    filters: dict = Depends(call_filters),
    include_live: bool = Depends(allow_live_calls),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("COMMODITY", filters, db, include_live)


# =========================
# INSTRUMENT DETAILS (unchanged, keep last)
# =========================
@router.get("/{instrument_id}", response_model=InstrumentResponse)
async def get_instrument_details(
    instrument_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    instrument = await InstrumentMasterService(db).get_instrument_by_id(
        instrument_id
    )
    if not instrument:
        raise HTTPException(status_code=404, detail="Instrument not found")
    return instrument
