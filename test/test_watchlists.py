from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.main import app
from app.modules.watchlists.models import Watchlist
from app.modules.watchlists.schemas import AdminWatchlistCreate, WatchlistWrite
from app.modules.watchlists.service import _load


def test_watchlist_names_trimmed_and_admin_owner_id_validated():
    assert WatchlistWrite(name="  My list ").name == "My list"
    with pytest.raises(ValueError):
        WatchlistWrite(name="   ")
    with pytest.raises(ValueError):
        AdminWatchlistCreate(user_id="not-a-uuid", name="My list")


def test_user_watchlist_lookup_always_includes_owner_scope_when_requested():
    list_id = uuid4()
    user_id = uuid4()

    class Result:
        def scalar_one_or_none(self):
            return None

    class FakeDB:
        statement = None

        async def execute(self, statement):
            self.statement = statement
            return Result()

    async def check():
        db = FakeDB()
        with pytest.raises(HTTPException) as exc:
            await _load(db, list_id, user_id)
        assert exc.value.status_code == 404
        compiled = db.statement.compile()
        assert "watchlists.user_id" in str(compiled)
        assert user_id in compiled.params.values()

    import asyncio
    asyncio.run(check())


def test_watchlist_routes_are_registered_with_user_and_admin_security():
    schema = app.openapi()
    paths = schema["paths"]
    assert "/api/v1/watchlists" in paths
    assert "/api/v1/watchlists/{watchlist_id}/items" in paths
    assert "/api/v1/instruments/catalog/search" in paths
    assert paths["/api/v1/instruments/catalog/search"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/instruments/search"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/instruments/admin/search"]["get"]["security"] == [{"AdminKeyAuth": []}]
    assert "/api/v1/ra/admin/watchlists" in paths
    assert paths["/api/v1/watchlists"]["get"]["security"] == [{"BearerAuth": []}]
    assert paths["/api/v1/ra/admin/watchlists"]["get"]["security"] == [{"AdminKeyAuth": []}]


def test_watchlist_price_fields_are_part_of_item_response():
    from app.modules.watchlists.schemas import WatchlistItemResponse

    fields = WatchlistItemResponse.model_fields
    assert {"ltp", "change", "change_pct", "sparkline"}.issubset(fields)
    assert fields["sparkline"].default_factory is not None


def test_watchlist_limits_are_defined():
    from app.modules.watchlists.service import MAX_ITEMS_PER_WATCHLIST, MAX_WATCHLISTS_PER_USER

    assert MAX_WATCHLISTS_PER_USER == 20
    assert MAX_ITEMS_PER_WATCHLIST == 100
    assert any(index.unique and index.name == "uq_watchlists_user_name_lower" for index in Watchlist.__table__.indexes)
