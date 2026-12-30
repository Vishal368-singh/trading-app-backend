# Paper Trading Frontend Integration

For the consolidated APK binding tables for paper trading, portfolio journal, alerts, and notifications, see [Portfolio, Alerts, Notifications, and Paper Trading API](PORTFOLIO_ALERTS_PAPER_TRADING_APK_API.md).

This guide describes the backend paper trading API for the frontend. All routes use the `/api/v1/paper-trading` prefix and require the signed-in user's bearer token. Paper orders and fills are virtual; the backend does not submit orders to a broker. Angel One LTP quotes are used for simulated fills and position marks.

## Prerequisites

- Apply the paper trading Alembic migration before enabling the feature.
- Send `Authorization: Bearer <access-token>` on every request.
- Use instrument IDs returned by the authenticated instrument APIs. The instrument must be active, supplied by `angel_one`, and in `EQUITY`, `FO`, or `COMMODITY`.
- Treat monetary values as decimal amounts in INR. Convert them with a decimal-safe library or retain their original string representation; avoid binary floating-point arithmetic for calculations.

Base URL examples below use `/api/v1`. Use the deployment's configured API origin in the frontend.

## Recommended screen flow

1. Load `GET /paper-trading/account`, `GET /paper-trading/positions`, and the recent orders and fills.
2. Let the user choose an active instrument and submit an order. Use instrument tick size and lot size metadata to guide valid input; the backend validates both.
3. After a successful order submission, refresh account, positions, and orders. A marketable order returns `FILLED`; a non-marketable limit returns `PENDING` with reserved simulated margin.
4. For pending limits and protective orders, call `POST /paper-trading/refresh` on a deliberate user action or a modest polling interval while the screen is active. Refresh fetches current quotes and can fill or reject orders, update marks, and trigger stop-loss or target exits.
5. Offer cancellation only for `PENDING` orders. Offer account reset as a clearly labeled destructive action and send the exact confirmation value documented below.

## Endpoints

### Account summary

`GET /paper-trading/account`

Creates the user's paper account on first access. Example response:

```json
{
  "id": "a15993ae-8c2e-4ec2-96fc-0b36a2bc3013",
  "currency": "INR",
  "initial_balance": 1000000.0,
  "cash_balance": 1000000.0,
  "available_cash": 1000000.0,
  "simulated_margin_used": 0.0,
  "unrealized_pnl": 0.0,
  "simulated_fees": 0.0,
  "account_equity": 1000000.0,
  "open_positions": 0,
  "pending_orders": 0,
  "margin_model": {
    "EQUITY": "100% notional",
    "FO_FUTURE": "20% notional",
    "FO_OPTION_BUY": "100% premium notional",
    "FO_OPTION_SELL": "20% notional",
    "COMMODITY": "25% notional"
  },
  "data_source": "Angel One LTP quotes; orders and fills are paper-only"
}
```

`available_cash` is cash balance minus simulated margin used. Open positions reserve margin; buying a position does not debit its full notional from cash. Realized P&L changes cash. Fees are currently zero.

### Submit an order

`POST /paper-trading/orders` returns HTTP `201`.

Market order body:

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

Limit order body:

```json
{
  "instrument_id": "2383e1f6-1a7d-4a3b-abc2-cc49df031572",
  "side": "SELL",
  "quantity": 10,
  "order_type": "LIMIT",
  "limit_price": 110.0
}
```

`side` is `BUY` or `SELL`; `order_type` is `MARKET` or `LIMIT` and defaults to `MARKET`. Quantity must be a positive integer no greater than 10,000,000. A limit price is required for a limit order and forbidden for a market order. Stop loss, target, and limit price must be positive and match the instrument tick size. FO and commodity quantities must be multiples of the instrument lot size.

The response contains `id`, instrument identity and display fields, order inputs, `status`, `fill_price`, `margin_reserved`, `rejection_reason`, timestamps, and `current_market_price`. A limit that is not marketable remains pending. A buy limit crosses when LTP is at or below its limit; a sell limit crosses when LTP is at or above its limit. Marketable limit fills use the current LTP.

Stop loss and target must be on the proper side of the expected entry price: below/above for a buy, above/below for a sell. For a pending limit, refresh also checks those values against the actual simulated fill price. If the quote makes a bracket invalid, the pending order is rejected and its reservation is released.

### List orders

`GET /paper-trading/orders?status=PENDING&limit=100`

`status` is optional and accepts `PENDING`, `FILLED`, `CANCELLED`, or `REJECTED`. `limit` defaults to 100 and must be from 1 to 200. Response shape:

```json
{ "data": [ { "id": "...", "status": "PENDING" } ] }
```

The endpoint returns the newest matching orders first. It does not provide cursor pagination.

### Cancel a pending order

`POST /paper-trading/orders/{order_id}/cancel`

No request body. Response:

```json
{ "id": "...", "status": "CANCELLED" }
```

Only pending orders can be cancelled. Cancellation releases reserved margin. A missing order, including an order owned by another user, returns `404`; a non-pending order returns `409`.

### List positions

`GET /paper-trading/positions`

Response is `{ "data": [...] }`. Each position includes `instrument_id`, `symbol`, `exchange`, `segment`, `side` (`LONG` or `SHORT`), absolute `quantity`, `signed_quantity`, `average_price`, `last_price`, `unrealized_pnl`, optional `stop_loss` and `target`, `simulated_margin`, and `updated_at`. Closed positions are omitted. Position marks update when refresh succeeds.

### List fills

`GET /paper-trading/fills?limit=100`

Response is `{ "data": [...] }`, newest first. Each fill includes `id`, `order_id`, instrument ID and symbol, `side`, `quantity`, `price`, `realized_pnl`, and `created_at`. `limit` is 1–200 and defaults to 100. There is no cursor pagination.

### Refresh quotes and simulate fills

`POST /paper-trading/refresh`

No request body. The response contains an updated `account`, `filled_pending_orders`, and `triggered_exits`. Refresh processes crossed pending limits, updates live position marks, and creates market exits when a stop loss or target is reached. A pending order may be rejected if available simulated margin no longer covers it or if its protective prices are invalid at the fill price.

Refresh needs no user input if there are no pending orders or open positions. The frontend should handle provider errors and retain the last successfully loaded view.

### Audit history

`GET /paper-trading/audit?limit=100`

Response is `{ "data": [...] }`, newest first. Events include order creation, fill, cancellation, rejection, protective exit, and account reset. Each event contains `id`, `event_type`, `details`, and `created_at`. `limit` is 1–200 and defaults to 100.

### Reset account

`POST /paper-trading/reset`

Show a confirmation prompt and send:

```json
{ "confirmation": "RESET" }
```

Reset cancels pending orders, clears open positions and protective prices, restores INR 1,000,000 cash, and preserves order/fill history. It appends an audit event and returns the account summary. Any other confirmation value returns `422`.

## Errors and UI handling

| HTTP | Meaning | Suggested frontend response |
| --- | --- | --- |
| `401` | Missing or invalid bearer token | Re-authenticate. |
| `404` | Unknown/inactive instrument, missing account when requested internally, or order not found/not owned | Show that the selected resource is unavailable. |
| `409` | Insufficient simulated margin or attempt to cancel a non-pending order | Keep inputs; show the server's message and current account/order state. |
| `422` | Invalid body, quantity, tick size, lot size, or bracket price | Show field-level validation where possible. |
| `502` | Quote request failed or no current quote was returned for order creation | Explain that no order was created; allow retry. |
| `503` | Angel One quote credentials are unavailable | Explain that live quote data is currently unavailable. |

FastAPI validation errors generally use `{ "detail": ... }`; service errors return a `detail` message as well. Do not mark an order successful until the HTTP request succeeds and use the returned `status` as authoritative.

## Suggested TypeScript shapes

```ts
type PaperSide = "BUY" | "SELL";
type PaperOrderType = "MARKET" | "LIMIT";
type PaperOrderStatus = "PENDING" | "FILLED" | "CANCELLED" | "REJECTED";

type PaperOrderRequest = {
  instrument_id: string;
  side: PaperSide;
  quantity: number;
  order_type?: PaperOrderType;
  limit_price?: number | string;
  stop_loss?: number | string;
  target?: number | string;
};

type DataResponse<T> = { data: T[] };
```

## Deployment checklist

- Apply migration `20261228s014_add_paper_trading`.
- Confirm the API has Angel One quote credentials and the user's selected instruments have active Angel One provider tokens.
- Confirm frontend requests include the bearer token and use the documented `/api/v1` routes.
- Keep paper trading clearly labeled as simulated and display the stated margin model and zero-fee assumption.
