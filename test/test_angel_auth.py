
import asyncio

from app.modules.ra.providers.angel_one.auth import (
    generate_angel_session,
)
from app.modules.ra.providers.angel_one.client import AngelOneAPIError


async def main():
    try:
        session = await generate_angel_session()

        print("Angel One login successful.")
        print("JWT token received:", bool(session.get("jwtToken")))
        print("Refresh token received:", bool(session.get("refreshToken")))
        print("Feed token received:", bool(session.get("feedToken")))

    except AngelOneAPIError as exc:
        print("Angel One authentication:", str(exc))


if __name__ == "__main__":
    asyncio.run(main())
