
from app.modules.ra.instruments.schemas import EquityInstrument


class AngelOneInstrumentNormalizer:

    SUPPORTED_EXCHANGES = {"NSE", "BSE"}

    SUPPORTED_SERIES = {"EQ", "BE", "SM"}

    @classmethod
    def normalize_equity(
        cls,
        raw_instruments: list[dict],
    ) -> list[EquityInstrument]:

        normalized = []
        seen = set()

        for item in raw_instruments:

            exchange = str(
                item.get("exch_seg", "")
            ).upper().strip()

            instrument_type = str(
                item.get("instrumenttype", "")
            ).upper().strip()

            trading_symbol = str(
                item.get("symbol", "")
            ).strip()

            provider_token = str(
                item.get("token", "")
            ).strip()

            # Only NSE and BSE cash-market instruments
            if exchange not in cls.SUPPORTED_EXCHANGES:
                continue

            # Angel One cash-market records have an empty
            # instrumenttype in the inspected master.
            if instrument_type != "":
                continue

            if not trading_symbol or not provider_token:
                continue

            # Identify security series from the symbol suffix
            if "-" in trading_symbol:
                symbol, series = trading_symbol.rsplit("-", 1)
                series = series.upper()

                if series not in cls.SUPPORTED_SERIES:
                    continue

            else:
                # No suffix: accept only records with
                # positive tick size (excludes observed indices).
                symbol = trading_symbol
                series = "REGULAR"

            try:
                lot_size = int(item.get("lotsize", 0))
                tick_size = float(item.get("tick_size", 0))

                if lot_size < 1:
                    continue

                if tick_size <= 0:
                    continue

            except (TypeError, ValueError):
                continue

            unique_key = (exchange, provider_token)

            if unique_key in seen:
                continue

            instrument = EquityInstrument(
                provider="angel_one",
                raw_data=item,
                provider_token=provider_token,
                exchange=exchange,
                symbol=symbol,
                trading_symbol=trading_symbol,
                name=item.get("name"),
                segment="EQUITY",
                instrument_type="EQ",
                series=series,
                lot_size=lot_size,
                raw_tick_size=str(item.get("tick_size")),
            )

            normalized.append(instrument)
            seen.add(unique_key)

        return normalized
