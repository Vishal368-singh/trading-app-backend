# Backend deployment

1. Install dependencies with `pip install -r requirements.txt`.
2. Create the server `.env` from `.env.example` and replace the database, JWT, admin, and Angel One placeholders with real values. Keep `.env` out of source control.
3. Set `APP_ENV=production` and `DEBUG=false`. Set `RA_ENABLED=true` and `RA_AUTO_APPROVE=true` only when automatic RA call creation and publication are intended.
4. Apply the database schema with `alembic upgrade head`.
5. Start the service with `python run_server.py` or the included `Procfile` command. The launcher binds to `SERVER_HOST` and `PORT` and always starts one Uvicorn worker because the RA scheduler runs inside the application process.

The health endpoint is `/health`; API routes use the `API_V1_PREFIX` setting. The RA status endpoint reports whether Angel One credentials are configured without returning credentials or the admin API key.

The instrument master is refreshed once when the RA scheduler starts and every 24 hours after a successful refresh. Failed refreshes retry hourly. The full equity, F&O, and MCX snapshot is applied atomically; missing rows are marked inactive while historical call references remain intact.
