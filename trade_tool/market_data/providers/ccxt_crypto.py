"""Market data fetching via ccxt — public OHLCV from exchanges.

This is the existing DataFetcher implementation moved from the old
``trade_tool/market_data.py`` module.  Behaviour is preserved exactly.
"""

from __future__ import annotations

import sys

import pandas as pd

from trade_tool.config import DEFAULT_LIMIT

try:
    import ccxt
except ImportError:
    print("Missing dependency 'ccxt'. Install with: pip install ccxt")
    sys.exit(1)


class DataFetcher:
    """Wraps ccxt to fetch public OHLCV data for one or many symbols.

    A single exchange instance is reused across all symbols so ccxt's
    built-in rate limiter (enableRateLimit=True) paces every call
    automatically — no manual sleeping required.
    """

    def __init__(self, exchange_id: str = "binance"):
        exchange_class = getattr(ccxt, exchange_id)
        self.exchange = exchange_class({"enableRateLimit": True})

    def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = DEFAULT_LIMIT) -> pd.DataFrame:
        """Fetch candles for a single symbol and return a clean, indexed DataFrame.

        Raises:
            RuntimeError: wraps any ccxt/network error with a clear message.
        """
        try:
            raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except ccxt.BadSymbol as e:
            raise RuntimeError(f"Unknown trading pair '{symbol}' on {self.exchange.id}.") from e
        except ccxt.NetworkError as e:
            raise RuntimeError(f"Network error while contacting {self.exchange.id}: {e}") from e
        except ccxt.ExchangeError as e:
            raise RuntimeError(f"Exchange error from {self.exchange.id}: {e}") from e
        except Exception as e:  # noqa: BLE001 - surface anything unexpected clearly
            raise RuntimeError(f"Unexpected error fetching OHLCV data: {e}") from e

        if not raw:
            raise RuntimeError(f"No OHLCV data returned for {symbol} @ {timeframe}.")
        if len(raw) < 3:
            raise RuntimeError(f"Too few candles returned for {symbol} @ {timeframe} to evaluate signals.")

        df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        return df

    def fetch_all(self, symbols: list[str], timeframe: str, limit: int = DEFAULT_LIMIT
                   ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        """Fetch OHLCV for every symbol in the watchlist.

        A failure on one symbol never aborts the scan — it's captured in the
        `errors` dict and the remaining symbols are still fetched.
        """
        data: dict[str, pd.DataFrame] = {}
        errors: dict[str, str] = {}
        for symbol in symbols:
            try:
                data[symbol] = self.fetch_ohlcv(symbol, timeframe, limit)
            except RuntimeError as e:
                errors[symbol] = str(e)
        return data, errors
