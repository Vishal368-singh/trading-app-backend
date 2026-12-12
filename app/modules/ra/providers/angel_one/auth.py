
import pyotp

from app.modules.ra.engine.config import get_angel_settings
from app.modules.ra.providers.angel_one.client import (
    AngelOneClient,
    AngelOneAPIError,
)


async def generate_angel_session() -> dict:
    settings = get_angel_settings()
    if not settings.configured:
        raise AngelOneAPIError(
            "Angel One credentials are not configured."
        )

    totp = pyotp.TOTP(settings.totp_secret).now()

    client = AngelOneClient()

    try:
        session = await client.login(
            client_code=settings.client_code,
            password=settings.pin,
            totp=totp,
        )

        return session

    finally:
        await client.close()
