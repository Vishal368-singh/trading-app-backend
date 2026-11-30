
import pyotp

from app.core.config import settings
from app.modules.ra.providers.angel_one.client import (
    AngelOneClient,
    AngelOneAPIError,
)


async def generate_angel_session() -> dict:
    if not all([
        settings.ANGEL_API_KEY,
        settings.ANGEL_CLIENT_CODE,
        settings.ANGEL_PASSWORD,
        settings.ANGEL_TOTP_SECRET,
    ]):
        raise AngelOneAPIError(
            "Angel One credentials are not configured."
        )

    totp = pyotp.TOTP(settings.ANGEL_TOTP_SECRET).now()

    client = AngelOneClient()

    try:
        session = await client.login(
            client_code=settings.ANGEL_CLIENT_CODE,
            password=settings.ANGEL_PASSWORD,
            totp=totp,
        )

        return session

    finally:
        await client.close()
