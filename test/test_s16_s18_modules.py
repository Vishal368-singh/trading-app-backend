import asyncio
from types import SimpleNamespace
from uuid import uuid4

from app.modules.alerts.channels import DELIVERY_PROVIDERS
from app.modules.alerts.router import router as alerts_router
from app.modules.alerts.schemas import AlertEmit
from app.modules.notifications.router import notification_feed, router as notifications_router
from app.modules.portfolio_journal.router import router as journal_router
from app.modules.portfolio_journal.schemas import JournalNoteWrite


def test_s16_and_s18_have_distinct_route_groups():
    journal_paths = {route.path for route in journal_router.routes}
    alert_paths = {route.path for route in alerts_router.routes}
    notification_paths = {route.path for route in notifications_router.routes}

    assert journal_paths
    assert all(path.startswith("/portfolio/journal/") for path in journal_paths)
    assert alert_paths
    assert all(path.startswith("/alerts/") for path in alert_paths)
    assert notification_paths == {"/notifications/feed", "/notifications/{event_id}/read"}


def test_journal_and_alert_schemas_accept_supported_payloads():
    note = JournalNoteWrite(strategy="breakout", tags=["planned"], screenshots=["https://example.test/chart.png"])
    alert = AlertEmit(kind="subscription", title="Active", message="Subscription active", dedupe_key="sub:1:active")

    assert note.strategy == "breakout"
    assert alert.kind == "subscription"


def test_unconfigured_sms_provider_records_unavailable_status():
    result = asyncio.run(DELIVERY_PROVIDERS["sms"].deliver("Test", "Message", {}))

    assert result.status == "unavailable"
    assert "not configured" in result.detail


def test_notification_feed_returns_empty_feed_without_database_rows():
    class EmptyResult:
        def all(self):
            return []

    class EmptyDatabase:
        async def scalars(self, _query):
            return EmptyResult()

    result = asyncio.run(notification_feed(
        after=None, limit=20, user=SimpleNamespace(id=uuid4()), db=EmptyDatabase(),
    ))

    assert result["data"] == []
    assert result["next_after"] is None
    assert result["time_critical_delivery_guaranteed"] is False
