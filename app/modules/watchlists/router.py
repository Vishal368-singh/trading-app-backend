from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.users.models import User
from app.modules.watchlists.schemas import WatchlistItemCreate, WatchlistResponse, WatchlistWrite
from app.modules.watchlists.service import (
    add_item, create_watchlist, delete_watchlist, list_user_watchlists,
    remove_item, rename_watchlist,
)

router = APIRouter(prefix="/watchlists", tags=["Watchlists"])


@router.get("", response_model=list[WatchlistResponse])
async def my_watchlists(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await list_user_watchlists(db, user.id)


@router.post("", response_model=WatchlistResponse, status_code=status.HTTP_201_CREATED)
async def create_my_watchlist(
    body: WatchlistWrite,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await create_watchlist(db, user.id, body.name)


@router.patch("/{watchlist_id}", response_model=WatchlistResponse)
async def rename_my_watchlist(
    watchlist_id: UUID,
    body: WatchlistWrite,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await rename_watchlist(db, watchlist_id, body.name, user.id)


@router.delete("/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_watchlist(
    watchlist_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await delete_watchlist(db, watchlist_id, user.id)


@router.post("/{watchlist_id}/items", response_model=WatchlistResponse, status_code=status.HTTP_201_CREATED)
async def add_my_watchlist_item(
    watchlist_id: UUID,
    body: WatchlistItemCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await add_item(db, watchlist_id, body.instrument_id, user.id)


@router.delete("/{watchlist_id}/items/{instrument_id}", response_model=WatchlistResponse)
async def remove_my_watchlist_item(
    watchlist_id: UUID,
    instrument_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await remove_item(db, watchlist_id, instrument_id, user.id)
