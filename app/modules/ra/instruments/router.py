from typing import Literal
from uuid import UUID
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.subscriptions.dependencies import require_segment_access
from app.core.dependencies import get_current_user
from app.modules.users.models import User
from app.modules.ra.instruments.call_schemas import CallListResponse
from app.modules.ra.instruments.call_service import CallService
from app.modules.ra.instruments.schemas import (
    InstrumentListResponse,
    InstrumentResponse,
    InstrumentSummaryResponse,
)
from app.modules.ra.instruments.service import InstrumentMasterService
from app.modules.ra.engine.admin_auth import require_admin

router = APIRouter(
    prefix="/instruments",
    tags=["Instruments"],
)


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
    # A client may request status=live for its live-call tab. For users without
    # access to live calls, return exited calls instead so that the API still
    # provides the public history.
    if not include_live:
        filters["status"] = "exited"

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
    include_live: bool = Depends(require_segment_access("EQUITY")),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("EQUITY", filters, db, include_live)


@router.get("/fo", response_model=CallListResponse)
async def get_fo_calls(
    filters: dict = Depends(call_filters),
    include_live: bool = Depends(require_segment_access("FO")),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("FO", filters, db, include_live)


@router.get("/commodities", response_model=CallListResponse)
async def get_commodity_calls(
    filters: dict = Depends(call_filters),
    include_live: bool = Depends(require_segment_access("COMMODITY")),
    db: AsyncSession = Depends(get_db),
):
    return await _list_calls("COMMODITY", filters, db, include_live)


@router.get("/admin/search", response_model=InstrumentListResponse)
async def admin_search_instruments(
    segment: Literal["EQUITY", "FO", "COMMODITY"],
    search: str | None = Query(None, min_length=1, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    exchange: str | None = Query(None, min_length=1, max_length=20),
    instrument_type: str | None = Query(None, min_length=1, max_length=30),
    underlying_symbol: str | None = Query(None, min_length=1, max_length=100),
    expiry_date: date | None = None,
    option_type: Literal["CE", "PE"] | None = None,
    _: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Search active instruments so an admin UI can submit their IDs in a call."""
    result = await InstrumentMasterService(db).get_instruments(
        segment=segment,
        page=page,
        page_size=page_size,
        exchange=exchange,
        instrument_type=instrument_type,
        search=search,
        underlying_symbol=underlying_symbol,
        expiry_date=expiry_date,
        option_type=option_type,
    )
    return {"success": True, **result}


@router.get("/search")
async def search_instruments_for_users(
    q: str = Query(..., min_length=1, max_length=100),
    segment: Literal["EQUITY", "FO", "COMMODITY"] = "EQUITY",
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Search the active instrument catalog using the signed-in user's token."""
    result = await InstrumentMasterService(db).get_instruments(
        segment=segment, page=page, page_size=page_size, search=q,
        instrument_type="EQ" if segment == "EQUITY" else None,
    )
    return {
        "success": True,
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "data": [
            {
                "instrument_id": str(instrument.id),
                "symbol": instrument.symbol,
                "name": instrument.name or instrument.trading_symbol,
            }
            for instrument in result["data"]
        ],
    }


@router.get("/catalog/search", response_model=InstrumentListResponse)
async def search_instrument_catalog(
    segment: Literal["EQUITY", "FO", "COMMODITY"],
    search: str | None = Query(None, min_length=1, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    exchange: str | None = Query(None, min_length=1, max_length=20),
    instrument_type: str | None = Query(None, min_length=1, max_length=30),
    underlying_symbol: str | None = Query(None, min_length=1, max_length=100),
    expiry_date: date | None = None,
    option_type: Literal["CE", "PE"] | None = None,
    _: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Search active instruments for authenticated app watchlist selection."""
    result = await InstrumentMasterService(db).get_instruments(
        segment=segment,
        page=page,
        page_size=page_size,
        exchange=exchange,
        instrument_type=instrument_type,
        search=search,
        underlying_symbol=underlying_symbol,
        expiry_date=expiry_date,
        option_type=option_type,
    )
    return {"success": True, **result}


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
