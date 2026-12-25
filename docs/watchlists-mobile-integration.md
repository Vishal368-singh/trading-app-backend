# Mobile Watchlists API Integration

This is the handoff for integrating user watchlists in the mobile app.

## Base URL and authentication

Use the deployed API base URL followed by `/api/v1`.

Every mobile request in this document requires the signed-in user's access token:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
```

The backend scopes watchlist reads and writes to the user represented by the token. Do not send a `user_id` in user watchlist requests.

## Mobile endpoints

| Method | Endpoint | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/instruments/search?q=rel` | Search active instruments by symbol or company name; defaults to equities | `200` |
| `GET` | `/instruments/catalog/search` | Find active instruments to add; `segment` is required | `200` |
| `GET` | `/watchlists` | Get the user's lists and their instruments | `200` |
| `POST` | `/watchlists` | Create a list | `201` |
| `PATCH` | `/watchlists/{watchlist_id}` | Rename an owned list | `200` |
| `DELETE` | `/watchlists/{watchlist_id}` | Delete an owned list and its items | `204` |
| `POST` | `/watchlists/{watchlist_id}/items` | Add an active instrument by ID | `201` |
| `DELETE` | `/watchlists/{watchlist_id}/items/{instrument_id}` | Remove an instrument | `200` |
| `GET` | `/home` | Quick home snapshot; includes watchlist summaries | `200` |

### 1. Search for an instrument

```http
GET /api/v1/instruments/search?q=RELIANCE&page=1&page_size=20
```

`q` searches symbol, trading symbol, and company name. `segment` is optional and defaults to `EQUITY`; page defaults to `1` and page size to `20` (maximum `100`). Use `/instruments/catalog/search` when adding non-equity instruments or when the full catalog record is needed.

Example response (shortened):

```json
{
  "success": true,
  "total": 1,
  "page": 1,
  "page_size": 20,
  "data": [
    {
      "instrument_id": "a93e60da-3623-42a0-8067-14783b95c994",
      "symbol": "RELIANCE",
      "name": "Reliance Industries"
    }
  ]
}
```

Use the returned `instrument_id` in the add-item request. Search is paginated and returns at most 100 rows per page.

### 2. List the user's watchlists

```http
GET /api/v1/watchlists
```

Response is a JSON array. Each item includes its instrument details:

```json
[
  {
    "id": "66b78fcf-8d73-4630-bf2c-3231bdc65eaa",
    "name": "My watchlist",
    "item_count": 1,
    "items": [
      {
        "id": "40948e14-3ab7-49e0-aa22-a7f9a61b7132",
        "instrument_id": "a93e60da-3623-42a0-8067-14783b95c994",
        "symbol": "RELIANCE",
        "trading_symbol": "RELIANCE-EQ",
        "name": "Reliance Industries",
        "exchange": "NSE",
        "segment": "EQUITY",
        "instrument_type": "EQ",
        "logo_url": "/static/logos/equity/RELIANCE.svg",
        "ltp": 1500.0,
        "change": -12.5,
        "change_pct": -0.83,
        "sparkline": [1512.5, 1508.0, 1503.2, 1500.0],
        "expiry_date": null,
        "strike_price": null,
        "option_type": null,
        "added_at": "2026-12-22T10:00:00+05:30"
      }
    ],
    "created_at": "2026-12-22T09:50:00+05:30",
    "updated_at": "2026-12-22T10:00:00+05:30"
  }
]
```

### 3. Create and rename a watchlist

Create:

```http
POST /api/v1/watchlists
```

```json
{ "name": "Long term" }
```

Rename:

```http
PATCH /api/v1/watchlists/66b78fcf-8d73-4630-bf2c-3231bdc65eaa
```

```json
{ "name": "Long term holdings" }
```

Both return the full `WatchlistResponse` object shown above.

### 4. Add and remove instruments

Add an instrument using its catalog `id`:

```http
POST /api/v1/watchlists/66b78fcf-8d73-4630-bf2c-3231bdc65eaa/items
```

```json
{ "instrument_id": "a93e60da-3623-42a0-8067-14783b95c994" }
```

The response is the updated full watchlist.

Remove by instrument ID:

```http
DELETE /api/v1/watchlists/66b78fcf-8d73-4630-bf2c-3231bdc65eaa/items/a93e60da-3623-42a0-8067-14783b95c994
```

This also returns the updated full watchlist.

### 5. Delete a watchlist

```http
DELETE /api/v1/watchlists/66b78fcf-8d73-4630-bf2c-3231bdc65eaa
```

Success returns `204 No Content`. Its instrument memberships are deleted with it.

### 6. Home screen summaries

`GET /api/v1/home` includes a top-level `watchlists` array for quick rendering:

```json
"watchlists": [
  { "id": "66b78fcf-8d73-4630-bf2c-3231bdc65eaa", "name": "Long term holdings", "item_count": 4 }
]
```

Use `GET /watchlists` to load the selected list's instrument rows. Equity rows include `ltp`, `change`, `change_pct`, and up to 60 close-price points in `sparkline`. These are fetched from Angel One; the fields are `null` or an empty array when the provider does not return data. Sparkline points are from the most recent available trading session.

The admin instrument search remains available at `GET /api/v1/instruments/admin/search` and requires `X-Admin-Key`.

## Admin portal endpoints

The portal uses the existing RA admin key. Do not use the admin API from the mobile app.

```http
X-Admin-Key: <RA_ADMIN_API_KEY>
X-Admin-Name: portal-admin
Content-Type: application/json
```

| Method | Endpoint | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/ra/admin/watchlists?search=<name-or-email>&page=1&page_size=50` | Find and inspect lists and owners | `200` |
| `POST` | `/ra/admin/watchlists` | Create a list for a user | `201` |
| `PATCH` | `/ra/admin/watchlists/{watchlist_id}` | Rename a list | `200` |
| `DELETE` | `/ra/admin/watchlists/{watchlist_id}` | Delete a list | `204` |
| `POST` | `/ra/admin/watchlists/{watchlist_id}/items` | Add an instrument | `201` |
| `DELETE` | `/ra/admin/watchlists/{watchlist_id}/items/{instrument_id}` | Remove an instrument | `200` |

Admin create body:

```json
{ "user_id": "b4045b75-3d6f-422d-a14c-6707b3281d34", "name": "Support list" }
```

Admin list response is paginated:

```json
{
  "total": 1,
  "page": 1,
  "page_size": 50,
  "data": [
    {
      "id": "66b78fcf-8d73-4630-bf2c-3231bdc65eaa",
      "user_id": "b4045b75-3d6f-422d-a14c-6707b3281d34",
      "user_name": "Example User",
      "user_email": "user@example.com",
      "name": "Support list",
      "item_count": 0,
      "items": [],
      "created_at": "2026-12-22T09:50:00+05:30",
      "updated_at": "2026-12-22T09:50:00+05:30"
    }
  ]
}
```

Admin changes are recorded in the RA audit log.

## Validation and expected errors

| Status | Meaning |
| --- | --- |
| `401` | Missing/invalid user token, or invalid admin key |
| `404` | Watchlist is missing/not owned by user, or instrument is not active/not in list |
| `409` | Duplicate name or item; user hit 20-list or 100-item limit |
| `422` | Invalid UUID, missing required field, blank/too-long name, or extra request fields |

Watchlist names are trimmed, 1 to 60 characters, and unique per user without regard to case. A user can create up to 20 watchlists; each list can contain up to 100 active instruments. Existing list names from user preferences are migrated as empty lists.
