import logging
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.algo.models import Algo, AlgoRun
from app.modules.scanner.service import ScannerService

log = logging.getLogger("app.modules.ra.engine.algo")


class AlgoService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get(self, algo_id: UUID, owner_id: UUID) -> Algo:
        row = await self.db.scalar(select(Algo).where(Algo.id == algo_id, Algo.owner_id == owner_id))
        if row is None:
            raise HTTPException(404, "Algo not found")
        return row

    async def validate_scanner(self, scanner_id: UUID, owner_id: UUID):
        return await ScannerService(self.db).get(scanner_id, owner_id)

    async def list(self, owner_id: UUID, page: int, page_size: int):
        base = select(Algo).where(Algo.owner_id == owner_id)
        total = await self.db.scalar(select(func.count()).select_from(base.subquery()))
        rows = (await self.db.scalars(base.order_by(Algo.updated_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
        return {"total": total or 0, "page": page, "page_size": page_size, "data": rows}

    async def run(self, algo: Algo, limit: int) -> AlgoRun:
        scanner = await self.validate_scanner(algo.scanner_id, algo.owner_id)
        scan = await ScannerService(self.db).run(scanner, limit)
        return await self.run_from_scan(algo, scan)

    async def run_from_scan(self, algo: Algo, scan, *, stale: bool = False) -> AlgoRun:
        """Create call recommendations and signal history from a scanner snapshot."""
        if scan.scanner_id != algo.scanner_id:
            raise HTTPException(409, "Scanner run does not belong to this algo")
        config = algo.config or {}
        snapshot_created_at = scan.created_at.isoformat() if scan.created_at else None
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

    async def record_failure(self, algo: Algo) -> AlgoRun:
        """Persist an empty failed run when no usable scanner snapshot exists."""
        run = AlgoRun(
            algo_id=algo.id,
            status="failed",
            signal_count=0,
            signals=[],
        )
        self.db.add(run)
        await self.db.commit()
        await self.db.refresh(run)
        return run
