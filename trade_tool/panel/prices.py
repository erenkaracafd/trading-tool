"""The daily candles of the panel: which service gives them, closed days only, and
which instrument a typed code is."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pandas as pd

from trade_tool.instruments import (
    AdjustmentPolicy, AssetClass, Instrument, MarketType, Timeframe,
)
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import InstrumentNotFoundError
from trade_tool.market_data.providers.alpaca import AlpacaProvider
from trade_tool.market_data.service import MarketDataService

_ISTANBUL = ZoneInfo("Europe/Istanbul")
_BIST_DAY_OVER = time(18, 30)


def alpaca_keys(environ: Mapping[str, str]) -> tuple[str, str] | None:
    """The key ID and the secret key of Alpaca when both are set and not blank."""
    key_id = environ.get("APCA_API_KEY_ID", "").strip()
    secret_key = environ.get("APCA_API_SECRET_KEY", "").strip()
    return (key_id, secret_key) if key_id and secret_key else None


def market_service(environ: Mapping[str, str], *, yahoo: bool) -> MarketDataService:
    """The service of the data layer. US stocks and funds need the keys of Alpaca;
    stocks of Borsa Istanbul have a source only with *yahoo*."""
    return build_application_market_data_service(
        alpaca_keys=alpaca_keys(environ),
        xist_equity_provider="YAHOO_FINANCE" if yahoo else None,
    )


def closed_candles(
    service: MarketDataService, instrument: Instrument, *, now: datetime,
) -> pd.DataFrame:
    """The daily candles of *instrument*, without a day that may still be running.

    Binance says that its last day runs, and Alpaca gives closed days only. Yahoo says
    nothing, so the day of Borsa Istanbul is left out until 18:30 there.
    """
    crypto = instrument.asset_class is AssetClass.CRYPTO
    result = service.fetch_ohlcv(
        instrument,
        Timeframe("1d"),
        limit=400 if crypto else 300,
        adjustment=AdjustmentPolicy.RAW if crypto else AdjustmentPolicy.SPLIT_ADJUSTED,
    )
    candles = result.candles if result.last_candle_complete else result.candles.iloc[:-1]
    there = now.astimezone(_ISTANBUL)
    if (instrument.venue == "XIST" and there.time() < _BIST_DAY_OVER
            and candles.index[-1].date() == there.date()):
        candles = candles.iloc[:-1]
    return candles


def written_code(typed: str) -> str:
    """The code as exchanges write it: no spaces around it, capitals, ``ı`` and ``İ`` as I.

    Anything but letters and digits of ASCII raises ``InstrumentNotFoundError``: typed
    text goes into messages and canonical IDs, and nothing is asked about such a code.
    """
    code = typed.strip().replace("ı", "I").replace("İ", "I")
    if not (code.isascii() and code.isalnum()):
        raise InstrumentNotFoundError("a code has letters and digits only")
    return code.upper()


def instrument_for(environ: Mapping[str, str], market: str, code: str) -> Instrument:
    """The instrument behind the typed *code* of *market*: "XIST", "US" or "CRYPTO".

    Only for "US" is something asked: Alpaca names the listing, and its keys have to
    be in *environ*.
    """
    symbol = written_code(code)
    if market == "US":
        return AlpacaProvider(*alpaca_keys(environ)).instrument_for(symbol)
    try:
        if market == "XIST":
            return Instrument.equity(venue="XIST", symbol=symbol)
        return Instrument.crypto(
            venue="BINANCE", symbol=symbol, base_currency=symbol, quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
    except ValueError:  # the instrument model wants a letter first
        raise InstrumentNotFoundError(f"{symbol!r} cannot be named") from None
