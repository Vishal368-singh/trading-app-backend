# Paper trading

For Android/API binding tables covering paper trading, S16 portfolio journal, S18 alerts, and the unified notifications feed, see [Portfolio, Alerts, Notifications, and Paper Trading API](../../../docs/PORTFOLIO_ALERTS_PAPER_TRADING_APK_API.md).

This module maintains a separate virtual account, orders, positions, fills, and append-only audit events. It has no broker order interface. Its only provider call is Angel One LTP for simulated fills and mark-to-market refreshes.

## Simulation assumptions

- New accounts start with ₹1,000,000 virtual cash.
- Equity margin is 100% of notional; futures margin is 20%; long option margin is 100% of premium notional; short option margin is 20%; commodity margin is 25%.
- Quantity is shares/contracts. FO and commodity quantities must be multiples of the instrument lot size.
- Market orders fill at the current LTP. A buy limit is marketable when LTP is at or below its limit; a sell limit is marketable when LTP is at or above its limit. Marketable limits fill at LTP when it is better than the limit.
- Non-marketable limits reserve simulated margin and remain pending until `/refresh` observes a crossing quote.
- `/refresh` also updates position marks and simulates stop-loss/target market exits.
- Fees are zero in this version. This is a virtual trading model, not a broker or exchange margin calculation.
- Reset requires `{"confirmation":"RESET"}`. It cancels pending orders, clears live positions, restores starting cash, preserves order/fill history, and appends an `ACCOUNT_RESET` audit event.

## API

All routes require a signed-in user's bearer token.

- `GET /api/v1/paper-trading/account`
- `POST /api/v1/paper-trading/orders`
- `GET /api/v1/paper-trading/orders?status=PENDING&limit=100`
- `POST /api/v1/paper-trading/orders/{order_id}/cancel`
- `GET /api/v1/paper-trading/positions`
- `GET /api/v1/paper-trading/fills?limit=100`
- `POST /api/v1/paper-trading/refresh`
- `GET /api/v1/paper-trading/audit?limit=100`
- `POST /api/v1/paper-trading/reset`

Apply the Alembic migration before using the endpoints.
