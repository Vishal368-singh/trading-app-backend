
import httpx

from app.core.config import settings
from app.core.tls import system_ssl_context


class InstrumentMasterError(Exception):
    """Raised when instrument master download fails."""


class AngelOneInstrumentMasterClient:
    async def download(self) -> list[dict]:
        try:
            async with httpx.AsyncClient(
                timeout=settings.INSTRUMENT_MASTER_TIMEOUT_SECONDS,
                verify=system_ssl_context(),
            ) as client:
                response = await client.get(settings.INSTRUMENT_MASTER_URL)
                response.raise_for_status()

                data = response.json()

            if not isinstance(data, list):
                raise InstrumentMasterError(
                    "Unexpected instrument master format."
                )

            return data

        except httpx.HTTPStatusError as exc:
            raise InstrumentMasterError(
                f"Download failed with HTTP {exc.response.status_code}."
            ) from exc

        except httpx.RequestError as exc:
            raise InstrumentMasterError(
                "Could not connect to Angel One instrument master."
            ) from exc

        except ValueError as exc:
            raise InstrumentMasterError(
                "Instrument master returned invalid JSON."
            ) from exc
