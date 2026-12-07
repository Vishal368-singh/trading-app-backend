
import httpx


class InstrumentMasterError(Exception):
    """Raised when instrument master download fails."""


class AngelOneInstrumentMasterClient:
    URL = (
        "https://margincalculator.angelone.in/"
        "OpenAPI_File/files/OpenAPIScripMaster.json"
    )

    async def download(self) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.get(self.URL)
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
