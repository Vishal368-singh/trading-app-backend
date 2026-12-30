from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user
from app.db.session import get_db
from app.modules.users.models import User
from app.modules.scanner.models import Scanner, ScannerRun
from app.modules.scanner.schemas import (
    ScannerDefinition, ScannerListResponse, ScannerResponse, ScannerRunResponse,
    ScannerUpdate,
)
from app.modules.scanner.service import FIELD_CATALOG, SUPPORTED_OPERATORS, ScannerService
from app.modules.alerts.schemas import AlertEmit
from app.modules.alerts.service import emit_alert

router = APIRouter(prefix="/scanners", tags=["Scanner"])


@router.get("/meta")
async def scanner_meta(user: User = Depends(get_current_user)):
    presets = ScannerService.presets()
    return {
        "presets": [
            {"code": item["id"].upper(), "label": item["name"], "criteria": {
                "preset": item["id"], "rule_logic": item["rule_logic"], "rules": item["rules"],
            }} for item in presets
        ],
        "universes": [{"code": "NIFTY500", "label": "NIFTY 500", "exchange": "NSE", "available": False}],
        "timeframes": ["5m", "15m", "1h", "1d"],
        "indicators": [
            {"code": key.upper(), "label": key.upper(), "status": value["status"], "source": value["source"],
             "operators": list(SUPPORTED_OPERATORS)}
            for key, value in FIELD_CATALOG.items()
        ],
    }


@router.post("/preview")
async def preview_scanner(body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    criteria = body.get("criteria")
    if not isinstance(criteria, dict):
        raise HTTPException(422, detail="criteria must be an object")
    if len(criteria.get("rules", criteria.get("conditions", []))) > 20:
        raise HTTPException(422, detail="criteria supports at most 20 conditions")
    scanner = Scanner(id=uuid4(), owner_id=user.id, name="Preview", criteria=criteria)
    return await ScannerService(db).run(scanner, persist=False)


@router.get("/presets")
async def list_scanner_presets(user: User = Depends(get_current_user)):
    return {"data": ScannerService.presets()}


@router.get("/fields")
async def list_scanner_fields(user: User = Depends(get_current_user)):
    """Describe scanner fields as available, conditional, or unavailable."""
    return ScannerService.field_catalog()


@router.post("", response_model=ScannerResponse, status_code=status.HTTP_201_CREATED)
async def create_scanner(
    body: ScannerDefinition,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scanner = Scanner(
        owner_id=user.id, name=body.name.strip(), description=body.description,
        criteria=ScannerService.definition_criteria(body), is_active=True,
        is_system_managed=False,
    )
    if not scanner.name:
        raise HTTPException(422, "Scanner name cannot be empty")
    db.add(scanner)
    await db.commit()
    await db.refresh(scanner)
    return scanner


@router.patch("/{scanner_id}", response_model=ScannerResponse)
async def update_scanner(
    scanner_id: UUID,
    body: ScannerUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = ScannerService(db)
    scanner = await service.get(scanner_id, user.id)
    if scanner.is_system_managed or scanner.owner_id != user.id:
        raise HTTPException(403, "System-managed scanners cannot be edited")
    data = body.model_dump(exclude_unset=True)
    criteria = dict(scanner.criteria or {})
    for key in ("preset", "rule_logic", "rules", "schedule_enabled", "schedule_interval_minutes", "alerts_enabled"):
        if key in data:
            criteria_key = "schedule" if key.startswith("schedule_") else key
            if criteria_key == "schedule":
                schedule = dict(criteria.get("schedule") or {})
                if key == "schedule_enabled": schedule["enabled"] = data[key]
                if key == "schedule_interval_minutes": schedule["interval_minutes"] = data[key]
                criteria["schedule"] = schedule
            else:
                criteria[key] = [item.model_dump() for item in data[key]] if key == "rules" else data[key]
    if data.get("preset"):
        ScannerService.set_preset(criteria, data["preset"])
    if "criteria" in data:
        criteria.update(data.pop("criteria") or {})
    if "name" in data:
        scanner.name = (data["name"] or "").strip()
        if not scanner.name:
            raise HTTPException(422, "Scanner name cannot be empty")
    if "description" in data:
        scanner.description = data["description"]
    if "is_active" in data:
        scanner.is_active = data["is_active"]
    scanner.criteria = criteria
    await db.commit()
    await db.refresh(scanner)
    return scanner


@router.delete("/{scanner_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_scanner(
    scanner_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    service = ScannerService(db)
    scanner = await service.get(scanner_id, user.id)
    if scanner.is_system_managed or scanner.owner_id != user.id:
        raise HTTPException(403, "System-managed scanners cannot be deleted")
    await db.delete(scanner)
    await db.commit()
    return None


@router.get("/alerts")
async def list_scanner_alerts(
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll recent in-app alerts from scheduled scans with matching results."""
    scanner_rows = (await db.scalars(
        select(Scanner).where(
            Scanner.owner_id == user.id,
            Scanner.is_active.is_(True),
        )
    )).all()
    alert_ids = [row.id for row in scanner_rows if (row.criteria or {}).get("alerts_enabled")]
    if not alert_ids:
        return {"data": []}
    runs = (await db.scalars(
        select(ScannerRun)
        .where(ScannerRun.scanner_id.in_(alert_ids), ScannerRun.matched_count > 0)
        .order_by(ScannerRun.created_at.desc()).limit(limit)
    )).all()
    names = {row.id: row.name for row in scanner_rows}
    return {"data": [{"scanner_name": names[run.scanner_id], "run": run} for run in runs]}


@router.get("", response_model=ScannerListResponse)
async def list_scanners(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return {"success": True, **await ScannerService(db).list(user.id, page, page_size)}


@router.get("/{scanner_id}", response_model=ScannerResponse)
async def get_scanner(scanner_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await ScannerService(db).get(scanner_id, user.id)


@router.get("/{scanner_id}/runs", response_model=list[ScannerRunResponse])
async def list_scanner_runs(scanner_id: UUID, limit: int = Query(20, ge=1, le=100), user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await ScannerService(db).get(scanner_id, user.id)
    rows = (await db.scalars(select(ScannerRun).where(ScannerRun.scanner_id == scanner_id).order_by(ScannerRun.created_at.desc()).limit(limit))).all()
    return rows


@router.post("/{scanner_id}/run", response_model=ScannerRunResponse, status_code=201)
async def run_scanner(
    scanner_id: UUID,
    limit: int = Query(200, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run an accessible scanner now and persist the resulting snapshot."""
    service = ScannerService(db)
    scanner = await service.get(scanner_id, user.id)
    if not scanner.is_active:
        raise HTTPException(status_code=409, detail="Scanner is inactive")
    run = await service.run(scanner, limit=limit)
    if run.matched_count and (getattr(scanner, "criteria", None) or {}).get("alerts_enabled"):
        await emit_alert(db, user.id, AlertEmit(
            kind="scanner", title=f"{scanner.name} matched instruments",
            message=f"Scanner run found {run.matched_count} matching instruments.",
            dedupe_key=f"scanner-run:{run.id}",
            payload={"scanner_id": str(scanner.id), "run_id": str(run.id), "matched_count": run.matched_count},
        ))
    return run
