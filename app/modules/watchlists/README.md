# Watchlists

Watchlists belong to one user and contain active instruments from the instrument master. User routes always scope lookup, update, and delete operations to the authenticated user. Administrators use the existing `X-Admin-Key` access guard.

## User API

- `GET /api/v1/watchlists` — return the user's lists and instrument details.
- `POST /api/v1/watchlists` — create a list: `{ "name": "My list" }`.
- `PATCH /api/v1/watchlists/{watchlist_id}` — rename an owned list.
- `DELETE /api/v1/watchlists/{watchlist_id}` — delete an owned list and its memberships.
- `POST /api/v1/watchlists/{watchlist_id}/items` — add `{ "instrument_id": "..." }`.
- `DELETE /api/v1/watchlists/{watchlist_id}/items/{instrument_id}` — remove a membership.

All user routes require a bearer access token. A user may have up to 20 lists, with up to 100 active instruments per list. List names are unique per user without regard to letter case, and duplicate instruments are rejected.

## Admin API

- `GET /api/v1/ra/admin/watchlists?search=<name-or-email>&page=1&page_size=50` — review lists and owners.
- `POST /api/v1/ra/admin/watchlists` — create a list for `{ "user_id": "...", "name": "..." }`.
- `PATCH /api/v1/ra/admin/watchlists/{watchlist_id}` — rename a list.
- `DELETE /api/v1/ra/admin/watchlists/{watchlist_id}` — remove a list and its memberships.
- `POST /api/v1/ra/admin/watchlists/{watchlist_id}/items` — add an active instrument.
- `DELETE /api/v1/ra/admin/watchlists/{watchlist_id}/items/{instrument_id}` — remove an instrument.

Admin actions require `X-Admin-Key` and are written to the RA audit log. The migration preserves existing preference watchlist names as empty lists so users do not lose their current labels.
