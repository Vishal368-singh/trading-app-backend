from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.modules.ra.engine.admin_auth import require_admin
from app.modules.ra.engine.logging_setup import audit
from app.modules.users.models import User
from app.modules.watchlists.schemas import (
    AdminWatchlistCreate, AdminWatchlistResponse, WatchlistItemCreate,
    WatchlistResponse, WatchlistWrite,
)
from app.modules.watchlists.service import (
    add_item, create_watchlist, delete_watchlist, list_admin_watchlists,
    remove_item, rename_watchlist,
)

router = APIRouter(
    prefix="/ra/admin/watchlists",
    tags=["RA Watchlist Admin"],
    dependencies=[Depends(require_admin)],
)


@router.get("")
async def list_watchlists(
    search: str | None = Query(None, min_length=1, max_length=255),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    return await list_admin_watchlists(db, search, page, page_size)


@router.post("", response_model=AdminWatchlistResponse, status_code=status.HTTP_201_CREATED)
async def create_user_watchlist(
    body: AdminWatchlistCreate,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    owner_exists = await db.scalar(select(User.id).where(User.id == body.user_id))
    if owner_exists is None:
        raise HTTPException(404, "User not found.")
    row = await create_watchlist(db, body.user_id, body.name)
    user = await db.get(User, body.user_id)
    audit("watchlist_admin_created", watchlist_id=row["id"], user_id=body.user_id, by=admin)
    return {**row, "user_id": body.user_id, "user_name": user.full_name, "user_email": user.email}


@router.patch("/{watchlist_id}", response_model=WatchlistResponse)
async def update_watchlist(
    watchlist_id: UUID, body: WatchlistWrite,
    admin: str = Depends(require_admin), db: AsyncSession = Depends(get_db),
):
    result = await rename_watchlist(db, watchlist_id, body.name)
    audit("watchlist_admin_renamed", watchlist_id=watchlist_id, name=body.name, by=admin)
    return result


@router.delete("/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_watchlist(
    watchlist_id: UUID, admin: str = Depends(require_admin), db: AsyncSession = Depends(get_db),
):
    await delete_watchlist(db, watchlist_id)
    audit("watchlist_admin_deleted", watchlist_id=watchlist_id, by=admin)


@router.post("/{watchlist_id}/items", response_model=WatchlistResponse, status_code=status.HTTP_201_CREATED)
async def add_watchlist_instrument(
    watchlist_id: UUID,
    body: WatchlistItemCreate,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await add_item(db, watchlist_id, body.instrument_id)
    audit("watchlist_admin_item_added", watchlist_id=watchlist_id, instrument_id=body.instrument_id, by=admin)
    return result


@router.delete("/{watchlist_id}/items/{instrument_id}", response_model=WatchlistResponse)
async def remove_watchlist_instrument(
    watchlist_id: UUID,
    instrument_id: UUID,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await remove_item(db, watchlist_id, instrument_id)
    audit("watchlist_admin_item_removed", watchlist_id=watchlist_id, instrument_id=instrument_id, by=admin)
    return result
