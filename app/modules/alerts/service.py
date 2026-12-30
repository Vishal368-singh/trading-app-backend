from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.alerts.models import (
    AlertDelivery,
    AlertEvent,
    AlertRule,
    AlertSettings,
)
from app.modules.alerts.channels import (
    DELIVERY_PROVIDERS,
    UnconfiguredProvider,
    is_quiet,
)


async def save_rule(
    db: AsyncSession, user_id: UUID, body, rule_id: UUID | None = None
) -> AlertRule:
    rule = (
        await db.scalar(
            select(AlertRule).where(
                AlertRule.id == rule_id, AlertRule.user_id == user_id
            )
        )
        if rule_id
        else None
    )
    if rule_id and rule is None:
        raise HTTPException(404, "Alert rule not found")
    if rule is None:
        rule = AlertRule(user_id=user_id)
        db.add(rule)
    for field in ("kind", "name", "config", "channels", "is_active"):
        setattr(rule, field, getattr(body, field))
    await db.commit()
    await db.refresh(rule)
    return rule


async def get_settings(db: AsyncSession, user_id: UUID) -> AlertSettings:
    row = await db.get(AlertSettings, user_id)
    if row is None:
        row = AlertSettings(user_id=user_id)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


async def set_settings(db: AsyncSession, user_id: UUID, body) -> AlertSettings:
    row = await get_settings(db, user_id)
    row.channels = body.channels
    row.quiet_start = body.quiet_start
    row.quiet_end = body.quiet_end
    row.timezone = body.timezone
    await db.commit()
    await db.refresh(row)
    return row


async def emit_alert(db: AsyncSession, user_id: UUID, body) -> AlertEvent:
    existing = await db.scalar(
        select(AlertEvent).where(
            AlertEvent.user_id == user_id, AlertEvent.dedupe_key == body.dedupe_key
        )
    )
    if existing:
        return existing
    rule = await db.scalar(
        select(AlertRule)
        .where(
            AlertRule.user_id == user_id,
            AlertRule.kind == body.kind,
            AlertRule.is_active.is_(True),
        )
        .order_by(AlertRule.created_at.desc())
    )
    settings = await get_settings(db, user_id)
    channels = (
        rule.channels
        if rule
        else [name for name, enabled in settings.channels.items() if enabled]
    )
    event = AlertEvent(
        user_id=user_id,
        rule_id=rule.id if rule else None,
        kind=body.kind,
        title=body.title,
        message=body.message,
        payload=body.payload,
        dedupe_key=body.dedupe_key,
    )
    db.add(event)
    await db.flush()
    for channel in channels:
        if not settings.channels.get(channel, channel == "in_app"):
            continue
        result = await DELIVERY_PROVIDERS.get(
            channel, UnconfiguredProvider(channel)
        ).deliver(body.title, body.message, body.payload)
        status, detail = result.status, result.detail
        if channel != "in_app" and is_quiet(settings):
            status, detail = "suppressed", "Quiet hours"
        db.add(
            AlertDelivery(
                event_id=event.id, channel=channel, status=status, detail=detail
            )
        )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(
            select(AlertEvent).where(
                AlertEvent.user_id == user_id, AlertEvent.dedupe_key == body.dedupe_key
            )
        )
        if existing:
            return existing
        raise
    await db.refresh(event)
    return event
