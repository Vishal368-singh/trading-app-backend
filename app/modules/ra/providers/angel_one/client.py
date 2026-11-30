
import httpx

from app.core.config import settings


class AngelOneAPIError(Exception):
    """Raised when Angel One returns an API or HTTP error."""


class AngelOneClient:
    BASE_URL = "https://apiconnect.angelone.in"

    LOGIN_ENDPOINT = (
        "/rest/auth/angelbroking/user/v1/loginByPassword"
    )

    def __init__(self):
        self.client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            timeout=30.0,
        )

    def _get_headers(self, authorization: str | None = None) -> dict:
        required = {
            "API key": settings.ANGEL_API_KEY,
            "Local IP": settings.ANGEL_CLIENT_LOCAL_IP,
            "Public IP": settings.ANGEL_CLIENT_PUBLIC_IP,
            "MAC address": settings.ANGEL_MAC_ADDRESS,
        }

        missing = [
            name for name, value in required.items() if not value
        ]

        if missing:
            raise AngelOneAPIError(
                "Missing Angel One configuration: "
                + ", ".join(missing)
            )

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": settings.ANGEL_CLIENT_LOCAL_IP,
            "X-ClientPublicIP": settings.ANGEL_CLIENT_PUBLIC_IP,
            "X-MACAddress": settings.ANGEL_MAC_ADDRESS,
            "X-PrivateKey": settings.ANGEL_API_KEY,
        }

        if authorization:
            headers["Authorization"] = f"Bearer {authorization}"

        return headers

    async def login(
        self,
        client_code: str,
        password: str,
        totp: str,
    ) -> dict:
        payload = {
            "clientcode": client_code,
            "password": password,
            "totp": totp,
        }

        try:
            response = await self.client.post(
                self.LOGIN_ENDPOINT,
                json=payload,
                headers=self._get_headers(),
            )

            response.raise_for_status()
            result = response.json()

        except httpx.HTTPStatusError as exc:
            raise AngelOneAPIError(
                f"Angel One HTTP error: {exc.response.status_code}"
            ) from exc

        except httpx.RequestError as exc:
            raise AngelOneAPIError(
                "Unable to connect to Angel One."
            ) from exc

        except ValueError as exc:
            raise AngelOneAPIError(
                "Angel One returned an invalid JSON response."
            ) from exc

        if not result.get("status"):
            raise AngelOneAPIError(
                result.get("message", "Angel One login failed.")
            )

        data = result.get("data") or {}

        required_tokens = ("jwtToken", "refreshToken", "feedToken")

        if not all(data.get(key) for key in required_tokens):
            raise AngelOneAPIError(
                "Angel One login response is missing session tokens."
            )

        return data

    async def close(self):
        await self.client.aclose()
 