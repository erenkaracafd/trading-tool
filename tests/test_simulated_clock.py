"""Simulated clock and in-memory state of the paper executor (issue #155)."""

from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
import pytest

from trade_tool.config import TREND_BREAKOUT, StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskEngine

SYMBOL = "BTC/USDT"


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _utc(day: int, hour: int, minute: int = 0) -> datetime:
    """A moment in March 2024, far from the real time of any test run."""
    return datetime(2024, 3, day, hour, minute, tzinfo=timezone.utc)


class _Clock:
    """Settable simulated time."""

    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _hourly_frame(forming_open: datetime) -> pd.DataFrame:
    """Flat 1h candles at 100; the last one opens at ``forming_open`` and is still forming."""
    return pd.DataFrame(
        {
            "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 100.0,
            "atr": 2.0, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 90.0,
            "long_entry": False, "long_exit": False, "short_entry": False, "short_exit": False,
        },
        index=pd.date_range(end=forming_open, periods=12, freq="1h"),
    )


def _entry_frame() -> pd.DataFrame:
    """A long entry signal on the last closed candle of 2024-03-05 10:00."""
    df = _hourly_frame(_utc(5, 10))
    df.loc[df.index[-2], "long_entry"] = True
    return df


def _run_cycle(executor: TradeExecutor, df: pd.DataFrame):
    return evaluate_and_trade_all(
        {SYMBOL: df},
        executor,
        risk_engine=RiskEngine(),
        freshness_by_symbol={SYMBOL: True},
        scanner_scores={SYMBOL: 1.0},
        trailing_stop=TREND_BREAKOUT,
    )


def test_injected_clock_dates_trades_daily_baseline_and_plan():
    clock = _Clock(_utc(5, 10, 5))
    executor = TradeExecutor(StrategyConfig(), storage_path=None, clock=clock)

    [opened] = _run_cycle(executor, _entry_frame())

    entry_time = clock.now.isoformat()
    assert opened.timestamp == entry_time
    assert executor.portfolio.active_positions[SYMBOL].entry_time == entry_time
    assert executor.risk_runtime.utc_day == "2024-03-05"
    assert executor.risk_runtime.baseline_captured_at == entry_time
    assert executor.last_decision_plan.timestamp == entry_time

    clock.now = _utc(5, 11, 30)
    stopped = _hourly_frame(_utc(5, 11))
    stopped.loc[stopped.index[-1], ["low", "close"]] = 90.0  # under the initial stop (96)
    [closed] = _run_cycle(executor, stopped)

    assert closed.timestamp == clock.now.isoformat()
    assert executor.last_decision_plan.timestamp == clock.now.isoformat()
    assert executor.realized_pnl_today() < 0

    clock.now = _utc(6, 0, 30)
    assert executor.realized_pnl_today() == 0.0
    assert executor.ensure_daily_risk_baseline() == executor.portfolio.cash
    assert executor.risk_runtime.utc_day == "2024-03-06"


def test_in_memory_cycle_trails_from_a_simulated_entry_and_creates_no_file(tmp_path):
    clock = _Clock(_utc(5, 10, 5))
    executor = TradeExecutor(StrategyConfig(), storage_path=None, clock=clock)
    _run_cycle(executor, _entry_frame())

    clock.now = _utc(5, 12, 30)
    rising = _hourly_frame(_utc(5, 12))
    rising.loc[rising.index[3], "high"] = 150.0  # closed before the entry: ignored
    rising.loc[rising.index[-2], "high"] = 110.0  # best closed high since the entry
    rising.loc[rising.index[-1], ["high", "close"]] = [130.0, 108.0]  # forming: high ignored
    assert _run_cycle(executor, rising) == []
    assert executor.portfolio.active_positions[SYMBOL].stop_loss_price == 105.0  # 110 - 2.5 x 2

    clock.now = _utc(5, 13, 30)
    falling = _hourly_frame(_utc(5, 13))
    falling.loc[falling.index[-2], ["open", "high", "low", "close"]] = 108.0  # closed above the stop
    falling.loc[falling.index[-1], ["low", "close"]] = 104.0  # under the trailed stop only
    [closed] = _run_cycle(executor, falling)

    assert (closed.side, closed.reason, closed.price) == ("CLOSE", "STOP_LOSS", 104.0)
    executor.reset()
    assert list(tmp_path.iterdir()) == []  # no state, lock, temporary, backup or audit file


def test_default_clock_is_the_real_time_looked_up_at_call_time():
    executor = TradeExecutor(StrategyConfig(), storage_path=None)
    frozen = datetime(2030, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    # Patched after construction: existing tests patch the module's datetime this way.
    with patch("trade_tool.execution.datetime") as mock_dt:
        mock_dt.now.return_value = frozen
        opened = executor.open_position(SYMBOL, "LONG", 100.0, pd.Series(dtype=float))

    assert opened.timestamp == frozen.isoformat()
