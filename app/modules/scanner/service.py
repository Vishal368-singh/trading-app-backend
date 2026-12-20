import logging
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ra.engine.angel_client import AngelOneError
from app.modules.ra.instruments.models import Instrument
from app.modules.scanner.models import Scanner, ScannerRun

log = logging.getLogger(__name__)


class ScannerService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get(self, scanner_id: UUID, owner_id: UUID) -> Scanner:
        row = await self.db.scalar(select(Scanner).where(
            Scanner.id == scanner_id,
            or_(Scanner.owner_id == owner_id, Scanner.is_system_managed.is_(True)),
        ))
        if row is None:
            raise HTTPException(404, "Scanner not found")
        return row

    async def run(
        self,
        scanner: Scanner,
        limit: int = 200,
        active_segments: set[str] | None = None,
    ) -> ScannerRun:
        from app.modules.ra.engine.service import get_engine

        market_client = get_engine().client
        if not market_client.settings.configured:
            raise HTTPException(503, "Live market data is unavailable: Angel One credentials are not configured")
        criteria = scanner.criteria or {}
        query = select(Instrument).where(Instrument.provider == "angel_one")
        if active_segments is not None:
            query = query.where(Instrument.segment.in_(active_segments))
        if criteria.get("active_only", True):
            query = query.where(Instrument.is_active.is_(True))
        if criteria.get("segment"):
            query = query.where(Instrument.segment == criteria["segment"])
        if criteria.get("exchange"):
            query = query.where(Instrument.exchange == criteria["exchange"])
        if criteria.get("instrument_types"):
            query = query.where(Instrument.instrument_type.in_(criteria["instrument_types"]))
        if criteria.get("symbol_contains"):
            query = query.where(Instrument.trading_symbol.ilike(f"%{criteria['symbol_contains']}%"))
        if criteria.get("underlying_symbol"):
            query = query.where(Instrument.underlying_symbol == criteria["underlying_symbol"])
        if criteria.get("symbols"):
            query = query.where(Instrument.symbol.in_(criteria["symbols"]))
        if criteria.get("underlying_symbols"):
            query = query.where(Instrument.underlying_symbol.in_(criteria["underlying_symbols"]))
        if criteria.get("option_type"):
            query = query.where(Instrument.option_type == criteria["option_type"])
        instruments = (await self.db.scalars(query.order_by(Instrument.trading_symbol).limit(limit))).all()
        # Release the DB connection before waiting on Angel One's shared quote gate.
        await self.db.commit()
        wanted: dict[str, list[str]] = {}
        by_token: dict[tuple[str, str], Instrument] = {}
        for item in instruments:
            token = str(item.provider_token)
            wanted.setdefault(item.exchange, []).append(token)
            by_token[(item.exchange, token)] = item
        try:
            quotes = await market_client.quote_snapshot(wanted)
        except Exception as exc:
            # Provider adapters can raise transport, decoding, or unexpected
            # runtime errors. Keep the API response stable and retain a trace.
            log.exception("Scanner quote request failed: scanner=%s", scanner.id)
            detail = (
                f"Live market data provider failed: {exc}"
                if isinstance(exc, AngelOneError)
                else "Live market data provider request failed"
            )
            raise HTTPException(502, detail) from exc

        quote_time = datetime.now(timezone.utc)
        results = []
        for (exchange, token), quote in quotes.items():
            item = by_token.get((exchange, token))
            if item is None or quote.get("ltp") is None:
                continue
            price = float(quote["ltp"])
            if price <= 0:
                continue
            live_price = Decimal(str(price))
            if criteria.get("min_price") is not None and live_price < Decimal(str(criteria["min_price"])):
                continue
            if criteria.get("max_price") is not None and live_price > Decimal(str(criteria["max_price"])):
                continue
            change = quote.get("percent_change")
            if change is None and (criteria.get("min_change_percent") is not None or criteria.get("max_change_percent") is not None):
                continue
            if change is not None and criteria.get("min_change_percent") is not None and Decimal(str(change)) < Decimal(str(criteria["min_change_percent"])):
                continue
            if change is not None and criteria.get("max_change_percent") is not None and Decimal(str(change)) > Decimal(str(criteria["max_change_percent"])):
                continue
            volume = quote.get("volume")
            if volume is None and criteria.get("min_volume") is not None:
                continue
            if volume is not None and criteria.get("min_volume") is not None and int(volume) < criteria["min_volume"]:
                continue
            results.append({
                "instrument_id": str(item.id), "symbol": item.symbol,
                "trading_symbol": item.trading_symbol, "exchange": item.exchange,
                "segment": item.segment, "instrument_type": item.instrument_type,
                "last_traded_price": str(live_price), "quote_received_at": quote_time.isoformat(),
                "provider_quote_time": quote.get("provider_quote_time"),
                "open": quote.get("open"), "high": quote.get("high"),
                "low": quote.get("low"), "previous_close": quote.get("close"),
                "net_change": quote.get("net_change"), "change_percent": change,
                "volume": volume,
                "underlying_symbol": item.underlying_symbol,
                "expiry_date": item.expiry_date.isoformat() if item.expiry_date else None,
                "strike_price": str(item.strike_price) if item.strike_price is not None else None,
                "option_type": item.option_type,
            })
        quoted_count = sum(1 for exchange, token in quotes if (exchange, token) in by_token)
        unquoted = max(len(instruments) - quoted_count, 0)
        quote_summary = {
            "provider": "angel_one", "quote_received_at": quote_time.isoformat(),
            "candidate_count": len(instruments), "quoted_count": quoted_count,
            "unquoted_count": unquoted, "limit": limit,
        }
        run = ScannerRun(
            scanner_id=scanner.id, status="partial" if unquoted else "completed",
            matched_count=len(results), results=results, quote_summary=quote_summary,
        )
        self.db.add(run)
        await self.db.commit()
        await self.db.refresh(run)
        return run

    async def list(self, owner_id: UUID, page: int, page_size: int):
        base = select(Scanner).where(
            or_(Scanner.owner_id == owner_id, Scanner.is_system_managed.is_(True))
        )
        total = await self.db.scalar(select(func.count()).select_from(base.subquery()))
        rows = (await self.db.scalars(base.order_by(Scanner.updated_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
        return {"total": total or 0, "page": page, "page_size": page_size, "data": rows}
