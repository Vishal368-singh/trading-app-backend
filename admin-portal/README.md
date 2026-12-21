# Trading Admin Portal

Angular admin UI for subscription operations and RA call review. It lives separately from the FastAPI application under `admin-portal/`.

## Configure and run

1. Copy `.env.example` to `.env` and set `API_BASE_URL` to the backend API root, for example `http://localhost:8000/api/v1`.
2. Install and start the portal:

   ```powershell
   npm.cmd install
   npm.cmd start
   ```

3. Start the FastAPI backend on port 8000. Its `CORS_ALLOW_ORIGINS` setting must include the portal origin (`http://localhost:4200` by default).
4. Open `http://localhost:4200` and enter the key configured as `RA_ADMIN_API_KEY` by the backend.

The portal writes `API_BASE_URL` to `src/assets/runtime-config.json` before start/build. The URL is public frontend configuration. The admin key is entered at runtime, held in memory for the current tab, and sent as `X-Admin-Key`; it is not stored in the portal `.env` or the built bundle.

## Screens

- **Subscription management:** edit plan price/name/availability, search subscriptions by user UUID, grant access, and change a subscription status.
- **RA call management:** search active instruments, create a manual one-leg RA call, and view/approve/reject calls.

The tab implementations are split into `src/app/subscription-management/` and `src/app/ra-call-management/`. Shared API contracts and HTTP calls live in `src/app/admin-api.service.ts`; the root component only handles connection state and tab navigation.

New manual calls enter the backend pending review queue. Approving a call publishes it through the existing API. All operations use the backend API; this portal does not connect to the database directly.

Production build: `npm.cmd run build`.
