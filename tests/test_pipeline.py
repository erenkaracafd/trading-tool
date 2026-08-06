"""Characterization tests for pipeline functions — candle selection, evaluate_and_trade_symbol,
and Streamlit-style repeated evaluation.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from app import (
    SignalGenerator,
    StrategyConfig,
    TradeExecutor,
    evaluate_and_trade_all,
    evaluate_and_trade_symbol,
    get_confirmed_row,
    get_live_row,
)
from tests.conftest import _make_row


class TestCandleSelection:
    """Characterize get_confirmed_row and get_live_row."""

    def test_get_confirmed_row_selects_second_to_last(self, ohlcv_300):
        """With 300 rows, confirmed row is iloc[-2]."""
        confirmed = get_confirmed_row(ohlcv_300)
        assert confirmed.name == ohlcv_300.index[-2]

    def test_get_confirmed_row_single_row_fallback(self):
        """With only 1 row, confirmed row is iloc[-1] (same as live row)."""
        df = pd.DataFrame(
            {"close": [100.0]},
            index=pd.date_range("2024-01-01", periods=1, freq="1h", tz="UTC"),
        )
        confirmed = get_confirmed_row(df)
        assert confirmed.name == df.index[-1]

    def test_get_live_row_always_last(self, ohlcv_300):
        """Live row is always iloc[-1]."""
        live = get_live_row(ohlcv_300)
        assert live.name == ohlcv_300.index[-1]


class TestLastProcessedTs:
    """Characterize last_processed_ts updates after various outcomes.

    Key finding: last_processed_ts is set unconditionally at line 1317,
    regardless of whether a trade occurred. A candle is never re-evaluated
    even when the entry was blocked by cash, position cap, or sentiment.
    """

    def test_last_processed_ts_after_successful_entry(self, executor, config):
        """Successful entry updates last_processed_ts for the symbol."""
        from app import compute_signals

        # Build a DataFrame where the confirmed row has a LONG entry signal
        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        # Make row -2 look like a long entry: close > sma200, rsi < 35
        close[-2] = 105.0
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)

        # Force the confirmed row to have long_entry=True and indicators right
        # (We can't control what compute_signals produced, so we directly set it)
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5

        confirmed_ts = df.index[-2].isoformat()

        # Disable sentiment filter to ensure entry succeeds
        executor.cfg.enable_sentiment_filter = False
        evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts

    def test_last_processed_ts_after_insufficient_cash(self, executor, config):
        """Blocked by insufficient cash → last_processed_ts STILL updated."""
        from app import compute_signals

        executor.portfolio.cash = 10.0  # not enough for allocation

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5

        confirmed_ts = df.index[-2].isoformat()
        executor.cfg.enable_sentiment_filter = False
        evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        # last_processed_ts is set even though no trade occurred
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts

    def test_last_processed_ts_after_position_limit(self, executor_full_positions, config):
        """Blocked by position cap → last_processed_ts STILL updated."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5

        confirmed_ts = df.index[-2].isoformat()
        executor_full_positions.cfg.enable_sentiment_filter = False
        evaluate_and_trade_symbol(
            df, executor_full_positions, "ADA/USDT", sentiment_score=None
        )

        assert executor_full_positions.last_processed_ts.get("ADA/USDT") == confirmed_ts

    def test_last_processed_ts_after_sentiment_block(self, executor, config):
        """Blocked by sentiment → last_processed_ts STILL updated."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5

        confirmed_ts = df.index[-2].isoformat()
        # Bearish sentiment blocks the LONG entry
        evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=-0.9)

        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts

    def test_last_processed_ts_after_no_signal(self, executor, config):
        """No signal on the candle → last_processed_ts STILL updated."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)

        confirmed_ts = df.index[-2].isoformat()
        evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts


class TestDuplicatePrevention:
    """Characterize the one-shot-per-candle policy."""

    def test_same_candle_not_evaluated_twice(self, executor, config):
        """Second evaluation of the same candle returns None immediately."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)

        # First call (no signal expected, but ts is still recorded)
        executor.cfg.enable_sentiment_filter = False
        t1 = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        # Second call with same data → None
        t2 = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert t2 is None

    def test_streamlit_repeated_evaluation_no_duplicates(self, executor, config):
        """Two evaluate_and_trade_all calls with same data → second produces no new trades."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        data = {"BTC/USDT": df}
        executor.cfg.enable_sentiment_filter = False

        trades_1 = evaluate_and_trade_all(data, executor, sentiment_data={})
        trades_2 = evaluate_and_trade_all(data, executor, sentiment_data={})

        # Second pass should produce no new trades (same candles already processed)
        assert len(trades_2) == 0


class TestSLTPBeforeSignal:
    """Characterize SL/TP evaluation priority over signal evaluation."""

    def test_sl_tp_checked_before_signal(self, executor):
        """When both SL and an exit signal exist, SL fires (checked first)."""
        from tests.conftest import _make_row

        # Open a LONG position
        row_entry = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        executor.open_position("BTC/USDT", "LONG", 100.0, row_entry, note="test")

        # Now check SL at price 97.9 (triggers -2.1%)
        # The live row doesn't matter for SL check — it only uses price
        live_row = _make_row(close=97.9, rsi=75.0, long_exit=True)

        trade = executor.check_stop_loss_take_profit("BTC/USDT", 97.9, live_row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"

        # Position should be closed
        assert not executor.portfolio.is_holding("BTC/USDT")


class TestOneTradePerCycle:
    """Characterize at-most-one-action per symbol per cycle."""

    def test_sl_tp_prevents_signal_evaluation(self, executor, config):
        """When SL/TP fires, signal evaluation is skipped for that cycle."""
        from app import compute_signals, evaluate_and_trade_symbol

        # Open LONG
        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close_vals = [100.0] * 20
        close_vals[-1] = 97.5  # live row: -2.5% from entry, triggers SL
        df = pd.DataFrame(
            {
                "open": close_vals, "high": [c * 1.01 for c in close_vals],
                "low": [c * 0.99 for c in close_vals], "close": close_vals,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)

        row_entry = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        executor.open_position("BTC/USDT", "LONG", 100.0, row_entry, note="test")

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"


class TestRunScan:
    """Characterize run_scan behavior with a mocked DataFetcher."""

    def test_run_scan_constructs_binance_fetcher(self, config):
        """run_scan instantiates DataFetcher('binance') and delegates to fetch_all."""
        from app import run_scan

        with patch("trade_tool.pipeline.DataFetcher") as mock_fetcher_cls:
            mock_fetcher = MagicMock()
            mock_fetcher.fetch_all.return_value = ({}, {})
            mock_fetcher_cls.return_value = mock_fetcher

            run_scan(["BTC/USDT"], "1h", 300, config)

            mock_fetcher_cls.assert_called_once_with("binance")
            mock_fetcher.fetch_all.assert_called_once_with(
                ["BTC/USDT"], "1h", 300
            )

    def test_run_scan_returns_data_and_errors(self, config):
        """run_scan returns (data_dict, errors_dict) from the fetcher."""
        from app import run_scan
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        df = pd.DataFrame(
            {
                "open": [100.0] * 20, "high": [101.0] * 20,
                "low": [99.0] * 20, "close": [100.0] * 20,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )

        with patch("trade_tool.pipeline.DataFetcher") as mock_fetcher_cls:
            mock_fetcher = MagicMock()
            mock_fetcher.fetch_all.return_value = (
                {"BTC/USDT": df}, {"ETH/USDT": "network error"}
            )
            mock_fetcher_cls.return_value = mock_fetcher

            data, errors = run_scan(["BTC/USDT", "ETH/USDT"], "1h", 300, config)

        assert "BTC/USDT" in data
        assert "ETH/USDT" in errors
        assert errors["ETH/USDT"] == "network error"

    def test_run_scan_computes_signals_for_each_symbol(self, config):
        """Each raw DataFrame in fetch_all results gets compute_signals applied."""
        from app import run_scan

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        raw_df = pd.DataFrame(
            {
                "open": [100.0] * 20, "high": [101.0] * 20,
                "low": [99.0] * 20, "close": [100.0] * 20,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )

        with patch("trade_tool.pipeline.DataFetcher") as mock_fetcher_cls:
            mock_fetcher = MagicMock()
            mock_fetcher.fetch_all.return_value = ({"BTC/USDT": raw_df}, {})
            mock_fetcher_cls.return_value = mock_fetcher

            data, errors = run_scan(["BTC/USDT"], "1h", 300, config)

        # compute_signals adds indicator + signal columns
        result = data["BTC/USDT"]
        assert "rsi" in result.columns
        assert "macd" in result.columns
        assert "sma200" in result.columns
        assert "long_entry" in result.columns


class TestShortEntryAndClosePaths:
    """Cover SHORT entry and CLOSE action paths in evaluate_and_trade_symbol."""

    def test_short_entry_through_evaluate_and_trade_symbol(self, executor, config):
        """evaluate_and_trade_symbol with short_entry=True opens SHORT position."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        df.loc[df.index[-2], "short_entry"] = True
        df.loc[df.index[-2], "close"] = 95.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 75.0
        df.loc[df.index[-2], "macd"] = -1.0
        df.loc[df.index[-2], "macd_signal"] = -0.5

        executor.cfg.enable_sentiment_filter = False
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert trade is not None
        assert trade.side == "OPEN"
        assert trade.position_side == "SHORT"

    def test_close_position_through_evaluate_and_trade_symbol(self, executor, config):
        """evaluate_and_trade_symbol with long_exit=True closes an existing LONG."""
        from app import compute_signals

        # Open a LONG position first
        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df_entry = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df_entry = compute_signals(df_entry, config)
        df_entry.loc[df_entry.index[-2], "long_entry"] = True
        df_entry.loc[df_entry.index[-2], "close"] = 105.0
        df_entry.loc[df_entry.index[-2], "sma200"] = 100.0
        df_entry.loc[df_entry.index[-2], "rsi"] = 30.0
        df_entry.loc[df_entry.index[-2], "macd"] = 1.0
        df_entry.loc[df_entry.index[-2], "macd_signal"] = 0.5

        executor.cfg.enable_sentiment_filter = False
        evaluate_and_trade_symbol(df_entry, executor, "BTC/USDT", sentiment_score=None)

        # Now create new candles where the confirmed row triggers a long_exit
        rng2 = pd.date_range("2024-01-21", periods=20, freq="1h", tz="UTC")
        close2 = [105.0] * 20
        df_exit = pd.DataFrame(
            {
                "open": close2, "high": [c * 1.01 for c in close2],
                "low": [c * 0.99 for c in close2], "close": close2,
                "volume": [5000.0] * 20,
            },
            index=rng2,
        )
        df_exit = compute_signals(df_exit, config)
        df_exit.loc[df_exit.index[-2], "long_exit"] = True
        df_exit.loc[df_exit.index[-2], "rsi"] = 75.0

        trade = evaluate_and_trade_symbol(df_exit, executor, "BTC/USDT", sentiment_score=None)

        assert trade is not None
        assert trade.side == "CLOSE"
        assert trade.reason == "SIGNAL"


class TestEvaluateAndTradeAllWithTrade:
    """Cover the 'trade is not None' append path in evaluate_and_trade_all."""

    def test_evaluate_and_trade_all_collects_trades(self, executor, config):
        """When trades fire, they are collected in the returned list."""
        from app import compute_signals

        rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
        close = [100.0] * 20
        df = pd.DataFrame(
            {
                "open": close, "high": [c * 1.01 for c in close],
                "low": [c * 0.99 for c in close], "close": close,
                "volume": [5000.0] * 20,
            },
            index=rng,
        )
        df = compute_signals(df, config)
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5

        executor.cfg.enable_sentiment_filter = False
        data = {"BTC/USDT": df}
        trades = evaluate_and_trade_all(data, executor, sentiment_data={})

        assert len(trades) == 1
        assert trades[0].symbol == "BTC/USDT"
        assert trades[0].side == "OPEN"
        assert trades[0].position_side == "LONG"
