# BOLD APK API handoff

Backend contract reviewed: 25 December 2026. All paths below are relative to `https://api.ticar.in/api/v1` in production and require the signed-in user's access token unless marked admin-only.

## Authentication and response conventions

| Item | Contract |
|---|---|
| User authentication | `Authorization: Bearer <access_token>` on all APK endpoints. Do not send `X-Admin-Key`. |
| JSON requests | `Content-Type: application/json` for request bodies. |
| IDs | UUID strings for scanner, run, algo, watchlist, instrument, and layout IDs. |
| List pagination | `page` starts at `1`. Scanner/algo default `page_size=50`, max `200`. Instrument search defaults to `20`, max `100`. |
| Ownership | User scanner/algo/watchlist reads and changes are scoped to the signed-in account. System-managed scanners and algos may be listed/read but not edited by the APK. |
| Error responses | Standard FastAPI `{ "detail": "..." }`; common statuses: `401`, `403`, `404`, `409`, `422`, `502`, `503`. |

## Scanner API

| Method | Path | Purpose | Request | Success |
|---|---|---|---|---|
| GET | `/scanners` | List personal and system scanners | `page`, `page_size` | `{success,total,page,page_size,data:[scanner]}` |
| GET | `/scanners/meta` | Scanner presets/timeframes/indicator metadata | None | `{presets,universes,timeframes,indicators}` |
| GET | `/scanners/presets` | Detailed built-in presets | None | `{data:[preset]}` |
| GET | `/scanners/fields` | Field availability and source | None | `{data:[{field,status,source}]}` |
| POST | `/scanners` | Create a personal scanner | `ScannerDefinition` below | `ScannerResponse` (`201`) |
| POST | `/scanners/preview` | Run criteria without saving a scanner/run | `{ "criteria": {...} }` | Preview run object; IDs are `null` |
| GET | `/scanners/{scanner_id}` | Read scanner details | None | `ScannerResponse` |
| PATCH | `/scanners/{scanner_id}` | Update owned scanner | Any supported `ScannerUpdate` fields | `ScannerResponse` |
| DELETE | `/scanners/{scanner_id}` | Delete owned scanner | No body | `204` |
| POST | `/scanners/{scanner_id}/run` | Run now and save a snapshot | Query `limit` (default `200`, range `1..500`) | `ScannerRunResponse` (`201`) |
| GET | `/scanners/{scanner_id}/runs` | Read saved scanner run history | Query `limit` (default `20`, range `1..100`) | `[ScannerRunResponse]` |
| GET | `/scanners/alerts` | Poll matching runs for personal scanners with alerts enabled | Query `limit` (default `50`, range `1..200`) | `{data:[{scanner_name,run}]}` |

Create scanner body:

```json
{
  "name": "Equity momentum",
  "description": "Positive price move",
  "criteria": {"segment": "EQUITY", "active_only": true},
  "preset": "custom",
  "rule_logic": "AND",
  "rules": [
    {"field": "change_percent", "operator": "gte", "value": 1.5}
  ],
  "schedule_enabled": true,
  "schedule_interval_minutes": 15,
  "alerts_enabled": true
}
```

Supported presets: `custom`, `breakout`, `breakdown`, `momentum`, `volume_spike`, `vwap_reclaim`, `gap`. Supported operators: `gt`, `gte`, `lt`, `lte`, `eq`, `neq`, `contains`. Fields such as RSI/SMA/EMA are currently unavailable to live scanner rules; consult `/scanners/fields` before offering them.

Representative scanner run response:

```json
{
  "id": "<scanner-run-uuid>",
  "scanner_id": "<scanner-uuid>",
  "status": "completed",
  "matched_count": 1,
  "results": [{
    "instrument_id": "<instrument-uuid>",
    "symbol": "RELIANCE",
    "last_traded_price": "1500.0",
    "change_percent": 1.2,
    "matched_conditions": [{"field": "change_percent", "operator": "gte", "value": 1.5, "actual": 1.2, "matched": true}],
    "data_freshness": {"quote_received_at": "<ISO-8601>", "provider_quote_time": null, "age_seconds": null}
  }],
  "quote_summary": {"provider": "angel_one", "candidate_count": 1, "quoted_count": 1, "unquoted_count": 0},
  "created_at": "<ISO-8601>"
}
```

## Algo API

| Method | Path | Purpose | Request | Success |
|---|---|---|---|---|
| GET | `/algos` | List personal and system-managed algos | `page`, `page_size` | `{success,total,page,page_size,data:[algo]}` |
| GET | `/algos/{algo_id}` | Read algo details | None | `AlgoResponse` |
| GET | `/algos/{algo_id}/runs` | Read saved algo run history | Query `limit` (default `20`, range `1..100`) | `[AlgoRunResponse]` |

The current APK API has **no user endpoint to create, edit, delete, or manually run an algo**. System algos are provisioned/executed by the backend scheduler. User-created scanners can be manually run with `POST /scanners/{scanner_id}/run`; that produces scanner results, not an algo run. Algo execution is signal-only and does not submit broker orders.

## Watchlist and instrument search API

| Method | Path | Purpose | Request | Success |
|---|---|---|---|---|
| GET | `/watchlists` | List signed-in user's lists and items, including market fields | None | Raw JSON array of watchlists |
| POST | `/watchlists` | Create a list | `{ "name": "My list" }` | `WatchlistResponse` (`201`) |
| PATCH | `/watchlists/{watchlist_id}` | Rename a list | `{ "name": "New name" }` | `WatchlistResponse` |
| DELETE | `/watchlists/{watchlist_id}` | Delete a list | No body | `204` |
| POST | `/watchlists/{watchlist_id}/items` | Add an active instrument | `{ "instrument_id": "<instrument-uuid>" }` | Updated `WatchlistResponse` (`201`) |
| DELETE | `/watchlists/{watchlist_id}/items/{instrument_id}` | Remove an item | No body | Updated `WatchlistResponse` (`200`) |
| GET | `/instruments/search?q=rel` | Search by symbol or company name; defaults to equities | `q`, optional `segment`, `page`, `page_size` | `{success,total,page,page_size,data:[instrument]}` |
| GET | `/instruments/catalog/search` | Search full instrument catalog for other segments/filters | Required `segment`; optional `search`, `exchange`, `instrument_type`, etc. | `{success,total,page,page_size,data:[instrument]}` |

`GET /watchlists` returns a raw array (no `{data:...}` wrapper). Each item contains catalog fields plus:

| Field | Type | Meaning |
|---|---|---|
| `ltp` | number or `null` | Last traded price from Angel One full quote |
| `change` | number or `null` | LTP minus previous close |
| `change_pct` | number or `null` | Percent move from previous close |
| `sparkline` | number array | Up to 60 five-minute close values from the latest available trading session; may be empty if candles are unavailable |

Example item:

```json
{
  "instrument_id": "<instrument-uuid>",
  "symbol": "RELIANCE",
  "trading_symbol": "RELIANCE-EQ",
  "name": "Reliance Industries",
  "exchange": "NSE",
  "segment": "EQUITY",
  "instrument_type": "EQ",
  "ltp": 1500.0,
  "change": -12.5,
  "change_pct": -0.83,
  "sparkline": [1512.5, 1508.0, 1503.2, 1500.0]
}
```

## Chart API

| Method | Path | Purpose | Request | Success |
|---|---|---|---|---|
| GET | `/charts/{instrument_id}/candles` | Fetch OHLCV candles and requested indicators | `interval`, `view`, `start`, `end`, `indicators` | Instrument metadata, `candles`, `indicators`, `data_status`, freshness |
| GET | `/charts/{instrument_id}/markers` | Get scanner/algo/approved RA call overlays | Optional `start`, `end` | `{instrument_id,markers:[...]}` |
| GET | `/charts/layouts` | List saved layouts for signed-in user | None | Array; empty `[]` until a layout is saved |
| POST | `/charts/layouts` | Save a layout | `{ "name": "My chart", "config": {...} }` | `ChartLayoutResponse` (`201`) |
| PUT | `/charts/layouts/{layout_id}` | Update a saved layout | Optional `name`, `config` | `ChartLayoutResponse` |
| DELETE | `/charts/layouts/{layout_id}` | Delete a saved layout | No body | `204` |

Supported candle intervals: `1m`, `3m`, `5m`, `10m`, `15m`, `30m`, `1h`, `1d`. Candle responses are fetched from Angel One and are not stored as chart layouts. Candle and marker requests require an active subscription for the instrument segment when subscription enforcement is enabled.

## Operational notes for APK integration

| Behavior | APK handling |
|---|---|
| Quote/candle provider unavailable | Watchlist market fields can be `null`/`[]`; show a no-data state and retain the instrument row. |
| Scanner quote coverage incomplete | A scanner run can be `partial`; inspect `quote_summary.unquoted_count`. |
| Preview scanner | Preview data is not persisted; use the run endpoint when history is needed. |
| Duplicate watchlist item/name | API returns `409`; show a clear duplicate message. |
| System-managed scanner/algo | Display as RA/system owned; edit/delete is forbidden. |
| Algo order execution | Not available from these APIs; algo signals are recorded only. |

