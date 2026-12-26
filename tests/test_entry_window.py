"""Entry at the live price, for ten minutes after the signal candle (issue #157)."""

from datetime import datetime, timezone

import pandas as pd
import pytest

from trade_tool.config import TREND_BREAKOUT, StrategyConfig, TrendBreakoutConfig
from trade_tool.decision.audit import DecisionAuditStore
from trade_tool.decision.models import DecisionOutcome
from trade_tool.execution import TradeExecutor
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine

SYMBOL = "BTC/USDT"


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _utc(hour: int, minute: int = 0, second: int = 0) -> datetime:
    """A moment on 2024-03-05, far from the real time of any test run."""
    return datetime(2024, 3, 5, hour, minute, second, tzinfo=timezone.utc)


class _Clock:
    """Settable simulated time."""

    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _frame(side: str = "long", live: float = 100.0, forming_hour: int = 10) -> pd.DataFrame:
    """1h candles at 100 with an entry signal on the last closed one.

    The last candle opens at ``forming_hour``, is still forming and trades at ``live``.
    """
    df = pd.DataFrame(
        {
            "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 100.0,
            "atr": 2.0, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 90.0,
            "long_entry": False, "long_exit": False, "short_entry": False, "short_exit": False,
        },
        index=pd.date_range(end=_utc(forming_hour), periods=12, freq="1h"),
    )
    df.loc[df.index[-2], f"{side}_entry"] = True
    df.loc[df.index[-1], "close"] = live
    return df


def _executor(clock: _Clock, **strategy) -> TradeExecutor:
    return TradeExecutor(StrategyConfig(**strategy), storage_path=None, clock=clock)


def _run(executor: TradeExecutor, df: pd.DataFrame, *, fresh=True, risk_engine=None, **options):
    return evaluate_and_trade_all(
        {SYMBOL: df},
        executor,
        risk_engine=risk_engine or RiskEngine(),
        freshness_by_symbol={SYMBOL: fresh},
        scanner_scores={SYMBOL: 1.0},
        trailing_stop=TREND_BREAKOUT,
        **options,
    )


def _reasons(executor: TradeExecutor) -> list:
    return [decision.record.reasons for decision in executor.last_decision_plan.decisions]


@pytest.mark.parametrize("side, live, first_stop", [("long", 125.0, 121.0), ("short", 80.0, 84.0)])
def test_an_entry_is_booked_at_the_live_price(side, live, first_stop):
    executor = _executor(_Clock(_utc(10, 1)))
    # A margin cap, so that the amount depends on the price it is computed from.
    config = RiskConfig(max_risk_per_trade_pct=1.0, max_allocation_per_trade=100.0)

    [trade] = _run(executor, _frame(side, live), risk_engine=RiskEngine(config))

    position = executor.portfolio.active_positions[SYMBOL]
    assert trade.position_side == side.upper()
    assert trade.price == position.entry_price == live
    assert trade.amount == position.amount == pytest.approx(100.0 * config.margin_leverage / live)
    assert trade.stop_loss_price == position.stop_loss_price == first_stop  # two ATR14 away


def test_a_blocked_entry_is_booked_at_the_live_price_of_the_later_cycle():
    clock = _Clock(_utc(10, 0, 30))
    executor = _executor(clock)
    assert _run(executor, _frame(live=101.0), fresh=False) == []

    clock.now = _utc(10, 5, 30)
    [trade] = _run(executor, _frame(live=103.0))

    assert (trade.price, trade.stop_loss_price) == (103.0, 99.0)


@pytest.mark.parametrize("now, opened", [(_utc(10, 10), 1), (_utc(10, 10, 1), 0)])
def test_the_entry_window_ends_ten_minutes_after_the_signal_candle_closed(now, opened):
    executor = _executor(_Clock(now))

    assert len(_run(executor, _frame())) == opened


def test_a_late_entry_is_audited_replayed_and_not_tried_again(tmp_path):
    clock = _Clock(_utc(10, 11))
    executor = _executor(clock)
    store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))
    df = _frame()

    assert _run(executor, df, audit_store=store) == []

    audit = store.load_latest_cycle_audit()
    [refused] = audit.final_plan.decisions
    assert refused.record.outcome is DecisionOutcome.BLOCKED_STALE
    assert refused.record.reasons == ("BLOCK_STALE_SIGNAL",)
    assert audit.replay_snapshot.replay_plan().to_dict() == audit.planned_plan.to_dict()

    clock.now = _utc(10, 12)
    assert _run(executor, df) == []
    assert _reasons(executor) == []  # the candle is done

    clock.now = _utc(11, 1)
    [trade] = _run(executor, _frame(forming_hour=11))  # a signal on the next candle
    assert trade.position_side == "LONG"


def test_a_sentiment_veto_does_not_outlast_the_entry_window():
    clock = _Clock(_utc(10, 5))
    executor = _executor(clock, enable_sentiment_filter=True)
    bearish = {SYMBOL: {"sentiment_score": -0.5}}
    df = _frame()

    assert _run(executor, df, sentiment_data=bearish) == []
    assert _reasons(executor) == [("SENTIMENT_REJECTED",)]  # held back, to be tried again

    clock.now = _utc(10, 11)
    assert _run(executor, df, sentiment_data=bearish) == []
    assert _reasons(executor) == [("BLOCK_STALE_SIGNAL",)]

    clock.now = _utc(10, 12)
    assert _run(executor, df) == []  # the veto is gone, but the candle is done
    assert _reasons(executor) == []


def test_after_a_missing_candle_the_window_still_counts_from_the_signal_candle():
    df = _frame()
    df.index = df.index[:-1].append(pd.DatetimeIndex([_utc(11)]))  # no 10:00 candle
    executor = _executor(_Clock(_utc(11, 1)))  # the signal candle closed at 10:00

    assert _run(executor, df) == []
    assert _reasons(executor) == [("BLOCK_STALE_SIGNAL",)]


@pytest.mark.parametrize("minutes", [0, 1.5, True])
def test_max_entry_delay_minutes_must_be_a_positive_integer(minutes):
    with pytest.raises(ValueError, match="max_entry_delay_minutes"):
        TrendBreakoutConfig(max_entry_delay_minutes=minutes)
