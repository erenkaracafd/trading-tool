"""The daily candles of the panel: which service gives them, and closed days only."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from trade_tool.instruments import AdjustmentPolicy, AssetClass, Instrument, Timeframe
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.service import MarketDataService


def alpaca_keys(environ: Mapping[str, str]) -> tuple[str, str] | None:
    """The key ID and the secret key of Alpaca when both are set and not blank."""
    key_id = environ.get("APCA_API_KEY_ID", "").strip()
    secret_key = environ.get("APCA_API_SECRET_KEY", "").strip()
    return (key_id, secret_key) if key_id and secret_key else None


def market_service(environ: Mapping[str, str]) -> MarketDataService:
    """The service of the data layer; SPY is served only when the keys are there."""
    return build_application_market_data_service(alpaca_keys=alpaca_keys(environ))


def closed_candles(service: MarketDataService, instrument: Instrument) -> pd.DataFrame:
    """The daily candles of *instrument*, without a day that is still running."""
    crypto = instrument.asset_class is AssetClass.CRYPTO
    result = service.fetch_ohlcv(
        instrument,
        Timeframe("1d"),
        limit=400 if crypto else 300,
        adjustment=AdjustmentPolicy.RAW if crypto else AdjustmentPolicy.SPLIT_ADJUSTED,
    )
    return result.candles if result.last_candle_complete else result.candles.iloc[:-1]
