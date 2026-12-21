import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.algo.models import Algo, AlgoRun
from app.modules.scanner.service import ScannerService
from app.modules.ra.instruments.call_models import Call

log = logging.getLogger("app.modules.ra.engine.algo")


class AlgoService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get(self, algo_id: UUID, owner_id: UUID) -> Algo:
        row = await self.db.scalar(select(Algo).where(
            Algo.id == algo_id,
            or_(Algo.owner_id == owner_id, Algo.is_system_managed.is_(True)),
        ))
        if row is None:
            raise HTTPException(404, "Algo not found")
        return row

    async def validate_scanner(self, scanner_id: UUID, owner_id: UUID):
        return await ScannerService(self.db).get(scanner_id, owner_id)

    async def list(self, owner_id: UUID, page: int, page_size: int):
        base = select(Algo).where(
            or_(Algo.owner_id == owner_id, Algo.is_system_managed.is_(True))
        )
        total = await self.db.scalar(select(func.count()).select_from(base.subquery()))
        rows = (await self.db.scalars(base.order_by(Algo.updated_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
        return {"total": total or 0, "page": page, "page_size": page_size, "data": rows}

    async def run(self, algo: Algo, limit: int) -> AlgoRun:
        scanner = await self.validate_scanner(algo.scanner_id, algo.owner_id)
        scan = await ScannerService(self.db).run(scanner, limit)
        return await self.run_from_scan(algo, scan)

    async def run_from_scan(self, algo: Algo, scan, *, stale: bool = False) -> AlgoRun:
        """Persist signals from a scanner snapshot, using RA calls for system algos."""
        if scan.scanner_id != algo.scanner_id:
            raise HTTPException(409, "Scanner run does not belong to this algo")
        config = algo.config or {}
        snapshot_created_at = scan.created_at.isoformat() if scan.created_at else None
        if getattr(algo, "is_system_managed", False):
            signals = await self._signals_from_ra(scan, stale, snapshot_created_at)
        else:
            signals = [{
                **item,
                "scanner_run_id": str(scan.id),
                "source_snapshot_created_at": snapshot_created_at,
                "source_data_stale": stale,
                "direction": config.get("direction", "BUY"),
                "quantity": config.get("quantity", 1),
                "execution_mode": "signal_only",
                "order_status": "not_submitted",
            } for item in scan.results]
        run = AlgoRun(
            algo_id=algo.id,
            status="stale" if stale else "completed",
            signal_count=len(signals),
            signals=signals,
        )
        self.db.add(run)
        await self.db.commit()
        await self.db.refresh(run)
        log.info(
            "Algo run completed: algo=%s signals=%d mode=signal_only stale=%s",
            algo.id, len(signals), stale,
        )
        return run

    async def _signals_from_ra(self, scan, stale: bool, snapshot_created_at: str | None):
        """Link only fresh RA-generated recommendations into system algo history."""
        now = datetime.now(timezone.utc)
        calls = (await self.db.scalars(
            select(Call)
            .where(
                Call.segment == (scan.results[0].get("segment") if scan.results else None),
                Call.status == "live",
                Call.approval_status.in_(("approved", "pending")),
                Call.recommended_at >= now - timedelta(hours=24),
                Call.price_updated_at >= now - timedelta(hours=1),
            )
            .options(selectinload(Call.legs))
            .order_by(Call.recommended_at.desc())
        )).all()
        by_symbol = {}
        for item in scan.results:
            for value in (item.get("symbol"), item.get("underlying_symbol")):
                if value:
                    by_symbol.setdefault(str(value).strip().upper(), item)

        signals = []
        for call in calls:
            item = by_symbol.get(call.symbol.strip().upper())
            if item is None or not call.legs:
                continue
            leg = call.legs[0]
            signals.append({
                **item,
                "scanner_run_id": str(scan.id),
                "source_snapshot_created_at": snapshot_created_at,
                "source_data_stale": stale,
                "ra_call_id": str(call.id),
                "ra_source": call.source,
                "direction": leg.action,
                "quantity": leg.lots,
                "execution_mode": "signal_only",
                "order_status": "not_submitted",
            })
        return signals

    async def record_failure(self, algo: Algo, error: str | None = None) -> AlgoRun:
        """Persist a failed run and its diagnostic when no usable snapshot exists."""
        run = AlgoRun(
            algo_id=algo.id,
            status="failed",
            signal_count=0,
            signals=[{"error": error}] if error else [],
        )
        self.db.add(run)
        await self.db.commit()
        await self.db.refresh(run)
        return run
