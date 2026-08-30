"""Unit and integration tests for Phase 2E4: Decision observability and UI/CLI display."""

import io
from unittest.mock import patch
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    PlannedDecision,
)
from trade_tool.display import decision_plan_to_dataframe, print_decision_plan_summary
from trade_tool.execution import TradeExecutor
from trade_tool.models import Portfolio
from trade_tool.pipeline import evaluate_and_trade_all


def _make_dummy_plan() -> DecisionPlan:
    cand1 = DecisionCandidate(
        symbol="BTC/USDT",
        candidate_type=CandidateType.ENTRY_LONG,
        action="OPEN_LONG",
        signal_price=50000.0,
        confirmed_ts="2026-08-30T12:00:00Z",
        score=95.0,
        market_data_fresh=True,
    )
    rec1 = DecisionRecord(
        decision_id="rec_1",
        timestamp="2026-08-30T12:00:00Z",
        symbol="BTC/USDT",
        action="OPEN_LONG",
        candidate_type=CandidateType.ENTRY_LONG,
        outcome=DecisionOutcome.EXECUTED,

        trade_id=1,
        position_id=1,
    )
    dec1 = PlannedDecision(
        candidate=cand1,
        record=rec1,
        approved=True,
        allocated_margin=1000.0,
        allocated_amount=0.02,
        stop_loss_price=48000.0,
        take_profit_price=54000.0,
    )

    cand2 = DecisionCandidate(
        symbol="ETH/USDT",
        candidate_type=CandidateType.ENTRY_LONG,
        action="OPEN_LONG",
        signal_price=3000.0,
        confirmed_ts="2026-08-30T12:00:00Z",
        score=85.0,
        market_data_fresh=True,
    )
    rec2 = DecisionRecord(
        decision_id="rec_2",
        timestamp="2026-08-30T12:00:00Z",
        symbol="ETH/USDT",
        action="OPEN_LONG",
        candidate_type=CandidateType.ENTRY_LONG,
        outcome=DecisionOutcome.SKIPPED_CAPACITY,
        reasons=("BLOCK_MAX_CONCURRENT_POSITIONS",),
    )
    dec2 = PlannedDecision(
        candidate=cand2,
        record=rec2,
        approved=False,
    )

    return DecisionPlan(decisions=(dec1, dec2))


class TestDecisionDisplay:
    """Test decision plan terminal printing and DataFrame conversion."""

    def test_decision_plan_to_dataframe_empty_or_none(self):
        df_none = decision_plan_to_dataframe(None)
        assert isinstance(df_none, pd.DataFrame)
        assert df_none.empty
        assert "Rank" in df_none.columns
        assert "Symbol" in df_none.columns

        df_empty = decision_plan_to_dataframe(DecisionPlan(decisions=()))
        assert isinstance(df_empty, pd.DataFrame)
        assert df_empty.empty

    def test_decision_plan_to_dataframe_populated(self):
        plan = _make_dummy_plan()
        df = decision_plan_to_dataframe(plan)
        assert len(df) == 2
        assert list(df["Symbol"]) == ["BTC/USDT", "ETH/USDT"]
        assert list(df["Rank"]) == [1, 2]
        assert df.iloc[0]["Status"] == "APPROVED"
        assert "BLOCKED (SKIPPED_CAPACITY)" in df.iloc[1]["Status"]
        assert "$1,000.00" in df.iloc[0]["Allocated Margin"]
        assert "BLOCK_MAX_CONCURRENT_POSITIONS" in df.iloc[1]["Reasons / Sizing"]

    def test_print_decision_plan_summary_output(self):
        plan = _make_dummy_plan()
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            print_decision_plan_summary(plan)

        out = buf.getvalue()
        assert "Trade Tool — Decision Engine Audit & Execution Plan" in out
        assert "BTC/USDT" in out
        assert "ETH/USDT" in out
        assert "APPROVED" in out
        assert "SKIPPED_CAPACITY" in out
        assert "BLOCK_MAX_CONCURRENT_POSITIONS" in out
        assert "Total Evaluated: 2" in out
        assert "Approved: 1" in out
        assert "Blocked/Skipped: 1" in out

    def test_print_decision_plan_summary_none_safe(self):
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            print_decision_plan_summary(None)
        assert buf.getvalue() == ""

    def test_executor_stores_last_decision_plan(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        assert executor.last_decision_plan is None

        now = pd.Timestamp.now(tz="UTC")
        dates = [now - pd.Timedelta(hours=250 - i) for i in range(251)]
        df = pd.DataFrame(
            {
                "open": [100.0] * 251,
                "high": [105.0] * 251,
                "low": [95.0] * 251,
                "close": [100.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [90.0] * 251,
                "atr": [5.0] * 251,
                "long_entry": [False] * 249 + [True, False],
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
        )

        assert executor.last_decision_plan is not None
        assert executor.last_decision_plan.total_count == 1
        assert executor.last_decision_plan.decisions[0].candidate.symbol == "BTC/USDT"
