from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.instruments.service import (
    InstrumentMasterService,
)

from app.modules.ra.instruments.schemas import (
    InstrumentResponse,
    InstrumentListResponse,
    InstrumentSummaryResponse,
)

# Replace this import if your database dependency has a different path.
from app.db.session import get_db


router = APIRouter(
    prefix="/instruments",
    tags=["Instruments"],
)


# =========================
# INSTRUMENT SUMMARY
# =========================

@router.get(
    "/summary",
    response_model=InstrumentSummaryResponse,
)
async def get_instrument_summary(
    db: AsyncSession = Depends(get_db),
):
    service = InstrumentMasterService(db)

    result = await service.get_instrument_summary()

    return {
        "success": True,
        **result,
    }


# =========================
# EQUITY INSTRUMENTS
# =========================

@router.get(
    "/equity",
    response_model=InstrumentListResponse,
)
async def get_equity_instruments(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    exchange: str | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
):

    service = InstrumentMasterService(db)

    result = await service.get_instruments(
        segment="EQUITY",
        page=page,
        page_size=page_size,
        exchange=exchange,
        search=search,
    )

    return {
        "success": True,
        **result,
    }


# =========================
# F&O INSTRUMENTS
# =========================

@router.get(
    "/fo",
    response_model=InstrumentListResponse,
)
async def get_fo_instruments(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    exchange: str | None = None,
    instrument_type: str | None = None,
    search: str | None = None,
    underlying_symbol: str | None = None,
    expiry_date: date | None = None,
    option_type: str | None = None,
    db: AsyncSession = Depends(get_db),
):

    service = InstrumentMasterService(db)

    result = await service.get_instruments(
        segment="FO",
        page=page,
        page_size=page_size,
        exchange=exchange,
        instrument_type=instrument_type,
        search=search,
        underlying_symbol=underlying_symbol,
        expiry_date=expiry_date,
        option_type=option_type,
    )

    return {
        "success": True,
        **result,
    }


# =========================
# COMMODITY INSTRUMENTS
# =========================

@router.get(
    "/commodities",
    response_model=InstrumentListResponse,
)
async def get_commodity_instruments(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    exchange: str | None = None,
    instrument_type: str | None = None,
    search: str | None = None,
    underlying_symbol: str | None = None,
    expiry_date: date | None = None,
    option_type: str | None = None,
    db: AsyncSession = Depends(get_db),
):

    service = InstrumentMasterService(db)

    result = await service.get_instruments(
        segment="COMMODITY",
        page=page,
        page_size=page_size,
        exchange=exchange,
        instrument_type=instrument_type,
        search=search,
        underlying_symbol=underlying_symbol,
        expiry_date=expiry_date,
        option_type=option_type,
    )

    return {
        "success": True,
        **result,
    }


# =========================
# INSTRUMENT DETAILS
# =========================

@router.get(
    "/{instrument_id}",
    response_model=InstrumentResponse,
)
async def get_instrument_details(
    instrument_id: UUID,
    db: AsyncSession = Depends(get_db),
):

    service = InstrumentMasterService(db)

    instrument = await service.get_instrument_by_id(
        instrument_id
    )

    if not instrument:
        raise HTTPException(
            status_code=404,
            detail="Instrument not found",
        )

    return instrument