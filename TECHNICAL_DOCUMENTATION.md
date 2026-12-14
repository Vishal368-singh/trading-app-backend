# Bold AMC Technical and User Guide

This guide describes how the current backend works, both as a process for customers and as an execution map for developers and operators. It reflects the code in this repository; configuration and external provider setup can change runtime behavior.

## 1. What the application does

Bold AMC is a FastAPI backend for account management, market instruments, research calls, subscription access, and an automated research engine. It stores application data in a SQL database through SQLAlchemy's async session layer. Alembic manages schema changes.

In plain language:

1. A customer creates an account and signs in.
2. The backend maintains a catalog of tradable equity, futures/options (FO), and commodity instruments.
3. The research engine can scan configured markets and create calls. Calls can be auto-approved or held for administrator review.
4. A price tracker updates live calls and marks them exited when an exit rule is met.
5. The customer-facing APIs return approved calls. Subscription entitlements determine whether a customer can see live calls or only exited calls.
6. Administrators manage calls, subscriptions, plans, and engine operations using an admin API key.

```mermaid
flowchart TD
    Customer[Customer app] --> API[FastAPI API]
    Admin[Admin/operator] --> API
    API --> Auth[Authentication and authorization]
    API --> DB[(SQL database)]
    API --> Calls[Instrument and call APIs]
    API --> Subs[Subscription APIs]
    Engine[In-process RA background loops] --> Angel[Angel One market services]
    Engine --> Master[Instrument master download]
    Engine --> DB
    Calls --> DB
    Subs --> DB
```

## 2. Customer process

```mermaid
flowchart TD
    A[Sign up] --> B[Log in]
    B --> C[Receive access and refresh tokens]
    C --> D[Send access token as Bearer token]
    D --> E{Active subscription for this segment?}
    E -->|No| F[Return approved exited calls]
    E -->|Yes| G[Return approved live and exited calls]
    F --> H[Browse equity, FO, or commodity]
    G --> H
    H --> I[Optionally view plans and checkout]
    I --> J{Payment mode}
    J -->|development_auto| K[Subscription becomes active immediately]
    J -->|provider| L[Subscription remains pending]
```

### Account and authentication

Authentication routes live under `/api/v1/auth`:

| Route | Purpose |
| --- | --- |
| `POST /auth/signup` | Create a customer account and initial preferences. |
| `POST /auth/login` | Verify credentials and issue tokens. |
| `POST /auth/refresh` | Exchange a valid refresh token for new access credentials. |
| `POST /auth/logout` | Revoke/logout using the supplied refresh token. |
| `POST /auth/forgot-password` | Start the password reset process. |
| `POST /auth/verify-otp` | Verify the reset OTP. |
| `POST /auth/reset-password` | Set a new password using the reset token. |

Most API requests require `Authorization: Bearer <access_token>`. Access tokens are short-lived; refresh tokens last longer. Lifetimes are configured by `ACCESS_TOKEN_EXPIRE_MINUTES` and `REFRESH_TOKEN_EXPIRE_DAYS`. The middleware in `app/main.py` currently protects every `/api/v1/*` route except the listed auth routes. This means instrument and plan endpoints require a valid access token even though some individual FastAPI route dependencies are optional. OpenAPI security metadata follows this middleware behavior.

`GET /api/v1/users/me`, `PATCH /api/v1/users/me/profile`, and `DELETE /api/v1/users/me` provide profile operations.

### Research call access and subscription

The customer call endpoints are:

| Route | Segment |
| --- | --- |
| `GET /api/v1/instruments/equity` | Equity |
| `GET /api/v1/instruments/fo` | F&O |
| `GET /api/v1/instruments/commodities` | Commodity |

They return approved calls, with pagination (`page`, `page_size`) and optional `status` and `instrument_type` filters. `instrument_type` accepts comma-separated values. The database status values are `live` and `exited` (not “excited”).

For each segment, a customer needs an active subscription whose start and expiry dates include the current time. With subscriptions enforced, an unsubscribed authenticated customer receives exited calls; a subscriber can access live and exited calls. The current route also overrides a requested `status=live` to `status=exited` for users without segment access, so that a live-tab request does not return an empty list just because live items are hidden. Subscriptions are segment-specific: EQUITY, FO, and COMMODITY.

The relevant setting is `SUBSCRIPTIONS_ENFORCED`. When false, all authenticated callers get access to live calls. When true, `has_active_subscription` checks the subscription record and plan segment. The code does not currently provide an anonymous public call API because the global middleware requires a bearer access token.

Subscription routes:

| Route | Purpose |
| --- | --- |
| `GET /api/v1/subscriptions/plans` | List active plans, optionally filtered by segment. |
| `POST /api/v1/subscriptions/checkout` | Start checkout for an active, priced plan. |
| `GET /api/v1/subscriptions/me` | List the signed-in customer's subscriptions. |

`SUBSCRIPTION_PAYMENT_MODE=development_auto` activates a subscription immediately without charging the customer. This is for development only. `provider` creates a pending subscription; payment-provider checkout and a verified payment webhook are not implemented yet. Admin subscription routes under `/api/v1/ra/admin` allow plan updates and manual subscription grants/status updates.

## 3. API and application layout

The app is assembled in `app/main.py`; routers are registered in `app/api/v1/router.py` beneath `API_V1_PREFIX` (default `/api/v1`). `/health` is a basic process health response. API request logs record method, path, status, and duration, excluding query strings.

| Area | Code location | Responsibility |
| --- | --- | --- |
| Application and middleware | `app/main.py` | FastAPI creation, startup/shutdown, auth gate, request logs, OpenAPI. |
| Auth and users | `app/modules/auth`, `app/modules/users` | Identity, tokens, profiles, preferences. |
| Instruments and calls | `app/modules/ra/instruments` | Instrument catalog, call query/serialization, customer call routes. |
| RA engine | `app/modules/ra/engine` | Signal generation, price tracking, scheduling, admin controls. |
| Subscriptions | `app/modules/subscriptions` | Plans, entitlements, checkout, admin subscription management. |
| DB | `app/db`, `migrations` | Async SQLAlchemy sessions, model registry, Alembic schema history. |

Common call-list response shape is `{success, total, page, page_size, data}`. A call contains its segment, strategy, sentiment, `live`/`exited` status, symbol, legs, prices, P&L, timestamps, source, and explanatory fields. API schemas are in `app/modules/ra/instruments/call_schemas.py`.

## 4. Instrument catalog lifecycle

The instrument master client downloads Angel One's instrument snapshot. The normalizer converts equity and derivatives records into application instruments, classifying records into EQUITY, FO, and COMMODITY. The service upserts records in batches and applies the snapshot in a transaction. Instruments no longer present are marked inactive rather than deleted, preserving references from historical calls. Empty or suspiciously small downloads are rejected so a bad snapshot does not deactivate the current catalog.

`GET /api/v1/instruments/summary` returns counts. `GET /api/v1/instruments/{instrument_id}` returns one instrument. Admin instrument search is under `/api/v1/ra/admin/instruments/search`.

```mermaid
flowchart TD
    Start[Scheduler starts / daily interval] --> Download[Download instrument snapshot]
    Download --> Valid{Non-empty and plausible?}
    Valid -->|No| Keep[Keep current catalog; log error; retry later]
    Valid -->|Yes| Normalize[Normalize equity and derivatives]
    Normalize --> Tx[Begin DB transaction]
    Tx --> Inactive[Mark prior provider rows inactive]
    Inactive --> Upsert[Batch upsert current rows as active]
    Upsert --> Commit[Commit full snapshot]
```

## 5. Research engine and background scheduler

The scheduler uses native asyncio tasks; there is no separate cron dependency. `app/main.py` obtains the singleton engine and starts it during FastAPI lifespan startup, then cancels loops at shutdown. This is an in-process scheduler, so the API process must remain running. `run_server.py` pins Uvicorn to one worker because each worker would independently start the loops. Do not run multiple application instances with this design unless the engine is moved to a dedicated single worker or distributed locking is added.

The three recurring loops are:

| Loop | Default cadence/behavior | Work |
| --- | --- | --- |
| Price loop | Every 20 seconds while any market session is open; 10 minutes when closed | Fetch prices for live calls, update legs, evaluate exits, finalize P&L. |
| Signal loop | Every 15 minutes | Scan configured targets during each segment's entry window, calculate signals, and create calls. |
| Instrument sync loop | On startup and every 24 hours | Refresh complete instrument catalog; retry errors hourly. |

Intervals and generation limits are configured by `RA_*` settings in `app/modules/ra/engine/config.py`. `RA_ENABLED=false` prevents loop startup. The session calendar currently uses weekdays and fixed hours in IST; it does not appear to model exchange holidays.

```mermaid
flowchart TD
    AppStart[FastAPI process starts] --> Enabled{RA_ENABLED?}
    Enabled -->|No| Idle[No RA tasks created]
    Enabled -->|Yes| Spawn[Start price, signal, and instrument loops]
    Spawn --> Prices[Price loop]
    Spawn --> Signals[Signal loop]
    Spawn --> Master[Instrument sync loop]
    Prices --> Live[Load live pending/approved calls]
    Live --> Quote[Fetch latest prices]
    Quote --> Exit{Target, stop, expiry, or time rule?}
    Exit -->|No| CommitP[Save price updates]
    Exit -->|Yes| Finalize[Set exited status, exit price, P&L]
    Signals --> Window{Inside segment entry window?}
    Window -->|No| WaitS[Wait until next interval]
    Window -->|Yes| Scan[Get candles and quote; evaluate signal rules]
    Scan --> Candidate{Valid new call?}
    Candidate -->|No| WaitS
    Candidate -->|Yes| Publish{RA_AUTO_APPROVE?}
    Publish -->|Yes| Approved[Create approved live call]
    Publish -->|No| Pending[Create pending call for admin review]
    Master --> Fetch[Download, validate, and atomically upsert snapshot]
```

### Signal generation

Targets and market sessions are listed in `app/modules/ra/engine/config.py`. Current profiles use daily candles for equity and FO futures, hourly candles for commodity futures, and 15-minute candles for options. Signals are rule-based (EMA trend, RSI, ATR and profile-specific stop/target distances), not machine learning. For each target the generator checks market window, maximum live calls, recent duplicate/cooldown, instrument availability, candle freshness, a valid signal, and a usable live quote. For options it resolves an at-the-money option and prices the leg. Invalid or missing data causes a skip; one target's error is logged while scanning continues.

`RA_AUTO_APPROVE=true` makes generated calls visible immediately; false leaves them pending for administrator review. Pending calls keep receiving price updates and are rejected when older than `RA_PENDING_TTL_HOURS`.

### Price tracking and exits

The tracker fetches quotes for legs on live pending or approved calls. Approved live calls can exit when a single-leg target or stop is hit, an option contract expires, an intraday call reaches square-off/next day, or a swing call reaches the maximum hold. Exit prices are set to the latest observed price and P&L is frozen. Pending calls are updated but are not auto-exited; stale pending calls are rejected after their TTL.

### Manual engine controls

`/api/v1/ra/engine/status`, `/run-signals`, and `/refresh-prices` expose status and manual runs. They require `X-Admin-Key: <RA_ADMIN_API_KEY>` and use `X-Admin-Name` as an optional audit name. Admin call operations under `/api/v1/ra/admin` support listing/reviewing, approving, rejecting, editing, creating, and exiting calls. Historical backfill runs as one in-process background task; default `dry_run=true` only reports what would be created. Poll `/api/v1/ra/admin/backfill/status` for progress.

## 6. Data lifecycle for a call

```mermaid
stateDiagram-v2
    [*] --> Pending: Generated with auto-approve off
    [*] --> ApprovedLive: Generated with auto-approve on / admin publishes
    Pending --> ApprovedLive: Admin approves
    Pending --> Rejected: Admin rejects or pending TTL expires
    ApprovedLive --> Exited: Tracker exit condition or admin exits
    Exited --> [*]
    Rejected --> [*]
```

Core records include users and preferences, auth/reset records, instruments, calls and call legs, subscription plans, and user subscriptions. A call is grouped by segment and has one or more legs referencing instruments. Public call queries only include `approval_status=approved`. Admin views can include pending and rejected records. Migration files under `migrations/versions` define the DB evolution; deploy with `alembic upgrade head`.

## 7. Admin and security boundaries

Admin engine/call/subscription operations use `RA_ADMIN_API_KEY` through `require_admin`. The guard fails closed with 503 if no key is configured and returns 401 for a bad key. The key is sent in `X-Admin-Key`; never expose it in a customer app. `X-Admin-Name` is an optional reviewer label. Customer authentication uses bearer access tokens and database-backed active users. Keep database credentials, JWT secret, Angel credentials, and admin key in deployment secrets, never in source control.

The middleware currently applies the bearer-token requirement to all API paths except the auth allowlist. In particular, a route's `Depends(get_optional_current_user)` does not make it anonymous at the HTTP boundary. To serve anonymous calls, the middleware allowlist and OpenAPI security rules would need an intentional change, and the business policy should be reviewed at the same time.

## 8. Configuration and deployment

Copy `.env.example` to `.env` in the deployment environment and provide real values. Important groups:

| Group | Settings |
| --- | --- |
| App | `APP_ENV`, `DEBUG`, `API_V1_PREFIX`, `SERVER_HOST`, `PORT` |
| Database | `DATABASE_URL`, pool sizing/timeouts |
| Auth | `JWT_SECRET_KEY`, algorithm, token lifetimes |
| Market/catalog | `MARKET_DATA_PROVIDER`, instrument master URL/timeouts/batch size |
| RA/Angel One | `RA_ENABLED`, `RA_AUTO_APPROVE`, `ANGEL_*`, `RA_*` intervals/limits |
| Subscriptions | `SUBSCRIPTIONS_ENFORCED`, `SUBSCRIPTION_PAYMENT_MODE` |

Typical deployment steps:

1. Install `requirements.txt`.
2. Configure the environment and secrets.
3. Run `alembic upgrade head` against the target database.
4. Start one persistent process using `python run_server.py` (also the Procfile command).
5. Monitor `/health`, API logs, `RA_LOG_DIR` engine/audit logs, and the protected engine status endpoint.

Cron is not needed for the scheduler in this deployment model. If the host sleeps or terminates the process, all in-memory loops stop and restart with the service. For multiple replicas, use a separate single scheduler process or an external job/worker architecture; do not duplicate this process-local scheduler accidentally.

## 9. Operational recommendations and current limits

- Use production payment-provider checkout and verified webhooks before accepting real subscription payments; development checkout bypasses payment.
- Set `RA_AUTO_APPROVE=false` while validating signals and review pending calls before publication.
- Keep one engine instance until work is moved to a dedicated worker or protected with distributed locks.
- Monitor provider failures, stale prices, catalog sync status, pending queue age, and DB availability.
- Add exchange holiday calendars and explicit time-zone/market-session tests before relying on automated entries around holidays or schedule changes.
- The default `MARKET_DATA_PROVIDER` is `mock`; the RA engine has its own Angel One client. Confirm the specific features and environment use the intended provider.
- The in-memory scheduler status and backfill progress reset when the process restarts. Persist job state if restart recovery or multi-instance visibility is required.
- Validate API authentication expectations carefully: current middleware requires bearer tokens on all `/api/v1` routes except auth routes.

## 10. Useful references

- `DEPLOYMENT.md` — short operational deployment instructions.
- `.env.example` — environment variable template.
- `app/main.py` — app startup, auth middleware, health route.
- `app/modules/ra/engine/scheduler.py` — background task lifecycle.
- `app/modules/ra/engine/config.py` — markets, targets, and RA settings.
- `app/modules/ra/engine/generator.py` / `tracker.py` — call creation and updates.
- `app/modules/ra/instruments/call_service.py` — call queries, validation, P&L, and lifecycle operations.
- `app/modules/subscriptions/service.py` — active entitlement check.
- `migrations/versions/` — database schema changes.
