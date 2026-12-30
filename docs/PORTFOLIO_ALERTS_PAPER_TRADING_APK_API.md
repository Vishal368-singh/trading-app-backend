# Portfolio, Alerts, Notifications, and Paper Trading API

Frontend binding reference for the Android APK. All paths are relative to `/api/v1` and require `Authorization: Bearer <access_token>` unless stated otherwise. Send JSON bodies with `Content-Type: application/json`. IDs are UUID strings. Monetary values are INR decimals; parse as decimal-safe values for calculations.

## Paper trading account

All paper endpoints use `/paper-trading`. Paper execution is simulated. Angel One LTP is used to simulate marketable fills and mark positions; no broker orders are sent.

| Method | Path | Request/query | Success response | APK use |
|---|---|---|---|---|
| GET | `/paper-trading/account` | None | Account summary object | Load balances, equity, margin and counts. Creates a paper account on first access. |
| POST | `/paper-trading/orders` | `PaperOrderCreate` below | Order object (`201`) | Submit market or limit paper order. |
| GET | `/paper-trading/orders` | `status` optional: `PENDING`, `FILLED`, `CANCELLED`, `REJECTED`; `limit` 1–200 (default 100) | `{ "data": [order] }` | Show order history; newest first. |
| POST | `/paper-trading/orders/{order_id}/cancel` | No body | `{ "id": "uuid", "status": "CANCELLED" }` | Cancel a pending order. |
| GET | `/paper-trading/positions` | None | `{ "data": [position] }` | Show open positions and marks. Closed positions are omitted. |
| GET | `/paper-trading/fills` | `limit` 1–200 (default 100) | `{ "data": [fill] }` | Show recent fills, newest first. |
| POST | `/paper-trading/refresh` | No body | `{ "account": account, "filled_pending_orders": number, "triggered_exits": number }` | Refresh quotes, pending limit fills, position marks and protective exits. |
| GET | `/paper-trading/audit` | `limit` 1–200 (default 100) | `{ "data": [audit_event] }` | Display account and order activity. |
| POST | `/paper-trading/reset` | `{ "confirmation": "RESET" }` | Account summary | Reset cash and open positions. Pending orders are cancelled; order and fill history is retained. |

### Submit order body

```json
{
  "instrument_id": "2383e1f6-1a7d-4a3b-abc2-cc49df031572",
  "side": "BUY",
  "quantity": 10,
  "order_type": "MARKET",
  "stop_loss": 95.0,
  "target": 120.0
}
```

| Field | Type | Rule |
|---|---|---|
| `instrument_id` | UUID string | Active supported instrument from instrument APIs. |
| `side` | `BUY` or `SELL` | Required. |
| `quantity` | integer | Required, `1..10000000`; FO and commodity quantities must align with lot size. |
| `order_type` | `MARKET` or `LIMIT` | Defaults to `MARKET`. |
| `limit_price` | decimal or numeric string | Required only for `LIMIT`; positive and tick-size aligned. |
| `stop_loss`, `target` | decimal or numeric string, nullable | Must be positive, tick-size aligned and on the valid side of entry. |

Account summary fields include `currency`, `initial_balance`, `cash_balance`, `available_cash`, `simulated_margin_used`, `unrealized_pnl`, `simulated_fees`, `account_equity`, `open_positions`, `pending_orders`, and `margin_model`. Fees are currently zero. The simulated margin assumptions are returned by the API and should be shown to the user.

## Portfolio journal (S16)

| Method | Path | Request/query | Success response | APK use |
|---|---|---|---|---|
| GET | `/portfolio/journal/overview` | `period=daily\|weekly\|monthly` (default `daily`) | Overview object below | P&L cards and attribution charts. Requires a paper account. |
| GET | `/portfolio/journal/export.csv` | `period=daily\|weekly\|monthly` | `text/csv` download | Export summary buckets and assumptions. |
| GET | `/portfolio/journal/fills.csv` | None | `text/csv` download | Export complete paper fill history with any linked notes. |
| GET | `/portfolio/journal/notes` | None | `{ "data": [note] }` | List this user’s journal notes. |
| POST | `/portfolio/journal/notes` | `JournalNoteWrite` below | Note object (`201`) | Create a note, optionally linked to a user-owned paper fill. |
| PUT | `/portfolio/journal/notes/{note_id}` | `JournalNoteWrite` | Note object | Replace/update the note fields. |
| DELETE | `/portfolio/journal/notes/{note_id}` | No body | `204` | Delete an owned note. |

Overview response fields:

| Field | Meaning |
|---|---|
| `period` | Requested bucket size. |
| `periods[]` | `period`, `realized_pnl`, and fill count for each bucket. |
| `total_realized_pnl` | Total paper fill realized P&L. |
| `unrealized_pnl`, `total_simulated_pnl` | Current paper position mark P&L and their sum with realized P&L. |
| `max_drawdown` | Largest peak-to-trough drawdown over the full available fill history. |
| `consecutive_losses` | Longest consecutive sequence of fills with negative realized P&L. |
| `simulated_risk_used` | Current simulated margin usage. |
| `instrument_attribution[]` | Instrument symbol and realized P&L. |
| `strategy_attribution[]` | Strategy label and realized P&L; fills without a note strategy are `Unassigned`. |
| `assumptions` | P&L source, fee treatment, UTC time basis and margin-model note. |

Note body:

```json
{
  "fill_id": "2383e1f6-1a7d-4a3b-abc2-cc49df031572",
  "strategy": "breakout",
  "notes": "Waited for confirmation before entry.",
  "screenshots": ["https://cdn.example.test/chart.png"],
  "tags": ["planned", "momentum"]
}
```

`fill_id`, `strategy`, and `notes` can be null. `screenshots` and `tags` are arrays. Screenshot values are references/URLs; the API does not upload image files.

## Alerts (S18)

| Method | Path | Request/query | Success response | APK use |
|---|---|---|---|---|
| GET | `/alerts/settings` | None | Channel and quiet-hours settings object | Load notification preferences. |
| PUT | `/alerts/settings` | Settings body below | Updated settings object | Save channel choices and quiet hours. |
| GET | `/alerts/rules` | None | `{ "data": [rule] }` | List user alert rules. |
| POST | `/alerts/rules` | Rule body below | Rule object (`201`) | Create price, volume, scanner, strategy, risk or paper-fill rule. |
| PUT | `/alerts/rules/{rule_id}` | Rule body below | Updated rule object | Update an owned rule. |
| POST | `/alerts/events` | Event body below | Event summary (`201`) | Create an alert event for the authenticated user. `subscription` events are lifecycle-managed and rejected here. |
| GET | `/alerts/history` | `limit` 1–200 (default 100) | `{ "data": [event], "time_critical_delivery_guaranteed": false }` | Alert-specific history including per-channel delivery status. |
| POST | `/alerts/history/{event_id}/read` | No body | `{ "id": "uuid", "read": true }` | Mark an alert read. |

Settings body:

```json
{
  "channels": {"in_app": true, "push": false, "sms": false},
  "quiet_start": "22:00",
  "quiet_end": "07:00",
  "timezone": "Asia/Kolkata"
}
```

Rule body:

```json
{
  "kind": "price",
  "name": "RELIANCE above target",
  "config": {"instrument_id": "<instrument-uuid>", "operator": "gte", "value": "1500"},
  "channels": ["in_app", "push"],
  "is_active": true
}
```

Event body:

```json
{
  "kind": "risk",
  "title": "Risk limit reached",
  "message": "Paper margin usage reached the configured limit.",
  "dedupe_key": "risk:paper-account-uuid:limit-1",
  "payload": {"used": "950000", "limit": "1000000"}
}
```

Kinds accepted: `price`, `volume`, `scanner`, `strategy`, `risk`, `paper_fill`, `subscription`. Delivery providers for push and SMS are not configured yet; their history status is `unavailable`. Quiet hours suppress non-in-app delivery attempts. Do not represent these alerts as guaranteed or time-critical delivery.

## Unified notifications tab

| Method | Path | Request/query | Success response | APK use |
|---|---|---|---|---|
| GET | `/notifications/feed` | Optional `after=<ISO-8601 UTC timestamp>`; `limit` 1–100 (default 50) | `{ "data": [notification], "next_after": timestamp\|null, "time_critical_delivery_guaranteed": false }` | Poll the merged feed for subscriptions, paper fills, scanner/other alerts and RA call publication notices. |
| POST | `/notifications/{event_id}/read` | UUID for stored alert/subscription/paper event | `{ "id": "uuid", "read": true, "read_at": timestamp }` | Mark a stored notification read. |

Feed item fields: `id`, `type`, `title`, `message`, `payload`, `created_at`, `read`, `read_at`, and `deliveries`. RA publication IDs use `ra:<call-uuid>`; their `read` value is null and they cannot be marked read using the UUID event endpoint. RA notices expose segment and publication only; call details still require segment subscription access.

Use `next_after` as the next `after` cursor only when it advances beyond the cursor already stored by the APK. Keep an item ID set as a second deduplication guard because newly arriving records can share timestamps. The feed is polling-based and does not guarantee time-critical delivery.

Subscription checkout, activation, manual grants, and admin status changes create stored subscription notifications. Current subscription state can also be loaded from `GET /subscriptions/me`.

## Common frontend handling

| HTTP status | Meaning | Suggested UI behavior |
|---|---|---|
| `401` | Missing, invalid, or expired access token | Refresh/re-authenticate. |
| `403` | User cannot perform that action; subscription events cannot be manually emitted | Show access message; do not retry unchanged. |
| `404` | Resource not found or not owned by the signed-in user | Show unavailable state. |
| `409` | Conflicting subscription/order state or insufficient paper margin | Refresh the related screen state and show server `detail`. |
| `422` | Invalid body, period, tick size, lot size or price | Bind `detail` to form validation. |
| `502` / `503` | Quote provider failure or unavailable credentials | Keep last successful paper view and offer retry. |

For JSON endpoints, treat server-returned status and values as authoritative. The database retains paper fills, notes, alerts and subscription history unless records are explicitly deleted or removed by user deletion; account reset preserves paper order/fill history.
