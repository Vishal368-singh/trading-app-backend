# Android Scanner and Chart API Guide

For the Android APK developer. All paths below are relative to `/api/v1`.

## Authentication and shared behavior

| Item | Contract |
|---|---|
| Authentication | Send `Authorization: Bearer <access_token>` on all scanner and chart calls. |
| Content type | Send `Content-Type: application/json` for JSON request bodies. |
| IDs | Scanner, run, instrument, layout, and algo IDs are UUID strings. |
| Entitlement | Chart candles and markers require an active subscription for the instrument segment when subscription enforcement is enabled. |
| Errors | `401` missing/invalid login; `403` subscription or ownership restriction; `404` missing resource; `409` inactive scanner; `422` invalid query/body; `502` market provider error; `503` provider not configured. |

## Scanner endpoints

| Method and path | Purpose | Request / query | Success response |
|---|---|---|---|
| `GET /scanners` | List the user’s saved scanners and system scanners | `page` default `1`; `page_size` default `50`, max `200` | `{success,total,page,page_size,data:[scanner]}` |
| `GET /scanners/presets` | Get built-in scan presets and each preset’s field availability | None | `{data:[{id,name,description,rule_logic,rules,field_availability}]}` |
| `GET /scanners/fields` | Get field status and its data source | None | `{data:[{field,status,source}]}`; status is `available`, `conditional`, or `unavailable` |
| `POST /scanners` | Save a personal scan | `ScannerDefinition` JSON below | `ScannerResponse` |
| `GET /scanners/{scanner_id}` | Get scanner details | Scanner UUID | `ScannerResponse` |
| `PATCH /scanners/{scanner_id}` | Edit a personal scanner | Any fields from create, plus `is_active` | Updated `ScannerResponse`; system scanners cannot be edited |
| `DELETE /scanners/{scanner_id}` | Delete a personal scanner | Scanner UUID | `204`; system scanners cannot be deleted |
| `POST /scanners/{scanner_id}/run` | Run now and persist the scan snapshot | Query `limit`, default `200`, range `1–500` | `ScannerRunResponse` |
| `GET /scanners/{scanner_id}/runs` | Read saved run history | Query `limit`, default `20`, range `1–100` | Array of `ScannerRunResponse` |
| `GET /scanners/alerts` | Poll matching runs for active personal scanners with alerts enabled | Query `limit`, default `50`, range `1–200` | `{data:[{scanner_name,run}]}`; use `run.id` to deduplicate alerts in the app |

Admin portal only: `POST /ra/admin/instruments/refresh` refreshes the instrument catalog; `GET /ra/admin/instruments/status` reads the last refresh status. These routes use `X-Admin-Key` and must not be called with an APK user token.

### Save a scanner

```http
POST /api/v1/scanners
Authorization: Bearer <access_token>
Content-Type: application/json
```

```json
{
  "name": "Equity momentum",
  "description": "Positive move with sufficient traded volume",
  "criteria": {
    "segment": "EQUITY",
    "min_price": 50,
    "max_price": 2500,
    "min_volume": 100000
  },
  "preset": "custom",
  "rule_logic": "AND",
  "rules": [
    {"field": "change_percent", "operator": "gte", "value": 1.5},
    {"field": "volatility_percent", "operator": "lte", "value": 6}
  ],
  "schedule_enabled": true,
  "schedule_interval_minutes": 15,
  "alerts_enabled": true
}
```

Supported presets are `breakout`, `breakdown`, `momentum`, `volume_spike`, `vwap_reclaim`, and `gap`. Use `custom` for caller-provided `rules`. `rule_logic` is `AND` or `OR`. Rule operators are `gt`, `gte`, `lt`, `lte`, `eq`, `neq`, and `contains`.

The base `criteria` object accepts instrument filters such as `segment`, `exchange`, `instrument_types`, `symbols`, `underlying_symbols`, `option_type`, `min_price`, `max_price`, `min_change_percent`, `max_change_percent`, and `min_volume`.

Personal schedules are processed by the backend scheduler. The configured scanner refresh cadence is the minimum effective cadence; requested per-scan intervals are checked on those refreshes. The alerts endpoint is polling-based and returns matching run snapshots; it does not send Android push notifications.

### Run now and read results

```http
POST /api/v1/scanners/{scanner_id}/run?limit=200
Authorization: Bearer <access_token>
```

Important `ScannerRunResponse` fields:

| Field | Meaning |
|---|---|
| `id` | Persisted run ID; use it for client-side alert deduplication |
| `status` | `completed` or `partial` when some candidate quotes were not returned |
| `matched_count` | Number of instruments passing the configured filters/rules |
| `results` | Matching instruments with quote values, `matched_conditions`, and `data_freshness` |
| `quote_summary.candidate_count` | Instruments considered before quote filters |
| `quote_summary.quoted_count` / `unquoted_count` | Quote coverage for this run |
| `quote_summary.unavailable_fields` | Rule fields missing from provider data for this run |
| `created_at` | Run creation time |

System scanners are created/refreshed automatically by the backend scheduler and by the admin portal refresh flow. The user-facing **Run now** endpoint can execute an accessible active system scanner without creating an RA call.

## Chart endpoints

| Method and path | Purpose | Request / query | Success response |
|---|---|---|---|
| `GET /charts/{instrument_id}/candles` | Fetch entitled historical candle series and requested indicators | `interval`, `view`, `start`, `end`, `indicators` | Instrument metadata, OHLCV `candles`, indicator series, freshness metadata |
| `GET /charts/{instrument_id}/markers` | Overlay permitted scanner, strategy, and approved RA call markers | Optional `start`, `end` ISO datetimes | `{instrument_id,markers:[...]}` |
| `GET /charts/layouts` | List the signed-in user’s saved layouts | None | Array of `ChartLayoutResponse` |
| `POST /charts/layouts` | Save a layout | `{name,config}` JSON | `ChartLayoutResponse` |
| `PUT /charts/layouts/{layout_id}` | Update a user-owned layout | Any of `name`, `config` | Updated `ChartLayoutResponse` |
| `DELETE /charts/layouts/{layout_id}` | Delete a user-owned layout | Layout UUID | `204` |

### Candle query options

| Parameter | Accepted values / default |
|---|---|
| `interval` | `1m`, `3m`, `5m`, `10m`, `15m`, `30m`, `1h`, `1d`; default `1d` |
| `view` | `candlestick`, `line`, `ohlc`; default `candlestick`. The API returns canonical OHLCV candles for each view so the APK can render the selected style. |
| `start`, `end` | Optional ISO-8601 datetimes; defaults to 365 days for daily or 5 days for intraday. Intraday ranges are limited to 30 days. |
| `indicators` | Comma-separated subset of `EMA,SMA,VWAP,RSI,MACD,VOLUME` |

Example:

```http
GET /api/v1/charts/00000000-0000-0000-0000-000000000001/candles?interval=5m&view=candlestick&indicators=EMA,SMA,VWAP,RSI,MACD,VOLUME
Authorization: Bearer <access_token>
```

Each candle contains `timestamp`, `open`, `high`, `low`, `close`, and `volume`. Indicator arrays line up by candle index; warm-up values are `null`. MACD returns `line`, `signal`, and `histogram` arrays. VWAP resets by candle date.

`data_status` is `available` or `no_data`. When it is `no_data`, show the returned `data_message` as an empty-state message; the provider returned no candles for the selected instrument/interval/date window.

### Saved layout body

The Android app owns chart interactions such as crosshair, zoom, and drawing gestures. Store their serializable settings in the layout `config` object, for example:

```json
{
  "instrument_id": "00000000-0000-0000-0000-000000000001",
  "interval": "5m",
  "view": "candlestick",
  "indicators": [{"name":"EMA","period":20}],
  "drawings": [],
  "show_crosshair": true
}
```

### Marker kinds

| `kind` | Typical `action` | Contents |
|---|---|---|
| `scanner` | `signal` | Scanner run ID, matched conditions, observed price |
| `strategy` | Strategy direction/signal | Algo run ID and signal payload |
| `ra_call` | `entry` or `exit` | Approved RA call ID, action time, price, strategy/status |

Markers from personal scanners/algos are only returned to their owner; system-managed runs and approved RA calls may be shown to entitled users.

## Data availability note

The APK should call `GET /scanners/fields` and display the returned status/reason before offering a filter. Chart indicators are calculated from historical candles. Scanner RSI/SMA/EMA and scanner IV/PCR/OI-change remain unavailable in the current scanner quote source; conditional scanner VWAP/OI values depend on Angel One returning those fields. A missing rule value does not match a scan.
