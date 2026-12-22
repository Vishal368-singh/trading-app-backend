
import httpx

from app.core.tls import system_ssl_context
from app.modules.ra.engine.config import get_angel_settings
from app.modules.ra.engine.rate_limiter import angel_one_gates


class AngelOneAPIError(Exception):
    """Raised when Angel One returns an API or HTTP error."""


class AngelOneClient:
    LOGIN_ENDPOINT = (
        "/rest/auth/angelbroking/user/v1/loginByPassword"
    )

    def __init__(self):
        self.settings = get_angel_settings()
        self._login_gate, _, _ = angel_one_gates(
            self.settings.client_code,
            self.settings.quote_min_interval_seconds,
            self.settings.candle_min_interval_seconds,
        )
        self.client = httpx.AsyncClient(
            base_url=self.settings.base_url,
            timeout=self.settings.timeout_seconds,
            verify=system_ssl_context(self.settings.ca_bundle or None),
        )

    def _get_headers(self, authorization: str | None = None) -> dict:
        settings = self.settings
        required = {
            "API key": settings.api_key,
            "Local IP": settings.client_local_ip,
            "Public IP": settings.client_public_ip,
            "MAC address": settings.mac_address,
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
            "X-ClientLocalIP": settings.client_local_ip,
            "X-ClientPublicIP": settings.client_public_ip,
            "X-MACAddress": settings.mac_address,
            "X-PrivateKey": settings.api_key,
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
            await self._login_gate.wait()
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
 
