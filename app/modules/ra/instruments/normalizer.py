
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.modules.ra.instruments.schemas import (
    EquityInstrument,
    FOInstrument,
)

class AngelOneInstrumentNormalizer:

    SUPPORTED_EXCHANGES = {"NSE", "BSE"}

    SUPPORTED_SERIES = {"EQ", "BE", "SM"}
    FO_INSTRUMENT_TYPES = {
    "FUTIDX",
    "FUTSTK",
    "OPTIDX",
    "OPTSTK",
    "FUTCOM",
    "FUTIRC",
    "FUTIRT",
    "OPTCUR",
    "OPTIRC",
    "OPTFUT",
}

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

    @classmethod
    def normalize_fo(cls, raw_instruments: list[dict]) -> list[FOInstrument]:

        normalized = []
        seen = set()

        for item in raw_instruments:

            exchange = str(item.get("exch_seg", "")).upper().strip()
            instrument_type = str(
                item.get("instrumenttype", "")
            ).upper().strip()

            trading_symbol = str(item.get("symbol", "")).strip()
            provider_token = str(item.get("token", "")).strip()

            if exchange not in {"NFO", "BFO", "MCX", "CDS"}:
                continue

            if instrument_type not in cls.FO_INSTRUMENT_TYPES:
                continue

            if not trading_symbol or not provider_token:
                continue

            try:
                lot_size = int(item.get("lotsize", 0))
                tick_size = Decimal(str(item.get("tick_size", "0")))

                if lot_size < 1 or tick_size <= 0:
                    continue

                expiry_raw = str(item.get("expiry", "")).strip()
                expiry_date = datetime.strptime(
                    expiry_raw, "%d%b%Y"
                ).date()

            except (ValueError, TypeError, InvalidOperation):
                continue

            # Futures have placeholder strike values.
            strike_price = None

            # Options have actual strike values.
            if instrument_type.startswith("OPT"):

                try:
                    raw_strike = Decimal(str(item.get("strike", "0")))

                    if raw_strike <= 0:
                        continue

                    # Angel One option strikes are represented
                    # multiplied by 100 in the instrument master.
                    strike_price = raw_strike / Decimal("100")

                except (InvalidOperation, TypeError):
                    continue

            # Option type is identified by the symbol suffix.
            option_type = None

            if instrument_type.startswith("OPT"):

                try:
                    raw_strike = Decimal(str(item.get("strike", "0")))

                    if raw_strike <= 0:
                        continue

                    divisor = (
                        Decimal("10000000")
                        if exchange == "CDS"
                        else Decimal("100")
                    )

                    strike_price = raw_strike / divisor

                except (InvalidOperation, TypeError):
                    continue            
                
            underlying_symbol = str(
                            item.get("name", "")
                        ).strip() or None

            unique_key = (exchange, provider_token)

            if unique_key in seen:
                continue

            segment = "COMMODITY" if exchange == "MCX" else "FO"

            instrument = FOInstrument(
                provider="angel_one",
                provider_token=provider_token,
                raw_data=item,
                exchange=exchange,
                symbol=underlying_symbol or trading_symbol,
                trading_symbol=trading_symbol,
                name=underlying_symbol,
                segment=segment,
                instrument_type=instrument_type,
                series="DERIVATIVE",
                underlying_symbol=underlying_symbol,
                expiry_date=expiry_date,
                strike_price=strike_price,
                option_type=option_type,
                lot_size=lot_size,
                raw_tick_size=str(item.get("tick_size")),
            )

            normalized.append(instrument)
            seen.add(unique_key)

        return normalized

