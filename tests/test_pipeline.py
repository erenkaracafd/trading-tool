"""Characterization tests for pipeline functions — candle selection, evaluate_and_trade_symbol,
and Streamlit-style repeated evaluation.
"""

from __future__ import annotations

from unittest.mock import MagicMock, Mock, patch

import pandas as pd
import pytest

from app import (
    SignalGenerator,
    StrategyConfig,
    TradeExecutor,
    compute_signals,
    evaluate_and_trade_all,
    evaluate_and_trade_symbol,
    get_confirmed_row,
    get_live_row,
)
from tests.conftest import _make_row


def _forced_entry_df(config, side, live_close=None):
    """20-row UTC-hourly DataFrame whose confirmed row (index -2) forces a
    LONG or SHORT entry signal, with indicator columns set exactly like the
    existing per-test constructions. The live row's close defaults to the
    forced confirmed close (so a same-candle retry never trips SL/TP);
    `live_close` overrides it."""
    forced_close = 105.0 if side == "long" else 95.0
    rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
    close = [100.0] * 20
    close[-1] = forced_close if live_close is None else live_close
    df = pd.DataFrame(
        {
            "open": close, "high": [c * 1.01 for c in close],
            "low": [c * 0.99 for c in close], "close": close,
            "volume": [5000.0] * 20,
        },
        index=rng,
    )
    df = compute_signals(df, config)
    if side == "long":
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "close"] = 105.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "macd"] = 1.0
        df.loc[df.index[-2], "macd_signal"] = 0.5
    else:
        df.loc[df.index[-2], "short_entry"] = True
        df.loc[df.index[-2], "close"] = 95.0
        df.loc[df.index[-2], "sma200"] = 100.0
        df.loc[df.index[-2], "rsi"] = 75.0
        df.loc[df.index[-2], "macd"] = -1.0
        df.loc[df.index[-2], "macd_signal"] = -0.5
    return df


def _flat_df(config):
    """20-row UTC-hourly DataFrame with flat closes and no forced signals."""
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
    return compute_signals(df, config)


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

    Terminal outcomes (successful entry, signal exit, SL/TP exit, neutral,
    hold) mark the confirmed candle in last_processed_ts. Retryable outcomes
    (sentiment veto, entry blocked by cash or the position cap) do NOT mark
    the candle, so the same closed candle can be retried once the blocking
    condition clears (Phase 2B3, issue #48).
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

    def test_insufficient_cash_does_not_mark_candle_retries_same_candle(self, executor, config):
        """Blocked by insufficient cash → candle NOT marked; restored cash
        allows exactly one retry on the same candle, then dedup."""
        executor.portfolio.cash = 10.0  # not enough for allocation

        df = _forced_entry_df(config, side="long")
        confirmed_ts = df.index[-2].isoformat()
        executor.cfg.enable_sentiment_filter = False

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        # Retryable block: last_processed_ts is NOT set, no trade recorded
        assert executor.last_processed_ts.get("BTC/USDT") is None
        assert len(executor.trade_log) == 0

        # The blocking condition clears: the same closed candle can succeed once
        executor.portfolio.cash = 1000.0
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is not None
        assert trade.side == "OPEN"
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts
        assert len(executor.trade_log) == 1

        # Same candle is now terminal: further calls are deduplicated
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert len(executor.trade_log) == 1

    def test_position_cap_does_not_mark_candle_retries_same_candle(self, executor_full_positions, config):
        """Blocked by position cap → candle NOT marked; freed capacity allows
        exactly one retry on the same candle, then dedup."""
        df = _forced_entry_df(config, side="long")
        confirmed_ts = df.index[-2].isoformat()
        executor_full_positions.cfg.enable_sentiment_filter = False

        trade = evaluate_and_trade_symbol(
            df, executor_full_positions, "ADA/USDT", sentiment_score=None
        )
        assert trade is None
        assert executor_full_positions.last_processed_ts.get("ADA/USDT") is None
        assert not executor_full_positions.portfolio.is_holding("ADA/USDT")

        # Free one slot (all four fixture positions consume the full cash pool,
        # so restore the allocation cash as well)
        executor_full_positions.portfolio.active_positions.pop("BTC/USDT")
        executor_full_positions.portfolio.cash = 250.0

        trade = evaluate_and_trade_symbol(
            df, executor_full_positions, "ADA/USDT", sentiment_score=None
        )
        assert trade is not None
        assert trade.side == "OPEN"
        assert trade.position_side == "LONG"
        assert executor_full_positions.last_processed_ts.get("ADA/USDT") == confirmed_ts
        assert executor_full_positions.portfolio.is_holding("ADA/USDT")

        # Same candle is now terminal: further calls are deduplicated
        trade = evaluate_and_trade_symbol(
            df, executor_full_positions, "ADA/USDT", sentiment_score=None
        )
        assert trade is None

    def test_sentiment_block_does_not_mark_candle_retries_same_candle(self, executor, config):
        """Blocked by sentiment veto → candle NOT marked; an acceptable later
        sentiment score allows exactly one retry on the same candle."""
        df = _forced_entry_df(config, side="long")
        confirmed_ts = df.index[-2].isoformat()
        # Sentiment veto is opt-in (default off since Phase 1): -0.9 vetoes a LONG
        executor.cfg.enable_sentiment_filter = True

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=-0.9)
        assert trade is None
        assert executor.last_processed_ts.get("BTC/USDT") is None
        assert len(executor.trade_log) == 0

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=0.5)
        assert trade is not None
        assert trade.position_side == "LONG"
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts
        assert len(executor.trade_log) == 1

        # Same candle is now terminal: further calls are deduplicated
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=0.5)
        assert trade is None
        assert len(executor.trade_log) == 1

    def test_last_processed_ts_after_signal_exit(self, executor, config):
        """A successful signal exit (CLOSE_LONG) marks the confirmed candle."""
        from app import compute_signals

        # Open a LONG position directly at 100.0
        row_entry = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        executor.open_position("BTC/USDT", "LONG", 100.0, row_entry, note="test")

        # New candles whose confirmed row forces a long_exit (live price 100.0
        # = entry price, so SL/TP cannot fire first)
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
        df.loc[df.index[-2], "long_exit"] = True
        df.loc[df.index[-2], "rsi"] = 75.0

        confirmed_ts = df.index[-2].isoformat()
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert trade is not None
        assert trade.side == "CLOSE"
        assert trade.reason == "SIGNAL"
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


class TestRetrySafety:
    """Phase 2B3 (issue #48): retryable outcomes never mark or persist the
    candle; terminal outcomes mark exactly once; failures never mark."""

    def test_blocked_attempts_perform_no_save(self, executor, config, monkeypatch):
        """Repeated retryable blocks create no trade and perform no save."""
        executor.portfolio.cash = 10.0  # blocks the entry
        executor.cfg.enable_sentiment_filter = False

        df = _forced_entry_df(config, side="long")
        save_spy = Mock(wraps=executor._save)
        monkeypatch.setattr(executor, "_save", save_spy)

        for _ in range(2):
            trade = evaluate_and_trade_symbol(
                df, executor, "BTC/USDT", sentiment_score=None
            )
            assert trade is None

        assert save_spy.call_count == 0
        assert len(executor.trade_log) == 0
        assert executor.last_processed_ts.get("BTC/USDT") is None

    def test_neutral_marks_once_and_dedups_before_evaluation(self, executor, config, monkeypatch):
        """A neutral candle is terminal: marked on the first call, and the
        second call returns None without re-running signal evaluation."""
        df = _flat_df(config)
        confirmed_ts = df.index[-2].isoformat()

        original_evaluate = SignalGenerator.evaluate
        calls = []

        def spy_evaluate(*args, **kwargs):
            calls.append((args, kwargs))
            return original_evaluate(*args, **kwargs)

        monkeypatch.setattr(SignalGenerator, "evaluate", spy_evaluate)

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts
        assert len(calls) == 1

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert len(calls) == 1  # dedup short-circuits before evaluate

    def test_hold_marks_once_and_dedups_before_evaluation(self, executor, config, monkeypatch):
        """A HOLD decision is terminal: marked on the first call, and the
        second call returns None without re-running signal evaluation."""
        row_entry = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        executor.open_position("BTC/USDT", "LONG", 100.0, row_entry, note="test")

        df = _flat_df(config)
        confirmed_ts = df.index[-2].isoformat()

        original_evaluate = SignalGenerator.evaluate
        calls = []

        def spy_evaluate(*args, **kwargs):
            calls.append((args, kwargs))
            return original_evaluate(*args, **kwargs)

        monkeypatch.setattr(SignalGenerator, "evaluate", spy_evaluate)

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert executor.portfolio.is_holding("BTC/USDT")
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts
        assert len(calls) == 1

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert len(calls) == 1  # dedup short-circuits before evaluate

    def test_sl_tp_exit_marks_confirmed_candle_and_blocks_same_candle_reentry(self, executor, config):
        """An SL exit marks the current confirmed candle so the same candle
        cannot immediately re-open the symbol."""
        row_entry = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        executor.open_position("BTC/USDT", "LONG", 100.0, row_entry, note="test")

        # Live close 97.5 triggers the 2% SL; the confirmed row would signal
        # a fresh LONG entry if it were ever evaluated.
        df = _forced_entry_df(config, side="long", live_close=97.5)
        confirmed_ts = df.index[-2].isoformat()
        executor.cfg.enable_sentiment_filter = False

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"
        assert not executor.portfolio.is_holding("BTC/USDT")
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts

        # Same df again: no re-entry on the same candle
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert not executor.portfolio.is_holding("BTC/USDT")
        assert len([t for t in executor.trade_log if t.side == "OPEN"]) == 1

    def test_symbol_absent_from_data_keeps_timestamp(self, executor, config):
        """A symbol omitted from the scan (market-data failure) never
        mutates its stored timestamp."""
        stored_ts = "2024-01-01T00:00:00+00:00"
        executor.last_processed_ts["MISSING/USDT"] = stored_ts

        data = {"BTC/USDT": _flat_df(config)}
        trades = evaluate_and_trade_all(data, executor, sentiment_data={})

        assert trades == []
        assert executor.last_processed_ts["MISSING/USDT"] == stored_ts

    def test_open_position_exception_propagates_without_marking(self, executor, config, monkeypatch):
        """An unexpected execution exception propagates and does NOT mark
        the candle processed."""
        df = _forced_entry_df(config, side="long")
        executor.cfg.enable_sentiment_filter = False

        def raiser(*args, **kwargs):
            raise RuntimeError("execution boom")

        monkeypatch.setattr(executor, "open_position", raiser)

        with pytest.raises(RuntimeError, match="execution boom"):
            evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert executor.last_processed_ts.get("BTC/USDT") is None
        assert len(executor.trade_log) == 0

    def test_evaluate_exception_propagates_without_marking(self, executor, config, monkeypatch):
        """An unexpected signal-evaluation exception propagates and does NOT
        mark the candle processed."""
        df = _flat_df(config)

        def raiser(*args, **kwargs):
            raise RuntimeError("signal boom")

        monkeypatch.setattr(SignalGenerator, "evaluate", raiser)

        with pytest.raises(RuntimeError, match="signal boom"):
            evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)

        assert executor.last_processed_ts.get("BTC/USDT") is None

    def test_short_sentiment_block_retries_same_candle(self, executor, config):
        """SHORT analog of the sentiment-veto retry: bullish sentiment vetoes,
        a later acceptable score allows one retry on the same candle."""
        df = _forced_entry_df(config, side="short")
        confirmed_ts = df.index[-2].isoformat()
        executor.cfg.enable_sentiment_filter = True  # veto is opt-in since Phase 1

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=0.9)
        assert trade is None
        assert executor.last_processed_ts.get("BTC/USDT") is None
        assert len(executor.trade_log) == 0

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is not None
        assert trade.position_side == "SHORT"
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts
        assert len(executor.trade_log) == 1

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert len(executor.trade_log) == 1

    def test_short_cash_block_retries_same_candle(self, executor, config):
        """SHORT analog of the cash-block retry on the same candle."""
        executor.portfolio.cash = 10.0
        executor.cfg.enable_sentiment_filter = False

        df = _forced_entry_df(config, side="short")
        confirmed_ts = df.index[-2].isoformat()

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None
        assert executor.last_processed_ts.get("BTC/USDT") is None

        executor.portfolio.cash = 1000.0
        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is not None
        assert trade.position_side == "SHORT"
        assert executor.last_processed_ts.get("BTC/USDT") == confirmed_ts

        trade = evaluate_and_trade_symbol(df, executor, "BTC/USDT", sentiment_score=None)
        assert trade is None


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


# ===================================================================
# Phase 2A3C — run_scan via MarketDataService
# ===================================================================


class TestSymbolToInstrument:
    """_symbol_to_instrument conversion tests."""

    def test_btc_usdt(self):
        from trade_tool.pipeline import _symbol_to_instrument
        from trade_tool.instruments import AssetClass, MarketType
        inst = _symbol_to_instrument("BTC/USDT")
        assert inst.asset_class == AssetClass.CRYPTO
        assert inst.venue == "BINANCE"
        assert inst.base_currency == "BTC"
        assert inst.quote_currency == "USDT"
        assert inst.market_type == MarketType.SPOT

    def test_eth_usdt(self):
        from trade_tool.pipeline import _symbol_to_instrument
        inst = _symbol_to_instrument("ETH/USDT")
        assert inst.base_currency == "ETH"
        assert inst.quote_currency == "USDT"

    def test_malformed_no_slash(self):
        from trade_tool.pipeline import _symbol_to_instrument
        with pytest.raises(ValueError, match="BASE/QUOTE"):
            _symbol_to_instrument("BTCUSDT")

    def test_too_many_separators(self):
        from trade_tool.pipeline import _symbol_to_instrument
        with pytest.raises(ValueError, match="BASE/QUOTE"):
            _symbol_to_instrument("BTC/USDT/EXTRA")

    def test_empty_base(self):
        from trade_tool.pipeline import _symbol_to_instrument
        with pytest.raises(ValueError, match="non-empty"):
            _symbol_to_instrument("/USDT")

    def test_empty_quote(self):
        from trade_tool.pipeline import _symbol_to_instrument
        with pytest.raises(ValueError, match="non-empty"):
            _symbol_to_instrument("BTC/")


class TestInstrumentToCompatSymbol:
    """_instrument_to_compat_symbol tests."""

    def test_crypto_round_trip(self):
        from trade_tool.pipeline import _instrument_to_compat_symbol
        from trade_tool.instruments import Instrument, MarketType
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert _instrument_to_compat_symbol(inst) == "BTC/USDT"

    def test_crypto_eth(self):
        from trade_tool.pipeline import _instrument_to_compat_symbol
        from trade_tool.instruments import Instrument, MarketType
        inst = Instrument.crypto(
            venue="BINANCE", symbol="ETH",
            base_currency="ETH", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert _instrument_to_compat_symbol(inst) == "ETH/USDT"

    def test_equity_returns_symbol(self):
        from trade_tool.pipeline import _instrument_to_compat_symbol
        from trade_tool.instruments import Instrument
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        assert _instrument_to_compat_symbol(inst) == "THYAO"


class TestRunScanViaService:
    """run_scan with service=MarketDataService."""

    @pytest.fixture
    def mock_service(self):
        """MarketDataService mock that returns valid MarketDataResult."""
        from unittest.mock import MagicMock
        import pandas as pd
        from datetime import datetime, timezone

        UTC = timezone.utc

        def _make_result(instrument, timeframe, limit=300, adjustment=None):
            rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
            df = pd.DataFrame(
                {
                    "open": [100.0] * 20, "high": [101.0] * 20,
                    "low": [99.0] * 20, "close": [100.0] * 20,
                    "volume": [5000.0] * 20,
                },
                index=rng,
            )
            from trade_tool.market_data.provider import MarketDataResult
            from trade_tool.instruments import AdjustmentPolicy
            now = datetime.now(UTC)
            return MarketDataResult(
                instrument=instrument,
                timeframe=timeframe,
                candles=df,
                source="MOCK",
                requested_at=now,
                received_at=now,
                last_candle_time=df.index[-1].to_pydatetime(),
                adjustment=AdjustmentPolicy.RAW,
            )

        svc = MagicMock()
        svc.fetch_ohlcv.side_effect = _make_result
        return svc

    def test_one_symbol(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        data, errors = run_scan(
            ["BTC/USDT"], "1h", 300, config, service=mock_service,
        )
        assert "BTC/USDT" in data
        assert errors == {}
        # compute_signals applied
        assert "rsi" in data["BTC/USDT"].columns

    def test_multiple_symbols(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        data, errors = run_scan(
            ["BTC/USDT", "ETH/USDT"], "1h", 300, config, service=mock_service,
        )
        assert "BTC/USDT" in data
        assert "ETH/USDT" in data
        assert errors == {}

    def test_one_failure(self, config):
        from trade_tool.pipeline import run_scan
        from unittest.mock import MagicMock
        from trade_tool.market_data.provider import NetworkError

        svc = MagicMock()
        # First symbol succeeds, second fails
        svc.fetch_ohlcv.side_effect = [
            _make_mock_result("BTC/USDT"),
            NetworkError("transient network failure"),
        ]

        data, errors = run_scan(
            ["BTC/USDT", "ETH/USDT"], "1h", 300, config, service=svc,
        )
        assert "BTC/USDT" in data
        assert "ETH/USDT" not in data
        assert "ETH/USDT" in errors
        assert "transient network failure" in errors["ETH/USDT"]

    def test_empty_input(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        data, errors = run_scan(
            [], "1h", 300, config, service=mock_service,
        )
        assert data == {}
        assert errors == {}

    def test_dict_keys_are_compat_strings(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        data, errors = run_scan(
            ["BTC/USDT"], "1h", 300, config, service=mock_service,
        )
        # Keys must be compat symbols, not canonical IDs
        assert "BTC/USDT" in data
        assert "CRYPTO:BINANCE:SPOT:BTC-USDT" not in data

    def test_compute_signals_receives_candles(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        data, errors = run_scan(
            ["BTC/USDT"], "1h", 300, config, service=mock_service,
        )
        result_df = data["BTC/USDT"]
        # compute_signals adds indicator/signal columns
        assert "rsi" in result_df.columns
        assert "macd" in result_df.columns
        assert "sma200" in result_df.columns
        assert "long_entry" in result_df.columns

    def test_service_called_with_correct_args(self, mock_service, config):
        from trade_tool.pipeline import run_scan
        from trade_tool.instruments import Timeframe
        run_scan(["BTC/USDT"], "4h", 123, config, service=mock_service)
        mock_service.fetch_ohlcv.assert_called_once()
        call_args = mock_service.fetch_ohlcv.call_args
        inst, tf, limit_arg = call_args[0]
        assert inst.venue == "BINANCE"
        assert inst.base_currency == "BTC"
        assert tf == Timeframe("4h")
        assert limit_arg == 123

    def test_old_path_unchanged_when_service_none(self, config):
        """When service=None, the DataFetcher path is used unchanged."""
        from trade_tool.pipeline import run_scan
        from unittest.mock import patch, MagicMock

        with patch("trade_tool.pipeline.DataFetcher") as mock_fetcher_cls:
            mock_fetcher = MagicMock()
            mock_fetcher.fetch_all.return_value = ({}, {})
            mock_fetcher_cls.return_value = mock_fetcher

            run_scan(["BTC/USDT"], "1h", 300, config)

            mock_fetcher_cls.assert_called_once_with("binance")
            mock_fetcher.fetch_all.assert_called_once_with(
                ["BTC/USDT"], "1h", 300,
            )

    def test_invalid_timeframe_propagates(self, config):
        """Invalid timeframe string raises ValueError; service is never called."""
        from trade_tool.pipeline import run_scan
        from unittest.mock import MagicMock

        svc = MagicMock()
        with pytest.raises(ValueError):
            run_scan(
                ["BTC/USDT"], "invalid", 300, config, service=svc,
            )
        # Service must not have been called — the error is structural, not
        # a market-data error
        svc.fetch_ohlcv.assert_not_called()

    def test_default_adjustment_raw(self, config):
        """Pipeline relies on MarketDataService.fetch_ohlcv defaulting to RAW."""
        from trade_tool.pipeline import run_scan
        from trade_tool.market_data.provider import MarketDataResult
        from trade_tool.instruments import AdjustmentPolicy

        # Small test double that records the *effective* adjustment value
        captured_adjustment = []

        class RecordingService:
            def fetch_ohlcv(self, instrument, timeframe, limit=300,
                            adjustment=AdjustmentPolicy.RAW):
                captured_adjustment.append(adjustment)
                return _make_mock_result(
                    f"{instrument.base_currency}/{instrument.quote_currency}"
                )

        svc = RecordingService()
        run_scan(["BTC/USDT"], "4h", 123, config, service=svc)

        assert len(captured_adjustment) == 1
        assert captured_adjustment[0] == AdjustmentPolicy.RAW


def _make_mock_result(symbol):
    """Build a mock MarketDataResult for a compatibility symbol."""
    from datetime import datetime, timezone
    import pandas as pd
    from trade_tool.market_data.provider import MarketDataResult
    from trade_tool.instruments import AdjustmentPolicy, Instrument, MarketType, Timeframe

    UTC = timezone.utc
    base, quote = symbol.split("/")
    inst = Instrument.crypto(
        venue="BINANCE", symbol=base,
        base_currency=base, quote_currency=quote,
        market_type=MarketType.SPOT,
    )

    rng = pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC")
    df = pd.DataFrame(
        {"open": [100.0] * 20, "high": [101.0] * 20,
         "low": [99.0] * 20, "close": [100.0] * 20,
         "volume": [5000.0] * 20},
        index=rng,
    )
    now = datetime.now(UTC)
    return MarketDataResult(
        instrument=inst,
        timeframe=Timeframe("1h"),
        candles=df,
        source="MOCK",
        requested_at=now,
        received_at=now,
        last_candle_time=df.index[-1].to_pydatetime(),
        adjustment=AdjustmentPolicy.RAW,
    )


# ===================================================================
# Phase 2A7C — canonical Instrument analysis scan (run_instrument_scan)
# ===================================================================

from datetime import datetime, timezone  # noqa: E402

from trade_tool.config import StrategyConfig  # noqa: E402
from trade_tool.instruments import (  # noqa: E402
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (  # noqa: E402
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
)
from trade_tool.market_data.service import (  # noqa: E402
    MarketDataService,
    RoutePolicy,
    RouteRule,
)
from trade_tool.pipeline import run_instrument_scan  # noqa: E402

_SCAN_UTC = timezone.utc


def _scan_crypto(symbol, quote="USDT", venue="BINANCE") -> Instrument:
    """Build a CRYPTO Instrument routed to the FAKE provider."""
    return Instrument.crypto(
        venue=venue, symbol=symbol,
        base_currency=symbol, quote_currency=quote,
        market_type=MarketType.SPOT,
    )


def _scan_equity(symbol, venue) -> Instrument:
    """Build an EQUITY Instrument on *venue* (routed to FAKE)."""
    return Instrument.equity(venue=venue, symbol=symbol)


def _scan_etf(symbol, venue="XNAS") -> Instrument:
    return Instrument.etf(venue=venue, symbol=symbol)


def _scan_index(symbol, venue="XNAS") -> Instrument:
    return Instrument.index(venue=venue, symbol=symbol)


class _ScanFakeProvider:
    """Local fake ``MarketDataProvider`` for ``run_instrument_scan`` tests.

    ``fetch_calls`` records ``(provider_instrument, timeframe, limit,
    adjustment)`` per fetch.  ``built_results`` records every successfully
    built ``MarketDataResult`` so tests can assert DataFrame identity.
    """

    def __init__(self, fail_on=None):
        self.fail_on = fail_on or {}
        self.fetch_calls: list[tuple] = []
        self.built_results: list[MarketDataResult] = []
        self._supported_tfs = frozenset({
            Timeframe("15m"), Timeframe("1h"), Timeframe("4h"),
            Timeframe("1d"),
        })

    @property
    def provider_id(self):
        return "FAKE"

    @property
    def capabilities(self):
        return ProviderCapabilities(
            provider="FAKE",
            asset_classes=frozenset({AssetClass.CRYPTO, AssetClass.EQUITY}),
        )

    def search_instruments(self, query, asset_class=None):
        return []

    def resolve_instrument(self, instrument):
        return ProviderInstrument(
            instrument=instrument,
            provider="FAKE",
            provider_symbol=instrument.symbol,
            provider_venue_id=instrument.venue,
        )

    def fetch_ohlcv(self, provider_instrument, timeframe, limit=300,
                    adjustment=AdjustmentPolicy.RAW):
        self.fetch_calls.append(
            (provider_instrument, timeframe, limit, adjustment)
        )
        exc = self.fail_on.get(provider_instrument.instrument.canonical_id)
        if exc is not None:
            raise exc
        result = self._build_result(
            provider_instrument.instrument, timeframe, adjustment
        )
        self.built_results.append(result)
        return result

    def supported_timeframes(self, provider_instrument):
        return self._supported_tfs

    @staticmethod
    def _build_result(instrument, timeframe, adjustment):
        idx = pd.date_range(
            "2024-01-01", periods=20, freq=timeframe.value, tz="UTC"
        )
        candles = pd.DataFrame(
            {
                "open": [100.0] * 20, "high": [101.0] * 20,
                "low": [99.0] * 20, "close": [100.0] * 20,
                "volume": [5000.0] * 20,
            },
            index=idx,
        )
        now = datetime.now(_SCAN_UTC)
        return MarketDataResult(
            instrument=instrument,
            timeframe=timeframe,
            candles=candles,
            source="FAKE",
            requested_at=now,
            received_at=now,
            last_candle_time=idx[-1].to_pydatetime(),
            adjustment=adjustment,
        )


def _make_scan_service(fake_provider) -> MarketDataService:
    """Real MarketDataService backed by ``fake_provider`` with FAKE routes."""
    policy = RoutePolicy(rules=(
        RouteRule(provider="FAKE", asset_class=AssetClass.CRYPTO,
                  venue="BINANCE"),
        RouteRule(provider="FAKE", asset_class=AssetClass.EQUITY,
                  venue="XNAS"),
        RouteRule(provider="FAKE", asset_class=AssetClass.EQUITY,
                  venue="XNYS"),
    ))
    return MarketDataService(
        providers={"FAKE": fake_provider}, route_policy=policy
    )


class TestInstrumentScanValidation:
    """Strict fail-fast argument validation for run_instrument_scan."""

    @pytest.fixture
    def scan_setup(self):
        fake = _ScanFakeProvider()
        service = _make_scan_service(fake)
        return service, fake

    @staticmethod
    def _args(service):
        return dict(
            instruments=[_scan_crypto("BTC")],
            timeframe=Timeframe("1h"),
            limit=100,
            cfg=StrategyConfig(),
            service=service,
        )

    def test_instruments_non_list_rejected(self, scan_setup):
        service, fake = scan_setup
        for bad in (None, ("CRYPTO:BINANCE:SPOT:BTC-USDT",), "BTC", {1: 2}, 42):
            kwargs = self._args(service)
            kwargs["instruments"] = bad
            with pytest.raises(TypeError, match="list"):
                run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_instruments_non_instrument_element_rejected(self, scan_setup):
        service, fake = scan_setup
        for bad in (["BTC/USDT"], [object()], ["BTC", None]):
            kwargs = self._args(service)
            kwargs["instruments"] = bad
            with pytest.raises(TypeError, match="Instrument"):
                run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_instruments_empty_list_rejected(self, scan_setup):
        service, fake = scan_setup
        kwargs = self._args(service)
        kwargs["instruments"] = []
        with pytest.raises(ValueError, match="1..100 entries"):
            run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_instruments_101_rejected(self, scan_setup):
        service, fake = scan_setup
        kwargs = self._args(service)
        kwargs["instruments"] = [
            _scan_crypto(f"TKN{i:03d}") for i in range(101)
        ]
        with pytest.raises(ValueError, match="1..100 entries"):
            run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_instruments_100_accepted_boundary(self, scan_setup):
        service, fake = scan_setup
        instruments = [_scan_crypto(f"TKN{i:03d}") for i in range(100)]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert len(data) == 100
        assert errors == {}
        assert len(fake.fetch_calls) == 100

    def test_duplicate_canonical_id_rejected(self, scan_setup):
        service, fake = scan_setup
        kwargs = self._args(service)
        kwargs["instruments"] = [_scan_crypto("BTC"), _scan_crypto("BTC")]
        with pytest.raises(ValueError, match="duplicate"):
            run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_timeframe_non_timeframe_rejected(self, scan_setup):
        service, fake = scan_setup
        kwargs = self._args(service)
        kwargs["timeframe"] = "1h"
        with pytest.raises(TypeError, match="Timeframe"):
            run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_limit_invalid_rejected(self, scan_setup):
        service, fake = scan_setup
        for bad in (True, False, 0, -5, 1.5, "100", None):
            kwargs = self._args(service)
            kwargs["limit"] = bad
            with pytest.raises(ValueError, match="positive int"):
                run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_cfg_non_strategy_config_rejected(self, scan_setup):
        service, fake = scan_setup
        for bad in (None, MagicMock()):
            kwargs = self._args(service)
            kwargs["cfg"] = bad
            with pytest.raises(TypeError, match="StrategyConfig"):
                run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []

    def test_service_non_market_data_service_rejected(self, scan_setup):
        service, fake = scan_setup
        for bad in (MagicMock(), object()):
            kwargs = self._args(service)
            kwargs["service"] = bad
            with pytest.raises(TypeError, match="MarketDataService"):
                run_instrument_scan(**kwargs)
        assert fake.fetch_calls == []


class TestInstrumentScanFetching:
    """Fetch forwarding, ordering, keying, and error semantics."""

    @pytest.fixture
    def scan_setup(self):
        fake = _ScanFakeProvider()
        service = _make_scan_service(fake)
        return service, fake

    def test_timeframe_and_limit_forwarded_exactly(self, scan_setup):
        service, fake = scan_setup
        inst = _scan_crypto("BTC")
        run_instrument_scan(
            [inst], Timeframe("4h"), 123, StrategyConfig(), service
        )
        assert len(fake.fetch_calls) == 1
        pi, tf, limit, adjustment = fake.fetch_calls[0]
        assert pi.instrument == inst
        assert tf == Timeframe("4h")
        assert tf.value == "4h"
        assert limit == 123
        assert adjustment == AdjustmentPolicy.RAW

    def test_caller_order_preserved(self, scan_setup):
        service, fake = scan_setup
        instruments = [
            _scan_equity("AAPL", "XNAS"),
            _scan_crypto("BTC"),
            _scan_equity("MSFT", "XNYS"),
            _scan_crypto("ETH"),
        ]
        run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        fetched = [call[0].instrument for call in fake.fetch_calls]
        assert fetched == instruments
        assert [f is i for f, i in zip(fetched, instruments)] == [True] * 4

    def test_crypto_raw_equity_split_adjusted(self, scan_setup):
        service, fake = scan_setup
        instruments = [
            _scan_crypto("BTC"),
            _scan_equity("AAPL", "XNAS"),
            _scan_equity("MSFT", "XNYS"),
        ]
        run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        adjustments = [call[3] for call in fake.fetch_calls]
        assert adjustments == [
            AdjustmentPolicy.RAW,
            AdjustmentPolicy.SPLIT_ADJUSTED,
            AdjustmentPolicy.SPLIT_ADJUSTED,
        ]

    def test_results_keyed_by_canonical_id_not_symbol(self, scan_setup):
        service, _ = scan_setup
        instruments = [_scan_crypto("BTC"), _scan_equity("AAPL", "XNAS")]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert errors == {}
        assert set(data.keys()) == {
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "EQUITY:XNAS:AAPL",
        }
        assert "BTC" not in data
        assert "BTC/USDT" not in data
        assert "AAPL" not in data

    def test_same_ticker_distinct_venues_no_collision(self, scan_setup):
        service, _ = scan_setup
        instruments = [
            _scan_equity("AAPL", "XNAS"),
            _scan_equity("AAPL", "XNYS"),
        ]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert errors == {}
        assert set(data.keys()) == {"EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"}
        assert len(data) == 2

    def test_crypto_equity_same_symbol_no_collision(self, scan_setup):
        service, _ = scan_setup
        instruments = [
            _scan_crypto("AAPL"),
            _scan_equity("AAPL", "XNAS"),
        ]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert errors == {}
        assert set(data.keys()) == {
            "CRYPTO:BINANCE:SPOT:AAPL-USDT",
            "EQUITY:XNAS:AAPL",
        }

    def test_compute_signals_receives_only_candles(self, scan_setup,
                                                   monkeypatch):
        from trade_tool.pipeline import compute_signals as real_compute_signals

        service, fake = scan_setup
        received = []

        def spy(df, cfg):
            received.append(df)
            return real_compute_signals(df, cfg)

        monkeypatch.setattr("trade_tool.pipeline.compute_signals", spy)

        inst = _scan_crypto("BTC")
        data, errors = run_instrument_scan(
            [inst], Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert errors == {}
        assert len(received) == 1
        # Identity: exactly the provider's candles DataFrame, no wrapper
        assert received[0] is fake.built_results[0].candles
        assert isinstance(received[0], pd.DataFrame)
        assert list(received[0].columns) == [
            "open", "high", "low", "close", "volume",
        ]
        # compute_signals output reached the result dict
        assert "rsi" in data[inst.canonical_id].columns

    def test_market_data_error_isolated_plain_str(self, scan_setup):
        eth_id = "CRYPTO:BINANCE:SPOT:ETH-USDT"
        fake = _ScanFakeProvider(fail_on={
            eth_id: NetworkError("transient network failure"),
        })
        service = _make_scan_service(fake)
        instruments = [_scan_crypto("BTC"), _scan_crypto("ETH"),
                       _scan_crypto("SOL")]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        # Error is recorded as plain str(exc) under the canonical_id
        assert errors == {eth_id: "transient network failure"}
        # The failing instrument is absent while others succeed
        assert set(data.keys()) == {
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "CRYPTO:BINANCE:SPOT:SOL-USDT",
        }
        # Later instruments still fetched after the failure
        assert len(fake.fetch_calls) == 3

    def test_etf_and_index_deterministic_error_without_fetch(self, scan_setup):
        service, fake = scan_setup
        etf = _scan_etf("SPY", "XNAS")
        idx = _scan_index("IXIC", "XNAS")
        instruments = [_scan_crypto("BTC"), etf, idx]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert set(data.keys()) == {"CRYPTO:BINANCE:SPOT:BTC-USDT"}
        assert set(errors.keys()) == {etf.canonical_id, idx.canonical_id}
        for inst in (etf, idx):
            msg = errors[inst.canonical_id]
            assert inst.canonical_id in msg
            assert inst.asset_class.value in msg
        # ETF/INDEX are never routed or fetched
        assert len(fake.fetch_calls) == 1
        assert fake.fetch_calls[0][0].instrument == instruments[0]

    def test_non_market_data_error_propagates(self, scan_setup):
        btc_id = "CRYPTO:BINANCE:SPOT:BTC-USDT"
        fake = _ScanFakeProvider(fail_on={btc_id: RuntimeError("boom")})
        service = _make_scan_service(fake)
        with pytest.raises(RuntimeError, match="boom"):
            run_instrument_scan(
                [_scan_crypto("BTC")], Timeframe("1h"), 100,
                StrategyConfig(), service,
            )

    def test_compute_signals_failure_propagates(self, scan_setup, monkeypatch):
        service, fake = scan_setup

        def raiser(df, cfg):
            raise RuntimeError("indicator boom")

        monkeypatch.setattr("trade_tool.pipeline.compute_signals", raiser)

        with pytest.raises(RuntimeError, match="indicator boom"):
            run_instrument_scan(
                [_scan_crypto("BTC")], Timeframe("1h"), 100,
                StrategyConfig(), service,
            )
        # The fetch happened; only the signal computation failed
        assert len(fake.fetch_calls) == 1

    def test_no_sentiment_execution_persistence_calls(self, scan_setup,
                                                      monkeypatch):
        sentiment_sentinel = MagicMock()
        executor_sentinel = MagicMock()
        pipeline_executor_sentinel = MagicMock()
        monkeypatch.setattr(
            "trade_tool.sentiment.gather_sentiment", sentiment_sentinel
        )
        monkeypatch.setattr(
            "trade_tool.execution.TradeExecutor", executor_sentinel
        )
        monkeypatch.setattr(
            "trade_tool.pipeline.TradeExecutor", pipeline_executor_sentinel
        )

        service, _ = scan_setup
        instruments = [_scan_crypto("BTC"), _scan_equity("AAPL", "XNAS")]
        data, errors = run_instrument_scan(
            instruments, Timeframe("1h"), 100, StrategyConfig(), service
        )
        assert errors == {}
        assert set(data.keys()) == {
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "EQUITY:XNAS:AAPL",
        }
        sentiment_sentinel.assert_not_called()
        executor_sentinel.assert_not_called()
        pipeline_executor_sentinel.assert_not_called()
