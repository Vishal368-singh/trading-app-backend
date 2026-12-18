# Backend deployment

1. Install dependencies in a virtual environment with `pip install -r requirements.txt`.
2. Create `.env` from `.env.example`, set the database and authentication values, and keep `.env` out of source control. Configure Angel One credentials only when live market data is intended.
3. Set `APP_ENV=production` and `DEBUG=false`. `RA_ENABLED` controls RA price, signal, and instrument jobs; `RA_SCANNER_AUTO_REFRESH_ENABLED` controls scanner and algo jobs.
4. Apply the database schema with `alembic upgrade head`.
5. Run the API and scheduler separately: `python run_server.py` and `python -m app.core.scheduler`. The API lifespan does not start scheduling jobs. The scheduler holds a PostgreSQL advisory lock, so a second scheduler process exits instead of duplicating work.

For a 4 GB KVM VPS, run one API worker and one scheduler process. Example service definitions are in `deploy/systemd/`. Adjust their `WorkingDirectory`, `User`, and virtual environment path, then install and enable them:

```sh
sudo cp deploy/systemd/trading-api.service deploy/systemd/trading-scheduler.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now trading-api.service trading-scheduler.service
sudo systemctl status trading-api.service trading-scheduler.service
sudo journalctl -u trading-api.service -f
sudo journalctl -u trading-scheduler.service -f
```

The API uses a small database pool (4 connections plus 2 overflow in the sample unit); the scheduler defaults to 4 connections plus 2 overflow. The scheduler keeps one connection checked out for its PostgreSQL advisory lock, so its remaining pool capacity serves overlapping price, signal, and scanner jobs. Override those values for your database capacity. PostgreSQL is required for the advisory lock.

All scheduler timing is controlled by `SCHEDULER_*`, `PRICE_REFRESH_INTERVAL`, `CLOSED_MARKET_REFRESH_INTERVAL`, `RA_SIGNAL_INTERVAL`, `SCANNER_INTERVAL`, `ALGO_INTERVAL`, `INSTRUMENT_REFRESH_INTERVAL`, and `INSTRUMENT_RETRY_INTERVAL`. Defaults are 20 seconds for open-market prices, 10 minutes while markets are closed, 15 minutes for RA signals, 5 minutes for scanner refresh, 1 minute for algo execution, 24 hours for instrument refresh, and 1 hour for failed instrument retries. Jobs use the configured IANA timezone, coalesce missed intervals, and apply the configured misfire grace period so downtime does not trigger a burst of market work.

Instrument refresh applies the equity, F&O, and MCX snapshot atomically; missing instruments are marked inactive while historical call references remain intact. Scanner refresh retains market-session checks and limits candidate scans using `RA_SCANNER_MAX_CANDIDATES`. Angel One quotes are batched at no more than 50 tokens; the existing provider throttles remain in effect.

On its first enabled scanner refresh, the scheduler idempotently provisions system-managed Equity, F&O, and Commodity scanners and linked algos from the RA target universe. It refreshes those scanners automatically and records fresh RA-generated signals in `algo_runs`; the RA engine remains the only path that creates trade calls. Apply the database migration before restarting the scheduler. System-managed entries appear in authenticated scanner/algo lists but cannot be edited or paused by users.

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
