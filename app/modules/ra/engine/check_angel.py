"""
Standalone Angel One check. Run on the VPS from the project root:

    python -m app.modules.ra.engine.check_angel

Tests: credentials -> login -> live price -> candles. No database needed.
"""
import asyncio
import sys
from datetime import datetime, timedelta

from app.modules.ra.engine.angel_client import AngelOneClient, AngelOneError
from app.modules.ra.engine.config import IST, get_angel_settings

RELIANCE_NSE_TOKEN = "2885"      # RELIANCE-EQ on NSE


def step(ok: bool, text: str):
    print(("[ OK ] " if ok else "[FAIL] ") + text)
    return ok


async def main() -> int:
    s = get_angel_settings()
    missing = [
        name for name, value in [
            ("ANGEL_API_KEY", s.api_key),
            ("ANGEL_CLIENT_CODE", s.client_code),
            ("ANGEL_PIN", s.pin),
            ("ANGEL_TOTP_SECRET", s.totp_secret),
        ] if not value
    ]
    if not step(not missing, "credentials in .env" + (f" (missing: {', '.join(missing)})" if missing else "")):
        return 1
    print(f"       public IP sent to Angel One: {s.client_public_ip}")

    client = AngelOneClient()

    try:
        await client.login()
        step(True, "login (API key + client code + PIN + TOTP)")
    except AngelOneError as exc:
        step(False, f"login: {exc}")
        print("       Check: IP matches the registered static IP, TOTP secret is the text key, client code/PIN.")
        return 1

    try:
        prices = await client.ltp({"NSE": [RELIANCE_NSE_TOKEN]})
        price = prices.get(("NSE", RELIANCE_NSE_TOKEN))
        step(price is not None and price > 0, f"live price RELIANCE = {price}")
    except AngelOneError as exc:
        step(False, f"live price: {exc}")
        return 1

    try:
        now = datetime.now(IST)
        candles = await client.candles(
            "NSE", RELIANCE_NSE_TOKEN, "ONE_DAY", now - timedelta(days=30), now
        )
        ok = step(len(candles) > 0, f"daily candles received: {len(candles)}")
        if candles:
            c = candles[-1]
            print(f"       latest: {c.ts.date()} O={c.open} H={c.high} L={c.low} C={c.close}")
    except AngelOneError as exc:
        step(False, f"candles: {exc}")
        return 1

    print("\nAll Angel One checks passed. Next: start the server and run the API checks.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
