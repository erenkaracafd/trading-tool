"""Characterization tests for DataFetcher — constructor, fetch_ohlcv, error
handling, and fetch_all isolation.

All exchange interactions are fully mocked. No real Binance or network calls.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from trade_tool.config import DEFAULT_LIMIT
from trade_tool.market_data import DataFetcher
from trade_tool.market_data.providers.ccxt_crypto import DataFetcher as _DirectDataFetcher

# DataFetcher through the package __init__ must be the same object
assert DataFetcher is _DirectDataFetcher


# ---------------------------------------------------------------------------
# Deterministic raw OHLCV (the format ccxt returns)
# ---------------------------------------------------------------------------

def _raw_candles(n: int = 3, base_ts: int = 1625097600000,
                 step_ms: int = 86400000) -> list[list]:
    """Build n rows of raw ccxt-style OHLCV lists."""
    rows = []
    for i in range(n):
        ts = base_ts + i * step_ms
        price = 100.0 + i * 5.0
        rows.append([ts, price - 1.0, price + 2.0, price - 3.0, price, 1000.0 + i * 10.0])
    return rows


# ---------------------------------------------------------------------------
# Constructor
# ---------------------------------------------------------------------------

class TestConstructor:
    """Characterize DataFetcher.__init__ exchange setup."""

    def test_uses_requested_exchange_class(self):
        """getattr(ccxt, exchange_id) selects the right exchange class."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange_instance = MagicMock()
            mock_exchange_instance.id = "binance"
            mock_exchange_class.return_value = mock_exchange_instance
            setattr(mock_ccxt, "binance", mock_exchange_class)

            df = DataFetcher("binance")
            mock_exchange_class.assert_called_once_with({"enableRateLimit": True})

    def test_passes_enable_rate_limit_true(self):
        """The exchange is created with enableRateLimit=True."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange_instance = MagicMock()
            mock_exchange_instance.id = "binance"
            mock_exchange_class.return_value = mock_exchange_instance
            setattr(mock_ccxt, "binance", mock_exchange_class)

            DataFetcher("binance")
            call_args = mock_exchange_class.call_args
            assert call_args is not None
            assert call_args[0][0] == {"enableRateLimit": True}

    def test_reuses_exchange_instance(self):
        """The exchange instance created in __init__ is stored as self.exchange."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange_instance = MagicMock()
            mock_exchange_instance.id = "binance"
            mock_exchange_class.return_value = mock_exchange_instance
            setattr(mock_ccxt, "binance", mock_exchange_class)

            df = DataFetcher("binance")
            assert df.exchange is mock_exchange_instance

    def test_exchange_id_attr_is_binance(self):
        """Exchange instance has .id == 'binance' (used in error messages)."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange_instance = MagicMock()
            mock_exchange_instance.id = "binance"
            mock_exchange_class.return_value = mock_exchange_instance
            setattr(mock_ccxt, "binance", mock_exchange_class)

            df = DataFetcher("binance")
            assert df.exchange.id == "binance"


# ---------------------------------------------------------------------------
# Successful fetch_ohlcv
# ---------------------------------------------------------------------------

class TestFetchOhlcvSuccess:
    """Characterize a normal, successful fetch_ohlcv call."""

    @pytest.fixture
    def fetcher(self):
        """DataFetcher whose exchange returns 3 deterministic mock candles."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange = MagicMock()
            mock_exchange.id = "binance"
            mock_exchange.fetch_ohlcv.return_value = _raw_candles(3)
            mock_exchange_class.return_value = mock_exchange
            setattr(mock_ccxt, "binance", mock_exchange_class)
            yield DataFetcher("binance")

    def test_calls_exchange_with_correct_args(self, fetcher):
        """fetch_ohlcv passes symbol, timeframe, and limit through to the exchange."""
        fetcher.fetch_ohlcv("BTC/USDT", "1h", 300)
        fetcher.exchange.fetch_ohlcv.assert_called_once_with(
            "BTC/USDT", timeframe="1h", limit=300
        )

    def test_calls_exchange_with_default_limit(self, fetcher):
        """When no limit is given, DEFAULT_LIMIT (300) is used."""
        fetcher.fetch_ohlcv("BTC/USDT", "1h")
        fetcher.exchange.fetch_ohlcv.assert_called_once_with(
            "BTC/USDT", timeframe="1h", limit=DEFAULT_LIMIT
        )

    def test_columns_are_in_correct_order(self, fetcher):
        """Returned DataFrame has columns: open, high, low, close, volume."""
        result = fetcher.fetch_ohlcv("BTC/USDT", "1h")
        assert list(result.columns) == ["open", "high", "low", "close", "volume"]

    def test_timestamp_is_utc_datetime_index(self, fetcher):
        """The 'timestamp' column is converted to UTC and set as the index."""
        result = fetcher.fetch_ohlcv("BTC/USDT", "1h")
        assert isinstance(result.index, pd.DatetimeIndex)
        assert result.index.tz is not None
        assert str(result.index.tz) == "UTC"

    def test_index_name_is_timestamp(self, fetcher):
        """set_index('timestamp') should leave the index name as 'timestamp'."""
        result = fetcher.fetch_ohlcv("BTC/USDT", "1h")
        assert result.index.name == "timestamp"

    def test_preserves_ohlcv_values(self, fetcher):
        """Raw OHLCV values are preserved through conversion."""
        raw = _raw_candles(3)
        result = fetcher.fetch_ohlcv("BTC/USDT", "1h")
        assert float(result.iloc[0]["open"]) == float(raw[0][1])
        assert float(result.iloc[0]["high"]) == float(raw[0][2])
        assert float(result.iloc[0]["low"]) == float(raw[0][3])
        assert float(result.iloc[0]["close"]) == float(raw[0][4])
        assert float(result.iloc[0]["volume"]) == float(raw[0][5])

    def test_timestamp_values_are_correct(self, fetcher):
        """Millisecond timestamps are correctly converted to UTC datetimes."""
        raw = _raw_candles(3)
        result = fetcher.fetch_ohlcv("BTC/USDT", "1h")
        import pandas as pd
        expected_ts = pd.to_datetime(raw[0][0], unit="ms", utc=True)
        assert result.index[0] == expected_ts


# ---------------------------------------------------------------------------
# Error handling — empty response and too few candles
# ---------------------------------------------------------------------------

class TestFetchOhlcvErrors:
    """Characterize fetch_ohlcv RuntimeError messages for data issues."""

    def _make_fetcher(self, raw_return_value):
        """Create a DataFetcher whose exchange returns a controlled raw value."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange = MagicMock()
            mock_exchange.id = "binance"
            mock_exchange.fetch_ohlcv.return_value = raw_return_value
            mock_exchange_class.return_value = mock_exchange
            setattr(mock_ccxt, "binance", mock_exchange_class)
            return DataFetcher("binance")

    def test_empty_response_raises(self):
        """Empty list → RuntimeError with the exact existing message."""
        df = self._make_fetcher([])
        with pytest.raises(RuntimeError, match=r"No OHLCV data returned for BTC/USDT @ 1h\."):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_too_few_candles_one(self):
        """One candle → RuntimeError (fewer than 3)."""
        df = self._make_fetcher(_raw_candles(1))
        with pytest.raises(RuntimeError, match=r"Too few candles returned for BTC/USDT @ 1h to evaluate signals\."):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_too_few_candles_two(self):
        """Two candles → RuntimeError (fewer than 3)."""
        df = self._make_fetcher(_raw_candles(2))
        with pytest.raises(RuntimeError, match=r"Too few candles returned for BTC/USDT @ 1h to evaluate signals\."):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_three_candles_succeeds(self):
        """Exactly three candles should succeed."""
        df = self._make_fetcher(_raw_candles(3))
        result = df.fetch_ohlcv("BTC/USDT", "1h")
        assert len(result) == 3


# ---------------------------------------------------------------------------
# Error handling — ccxt exceptions wrapped as RuntimeError
# ---------------------------------------------------------------------------

class TestFetchOhlcvExceptionMapping:
    """Characterize that ccxt exceptions are translated to RuntimeError
    with the exact existing message templates."""

    def _make_fetcher_that_raises(self, exception_instance):
        """Create a DataFetcher whose exchage.fetch_ohlcv raises *exception_instance*."""
        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            # We need real ccxt exception types for the except clauses to match.
            import ccxt as real_ccxt
            # We only mock the exchange creation; ccxt exception classes are real.
            mock_exchange_class = MagicMock()
            mock_exchange = MagicMock()
            mock_exchange.id = "binance"
            mock_exchange.fetch_ohlcv.side_effect = exception_instance
            mock_exchange_class.return_value = mock_exchange
            setattr(mock_ccxt, "binance", mock_exchange_class)
            # Keep real ccxt exception classes accessible
            mock_ccxt.BadSymbol = real_ccxt.BadSymbol
            mock_ccxt.NetworkError = real_ccxt.NetworkError
            mock_ccxt.ExchangeError = real_ccxt.ExchangeError
            return DataFetcher("binance")

    def test_bad_symbol_wraps_correctly(self):
        """ccxt.BadSymbol → RuntimeError with 'Unknown trading pair' message."""
        import ccxt as real_ccxt
        df = self._make_fetcher_that_raises(real_ccxt.BadSymbol("No such pair"))
        with pytest.raises(RuntimeError, match=r"Unknown trading pair 'BTC/USDT' on binance\."):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_network_error_wraps_correctly(self):
        """ccxt.NetworkError → RuntimeError with 'Network error' message."""
        import ccxt as real_ccxt
        df = self._make_fetcher_that_raises(real_ccxt.NetworkError("Connection reset"))
        with pytest.raises(RuntimeError, match=r"Network error while contacting binance: Connection reset"):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_exchange_error_wraps_correctly(self):
        """ccxt.ExchangeError → RuntimeError with 'Exchange error' message."""
        import ccxt as real_ccxt
        df = self._make_fetcher_that_raises(real_ccxt.ExchangeError("Server overloaded"))
        with pytest.raises(RuntimeError, match=r"Exchange error from binance: Server overloaded"):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_unexpected_exception_wraps_correctly(self):
        """A non-ccxt exception → RuntimeError with 'Unexpected error' message."""
        df = self._make_fetcher_that_raises(ValueError("something broke"))
        with pytest.raises(RuntimeError, match=r"Unexpected error fetching OHLCV data: something broke"):
            df.fetch_ohlcv("BTC/USDT", "1h")

    def test_bad_symbol_includes_correct_symbol_in_message(self):
        """BadSymbol for ETH/USDT mentions ETH/USDT (not the fetcher's default symbol)."""
        import ccxt as real_ccxt
        df = self._make_fetcher_that_raises(real_ccxt.BadSymbol("No such pair"))
        with pytest.raises(RuntimeError, match=r"Unknown trading pair 'ETH/USDT' on binance\."):
            df.fetch_ohlcv("ETH/USDT", "4h")

    def test_generic_exception_is_chained(self):
        """The original exception is the __cause__ of the RuntimeError."""
        original = ValueError("disk full")
        df = self._make_fetcher_that_raises(original)
        with pytest.raises(RuntimeError) as exc_info:
            df.fetch_ohlcv("BTC/USDT", "1h")
        assert exc_info.value.__cause__ is original


# ---------------------------------------------------------------------------
# fetch_all — per-symbol isolation
# ---------------------------------------------------------------------------

class TestFetchAll:
    """Characterize that fetch_all isolates failures per symbol."""

    RAW_BTC = _raw_candles(3, base_ts=1625097600000)
    RAW_ETH = _raw_candles(3, base_ts=1625184000000)

    def _make_fetcher(self, side_effects: dict):
        """DataFetcher where fetch_ohlcv delegates to a dict of symbol→return/exception."""
        import ccxt as real_ccxt

        def _fake_fetch_ohlcv(symbol, timeframe=None, limit=None):
            entry = side_effects[symbol]
            if isinstance(entry, Exception):
                raise entry
            return entry

        with patch("trade_tool.market_data.providers.ccxt_crypto.ccxt") as mock_ccxt:
            mock_exchange_class = MagicMock()
            mock_exchange = MagicMock()
            mock_exchange.id = "binance"
            mock_exchange.fetch_ohlcv.side_effect = _fake_fetch_ohlcv
            mock_exchange_class.return_value = mock_exchange
            setattr(mock_ccxt, "binance", mock_exchange_class)
            mock_ccxt.BadSymbol = real_ccxt.BadSymbol
            mock_ccxt.NetworkError = real_ccxt.NetworkError
            mock_ccxt.ExchangeError = real_ccxt.ExchangeError
            return DataFetcher("binance")

    def test_all_symbols_succeed(self):
        """When every symbol returns data, data contains all and errors is empty."""
        df = self._make_fetcher({
            "BTC/USDT": self.RAW_BTC,
            "ETH/USDT": self.RAW_ETH,
        })
        data, errors = df.fetch_all(["BTC/USDT", "ETH/USDT"], "1h")
        assert set(data.keys()) == {"BTC/USDT", "ETH/USDT"}
        assert errors == {}
        assert len(data["BTC/USDT"]) == 3
        assert len(data["ETH/USDT"]) == 3

    def test_one_failure_does_not_abort_others(self):
        """BTC fails → errors has BTC, data has ETH (scan continues)."""
        import ccxt as real_ccxt
        btc_error = real_ccxt.NetworkError("timeout")
        df = self._make_fetcher({
            "BTC/USDT": btc_error,
            "ETH/USDT": self.RAW_ETH,
        })
        data, errors = df.fetch_all(["BTC/USDT", "ETH/USDT"], "1h")
        assert "BTC/USDT" in errors
        assert "ETH/USDT" in data
        assert "BTC/USDT" not in data

    def test_error_message_preserved_in_errors_dict(self):
        """The exact RuntimeError message text appears in the errors dict."""
        import ccxt as real_ccxt
        btc_error = real_ccxt.NetworkError("timeout")
        df = self._make_fetcher({
            "BTC/USDT": btc_error,
            "ETH/USDT": self.RAW_ETH,
        })
        data, errors = df.fetch_all(["BTC/USDT", "ETH/USDT"], "1h")
        assert "Network error while contacting binance: timeout" in errors["BTC/USDT"]

    def test_multiple_failures_all_captured(self):
        """When multiple symbols fail, all are in errors."""
        import ccxt as real_ccxt
        df = self._make_fetcher({
            "BTC/USDT": real_ccxt.BadSymbol("nope"),
            "ETH/USDT": real_ccxt.NetworkError("conn reset"),
            "SOL/USDT": self.RAW_ETH,  # reuse ETH raw data for simplicity
        })
        data, errors = df.fetch_all(["BTC/USDT", "ETH/USDT", "SOL/USDT"], "1h")
        assert len(errors) == 2
        assert "BTC/USDT" in errors
        assert "ETH/USDT" in errors
        assert "SOL/USDT" in data
        assert len(data["SOL/USDT"]) == 3

    def test_no_symbols_returns_empty_both(self):
        """Empty symbol list → empty data and errors dicts."""
        df = self._make_fetcher({})
        data, errors = df.fetch_all([], "1h")
        assert data == {}
        assert errors == {}

    def test_empty_response_error_is_captured_by_fetch_all(self):
        """An empty response from fetch_ohlcv → captured in errors, not raised."""
        df = self._make_fetcher({
            "BTC/USDT": [],  # empty response
        })
        data, errors = df.fetch_all(["BTC/USDT"], "1h")
        assert "BTC/USDT" in errors
        assert "No OHLCV data returned" in errors["BTC/USDT"]
        assert "BTC/USDT" not in data

    def test_too_few_candles_error_is_captured_by_fetch_all(self):
        """Too-few-candles from fetch_ohlcv → captured in errors, not raised."""
        df = self._make_fetcher({
            "BTC/USDT": _raw_candles(1),  # only 1 candle
        })
        data, errors = df.fetch_all(["BTC/USDT"], "1h")
        assert "BTC/USDT" in errors
        assert "Too few candles" in errors["BTC/USDT"]
        assert "BTC/USDT" not in data
