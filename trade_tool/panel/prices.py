"""The daily candles of the panel: which service gives them, closed days only, and
which instrument a typed code is."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from trade_tool.instruments import (
    AdjustmentPolicy, AssetClass, Instrument, MarketType, Timeframe,
)
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.calendar import day_kind
from trade_tool.market_data.provider import InstrumentNotFoundError
from trade_tool.market_data.providers.alpaca import AlpacaProvider
from trade_tool.market_data.service import MarketDataService

ISTANBUL = ZoneInfo("Europe/Istanbul")
_BIST_DAY_OVER = time(18, 30)


def alpaca_keys(environ: Mapping[str, str]) -> tuple[str, str] | None:
    """The key ID and the secret key of Alpaca when both are set and not blank."""
    key_id = environ.get("APCA_API_KEY_ID", "").strip()
    secret_key = environ.get("APCA_API_SECRET_KEY", "").strip()
    return (key_id, secret_key) if key_id and secret_key else None


def evds_key(environ: Mapping[str, str]) -> str | None:
    """The key of the central bank's EVDS when it is set and not blank."""
    return environ.get("EVDS_API_KEY", "").strip() or None


def market_service(environ: Mapping[str, str], *, yahoo: bool) -> MarketDataService:
    """The service of the data layer. US stocks and funds need the keys of Alpaca;
    stocks of Borsa Istanbul have a source only with *yahoo*."""
    return build_application_market_data_service(
        alpaca_keys=alpaca_keys(environ),
        xist_equity_provider="YAHOO_FINANCE" if yahoo else None,
    )


def closed_candles(
    service: MarketDataService, instrument: Instrument, *, now: datetime,
    since: date | None = None, total_return: bool = False,
) -> pd.DataFrame:
    """The daily candles of *instrument*, without a day that may still be running.

    Binance says that its last day runs, and Alpaca gives closed days only. Yahoo says
    nothing, so the day of Borsa Istanbul is left out until 18:30 there. With *since*,
    the candles reach back to that day where that is possible; *total_return* gives
    prices with the dividends in them.
    """
    crypto = instrument.asset_class is AssetClass.CRYPTO
    adjustment = AdjustmentPolicy.RAW if crypto else AdjustmentPolicy.SPLIT_ADJUSTED
    result = service.fetch_ohlcv(
        instrument,
        Timeframe("1d"),
        limit=_limit(instrument, since, now),
        adjustment=AdjustmentPolicy.TOTAL_RETURN if total_return else adjustment,
    )
    candles = result.candles if result.last_candle_complete else result.candles.iloc[:-1]
    there = now.astimezone(ISTANBUL)
    if (instrument.venue == "XIST" and there.time() < _BIST_DAY_OVER
            and candles.index[-1].date() == there.date()):
        candles = candles.iloc[:-1]
    return candles


def _limit(instrument: Instrument, since: date | None, now: datetime) -> int:
    """How many daily candles are asked for: 400 of crypto and 300 otherwise, and more
    for closes since an earlier day, at most 1,000 and 5,000.

    Yahoo refuses more days than a stock has, so for Borsa Istanbul they are the days
    on which the exchange was open, less 3% for days on which the stock was halted.
    """
    crypto = instrument.asset_class is AssetClass.CRYPTO
    usual, most = (400, 1000) if crypto else (300, 5000)
    if since is None:
        return usual
    days = (now.astimezone(ISTANBUL).date() - since).days + 1
    if instrument.venue == "XIST":
        open_days = sum(
            day_kind("XIST", since + timedelta(step)) != "closed" for step in range(days)
        )
        days = open_days * 97 // 100
    return max(usual, min(days, most))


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
