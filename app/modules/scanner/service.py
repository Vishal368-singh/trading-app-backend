from __future__ import annotations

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

SUPPORTED_RULE_FIELDS = {
    "price", "volume", "change_percent", "gap_percent",
    "volatility_percent", "instrument_type", "segment", "symbol",
}
PROVIDER_DEPENDENT_FIELDS = {"rsi", "sma", "ema", "vwap", "oi", "oi_change_percent", "iv", "pcr"}
SUPPORTED_OPERATORS = ("gt", "gte", "lt", "lte", "eq", "neq", "contains")
PRESETS = {
    "breakout": {"name": "Breakout", "description": "Matches instruments with a configured minimum positive move.", "rule_logic": "AND", "rules": [
        {"field": "change_percent", "operator": "gte", "value": 2},
    ]},
    "breakdown": {"name": "Breakdown", "description": "Matches instruments with a configured minimum negative move.", "rule_logic": "AND", "rules": [
        {"field": "change_percent", "operator": "lte", "value": -2},
    ]},
    "momentum": {"name": "Momentum", "description": "Positive price-move momentum; customize the rule for direction and threshold.", "rule_logic": "AND", "rules": [
        {"field": "change_percent", "operator": "gte", "value": 1},
    ]},
    "volume_spike": {"name": "Volume Spike", "description": "Uses an absolute traded-volume threshold; historical volume-baseline comparison is unavailable.", "rule_logic": "AND", "rules": [
        {"field": "volume", "operator": "gte", "value": 100000},
    ]},
    "vwap_reclaim": {"name": "VWAP Reclaim", "description": "Compares price to provider average price when Angel One returns it.", "rule_logic": "AND", "rules": [
        {"field": "price", "operator": "gt", "value": "$vwap"},
    ]},
    "gap": {"name": "Gap", "description": "Matches positive opening gaps against previous close.", "rule_logic": "AND", "rules": [
        {"field": "gap_percent", "operator": "gte", "value": 1},
    ]},
}
FIELD_CATALOG = {
    "price": {"status": "available", "source": "live quote"},
    "volume": {"status": "available", "source": "live quote traded volume"},
    "change_percent": {"status": "available", "source": "live quote"},
    "gap_percent": {"status": "available", "source": "open versus previous close"},
    "volatility_percent": {"status": "available", "source": "intraday high-low range versus open"},
    "instrument_type": {"status": "available", "source": "instrument master"},
    "segment": {"status": "available", "source": "instrument master"},
    "symbol": {"status": "available", "source": "instrument master"},
    "vwap": {"status": "conditional", "source": "Angel One avgPrice when present"},
    "oi": {"status": "conditional", "source": "Angel One openInterest when present"},
    "rsi": {"status": "unavailable", "source": "requires candle-based indicator calculation"},
    "sma": {"status": "unavailable", "source": "requires candle-based indicator calculation"},
    "ema": {"status": "unavailable", "source": "requires candle-based indicator calculation"},
    "oi_change_percent": {"status": "unavailable", "source": "provider does not return a dependable OI change baseline"},
    "iv": {"status": "unavailable", "source": "not returned by current quote adapter"},
    "pcr": {"status": "unavailable", "source": "requires a complete option-chain snapshot"},
}


def _matches(value, operator: str, expected, context: dict | None = None) -> bool:
    if value is None:
        return False
    if isinstance(expected, str) and expected.startswith("$"):
        expected = (context or {}).get(expected[1:])
        if expected is None:
            return False
    if operator == "contains":
        return str(expected).casefold() in str(value).casefold()
    if operator in {"eq", "neq"}:
        equal = str(value).casefold() == str(expected).casefold()
        return equal if operator == "eq" else not equal
    try:
        left, right = Decimal(str(value)), Decimal(str(expected))
    except Exception:
        return False
    return {
        "gt": left > right, "gte": left >= right,
        "lt": left < right, "lte": left <= right,
    }[operator]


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
        persist: bool = True,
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
        unavailable_fields: set[str] = set()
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
            previous_close = quote.get("close")
            gap_percent = None
            try:
                if quote.get("open") is not None and previous_close not in (None, 0):
                    gap_percent = (float(quote["open"]) - float(previous_close)) / float(previous_close) * 100
            except (TypeError, ValueError, ZeroDivisionError):
                pass
            volatility_percent = None
            try:
                if quote.get("high") is not None and quote.get("low") is not None and quote.get("open") not in (None, 0):
                    volatility_percent = (float(quote["high"]) - float(quote["low"])) / float(quote["open"]) * 100
            except (TypeError, ValueError, ZeroDivisionError):
                pass
            basic_conditions = []
            basic_values = {
                "min_price": ("price", "gte", live_price),
                "max_price": ("price", "lte", live_price),
                "min_change_percent": ("change_percent", "gte", change),
                "max_change_percent": ("change_percent", "lte", change),
                "min_volume": ("volume", "gte", volume),
            }
            for config_key, (field, operator, actual) in basic_values.items():
                if criteria.get(config_key) is not None:
                    basic_conditions.append({
                        "field": field, "operator": operator,
                        "value": criteria[config_key], "actual": actual,
                        "matched": True,
                    })
            result = {
                "instrument_id": str(item.id), "symbol": item.symbol,
                "trading_symbol": item.trading_symbol, "exchange": item.exchange,
                "segment": item.segment, "instrument_type": item.instrument_type,
                "last_traded_price": str(live_price), "quote_received_at": quote_time.isoformat(),
                "ltp": float(live_price),
                "provider_quote_time": quote.get("provider_quote_time"),
                "open": quote.get("open"), "high": quote.get("high"),
                "low": quote.get("low"), "previous_close": previous_close,
                "net_change": quote.get("net_change"), "change_percent": change,
                "volume": volume,
                "underlying_symbol": item.underlying_symbol,
                "expiry_date": item.expiry_date.isoformat() if item.expiry_date else None,
                "strike_price": str(item.strike_price) if item.strike_price is not None else None,
                "option_type": item.option_type,
                # Aliases make rule fields stable while retaining existing fields.
                "price": str(live_price), "gap_percent": gap_percent,
                "volatility_percent": volatility_percent,
                "oi": quote.get("oi"), "oi_change_percent": quote.get("oi_change_percent"),
                "iv": quote.get("iv"), "pcr": quote.get("pcr"),
                "rsi": quote.get("rsi"), "sma": quote.get("sma"),
                "ema": quote.get("ema"), "vwap": quote.get("vwap"),
            }
            rule_match, matched_conditions, unavailable = self.rule_result(result, criteria)
            unavailable_fields.update(unavailable)
            if not rule_match:
                continue
            result["matched_conditions"] = basic_conditions + matched_conditions
            result["checks"] = [
                {
                    "label": f"{check.get('field', 'Condition')} {check.get('operator', '')}",
                    "value": check.get("actual"),
                    "passed": bool(check.get("matched")),
                }
                for check in result["matched_conditions"]
            ]
            result["matched_at"] = quote_time.isoformat()
            result["data_freshness"] = {
                "quote_received_at": quote_time.isoformat(),
                "provider_quote_time": quote.get("provider_quote_time"),
                "age_seconds": None,
            }
            results.append(result)
        quoted_count = sum(1 for exchange, token in quotes if (exchange, token) in by_token)
        unquoted = max(len(instruments) - quoted_count, 0)
        quote_summary = {
            "provider": "angel_one", "quote_received_at": quote_time.isoformat(),
            "candidate_count": len(instruments), "quoted_count": quoted_count,
            "unquoted_count": unquoted, "limit": limit,
            "preset": criteria.get("preset", "custom"),
            "rule_logic": criteria.get("rule_logic", "AND"),
            "unavailable_fields": sorted(unavailable_fields),
            "data_freshness": "live_quote_at_run_time",
            "alerts_enabled": bool(criteria.get("alerts_enabled", False)),
        }
        run = ScannerRun(
            scanner_id=scanner.id, status="partial" if unquoted else "completed",
            matched_count=len(results), results=results, quote_summary=quote_summary,
        )
        if not persist:
            return {
                "id": None,
                "scanner_id": None,
                "status": "partial" if unquoted else "completed",
                "matched_count": len(results),
                "results": results,
                "quote_summary": quote_summary,
                "data_status": "LIVE",
                "created_at": quote_time.isoformat(),
            }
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
        data = []
        for row in rows:
            latest = await self.db.scalar(
                select(ScannerRun).where(ScannerRun.scanner_id == row.id)
                .order_by(ScannerRun.created_at.desc()).limit(1)
            )
            data.append({
                "id": row.id, "owner_id": row.owner_id, "name": row.name,
                "description": row.description, "criteria": row.criteria,
                "is_active": row.is_active, "is_system_managed": row.is_system_managed,
                "created_at": row.created_at, "updated_at": row.updated_at,
                "owner_type": "RA" if row.is_system_managed else "MINE",
                "matched_count": latest.matched_count if latest else 0,
                "last_run_at": latest.created_at if latest else None,
            })
        return {"total": total or 0, "page": page, "page_size": page_size, "data": data}

    @staticmethod
    def presets():
        result = []
        for key, value in PRESETS.items():
            fields = {rule["field"] for rule in value["rules"]}
            fields.update(
                rule["value"][1:] for rule in value["rules"]
                if isinstance(rule["value"], str) and rule["value"].startswith("$")
            )
            result.append({
                "id": key, **value,
                "field_availability": {field: FIELD_CATALOG.get(field, {"status": "unavailable"}) for field in fields},
            })
        return result

    @staticmethod
    def field_catalog():
        return {"data": [{"field": key, **value} for key, value in FIELD_CATALOG.items()]}

    @staticmethod
    def set_preset(criteria: dict, preset: str) -> dict:
        if preset == "custom":
            criteria["preset"] = "custom"
            return criteria
        definition = PRESETS[preset]
        criteria.update({
            "preset": preset,
            "rule_logic": definition["rule_logic"],
            "rules": definition["rules"],
        })
        return criteria

    @staticmethod
    def definition_criteria(body) -> dict:
        criteria = dict(body.criteria or {})
        preset = body.preset
        if preset != "custom":
            ScannerService.set_preset(criteria, preset)
        else:
            criteria.update({"preset": "custom", "rule_logic": body.rule_logic, "rules": [rule.model_dump() for rule in body.rules]})
        criteria.update({
            "schedule": {
                "enabled": body.schedule_enabled,
                "interval_minutes": body.schedule_interval_minutes,
            },
            "alerts_enabled": body.alerts_enabled,
        })
        return criteria

    @staticmethod
    def rule_result(result: dict, criteria: dict) -> tuple[bool, list[dict], set[str]]:
        rules = criteria.get("rules") or []
        if not rules:
            return True, [], set()
        results, unavailable = [], set()
        for rule in rules:
            field = rule["field"]
            value = result.get(field)
            if field in PROVIDER_DEPENDENT_FIELDS and value is None:
                unavailable.add(field)
            expected = rule.get("value")
            if isinstance(expected, str) and expected.startswith("$"):
                reference = expected[1:]
                if reference in PROVIDER_DEPENDENT_FIELDS and result.get(reference) is None:
                    unavailable.add(reference)
            passed = _matches(value, rule["operator"], rule["value"], result)
            results.append({**rule, "actual": value, "matched": passed})
        matched = all(item["matched"] for item in results) if criteria.get("rule_logic", "AND") == "AND" else any(item["matched"] for item in results)
        return matched, results, unavailable
