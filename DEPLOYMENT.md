# Backend deployment

1. Install dependencies with `pip install -r requirements.txt`.
2. Create the server `.env` from `.env.example` and replace the database, JWT, admin, and Angel One placeholders with real values. Keep `.env` out of source control.
3. Set `APP_ENV=production` and `DEBUG=false`. Set `RA_ENABLED=true` and `RA_AUTO_APPROVE=true` only when automatic RA call creation and publication are intended.
4. Apply the database schema with `alembic upgrade head`.
5. Start the service with `python run_server.py` or the included `Procfile` command. The launcher binds to `SERVER_HOST` and `PORT` and always starts one Uvicorn worker because the RA, scanner, and algo schedulers run inside the application process.

The health endpoint is `/health`; API routes use the `API_V1_PREFIX` setting. The RA status endpoint reports whether Angel One credentials are configured without returning credentials or the admin API key.

The instrument master is refreshed once when the RA scheduler starts and every 24 hours after a successful refresh. Failed refreshes retry hourly. The full equity, F&O, and MCX snapshot is applied atomically; missing rows are marked inactive while historical call references remain intact.

Active saved scanners are refreshed automatically during weekday market sessions. Segment-specific scanners run only while that segment is open; broad scanners query only currently open segments. The default cycle waits 60 seconds after finishing a refresh and scans up to 200 instruments per scanner (`RA_SCANNER_REFRESH_INTERVAL_SECONDS` and `RA_SCANNER_MAX_CANDIDATES`). Angel One quote requests are batched at no more than 50 tokens and spaced by at least 1.1 seconds; candle requests are spaced by at least 2 seconds. Active algos save signal runs from fresh scanner snapshots. Algo output remains signal-only until stop-loss and target rules are configured. Scanner and algo run history is retained indefinitely, so database storage grows over time and must be monitored/backed up. Keep one application instance so multiple schedulers do not duplicate provider requests or signal runs. Set `RA_SCANNER_AUTO_REFRESH_ENABLED=false` to disable this loop independently of `RA_ENABLED`.

## Subscriptions

Subscription access and checkout are controlled by `SUBSCRIPTIONS_ENFORCED` and
`SUBSCRIPTION_PAYMENT_MODE`. The current development setting,
`SUBSCRIPTION_PAYMENT_MODE=development_auto`, lets an authenticated customer
purchase an active plan through `POST /api/v1/subscriptions/checkout` with
`{"plan_id":"<plan UUID>"}`; the backend records the subscription as a
development activation and bypasses payment. `GET /api/v1/subscriptions/plans`
lists available plans and `GET /api/v1/subscriptions/me` returns the customer's
subscriptions.

Set `SUBSCRIPTION_PAYMENT_MODE=provider` to create a pending subscription instead.
That mode intentionally does not grant access or claim a payment was made. A
provider account, hosted checkout creation, and provider-specific signed webhook
verification still need to be configured before accepting real payments. Never
use development mode in production. After provider integration, keep
`SUBSCRIPTIONS_ENFORCED=true` so only confirmed, active subscriptions grant access.
