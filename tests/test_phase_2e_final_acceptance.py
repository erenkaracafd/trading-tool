"""Phase 2E Final Acceptance and Stabilization Audit Suite.

Cross-layer end-to-end acceptance tests verifying:
1. Deterministic opportunity ranking & canonical symbol tie-breaking.
2. Exit-first capacity and cash recycling end-to-end.
3. Sequential working portfolio risk constraints and projected sizing.
4. Fail-closed freshness gating across pipeline execution.
5. Strict retryability vs terminal persistence invariants.
6. Decision observability, UI DataFrame generation, and console audit rendering.
"""

from datetime import datetime, timedelta, timezone
import io
from unittest.mock import patch
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.decision import (
    CandidateType,
    DecisionCandidate,
    DecisionEngine,
    DecisionOutcome,
    DecisionPlan,
    PlannedDecision,
)
from trade_tool.display import decision_plan_to_dataframe, print_decision_plan_summary
from trade_tool.execution import TradeExecutor
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine, RiskReason


def _make_sample_df(
    *,
    live_close: float = 100.0,
    confirmed_close: float = 100.0,
    long_entry: bool = False,
    short_entry: bool = False,
    long_exit: bool = False,
    short_exit: bool = False,
    atr: float = 5.0,
) -> pd.DataFrame:
    now = datetime.now(timezone.utc)
    dates = [now - timedelta(hours=250 - i) for i in range(251)]
    le = [False] * 249 + [long_entry, False]
    se = [False] * 249 + [short_entry, False]
    lx = [False] * 249 + [long_exit, False]
    sx = [False] * 249 + [short_exit, False]
    closes = [100.0] * 249 + [confirmed_close, live_close]

    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [100.0] * 251,
            "rsi": [30.0] * 251,
            "macd": [1.0] * 251,
            "macd_signal": [0.5] * 251,
            "sma200": [90.0] * 251,
            "atr": [atr] * 251,
            "long_entry": le,
            "short_entry": se,
            "long_exit": lx,
            "short_exit": sx,
        },
        index=pd.DatetimeIndex(dates),
    )


class TestDeterministicRankingAndTieBreaking:
    """Audit deterministic candidate ranking & canonical symbol tie-breaking."""

    def test_ranking_by_score_descending(self):
        cand_a = DecisionCandidate(
            symbol="AAA/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=75.0,
        )
        cand_b = DecisionCandidate(
            symbol="BBB/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=90.0,
        )
        cand_c = DecisionCandidate(
            symbol="CCC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=82.0,
        )

        sorted_cands = DecisionEngine.sort_candidates([cand_a, cand_b, cand_c])
        assert [c.symbol for c in sorted_cands] == ["BBB/USDT", "CCC/USDT", "AAA/USDT"]

    def test_deterministic_symbol_tie_breaking(self):
        cand_z = DecisionCandidate(
            symbol="ZZZ/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )
        cand_a = DecisionCandidate(
            symbol="AAA/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )
        cand_m = DecisionCandidate(
            symbol="MMM/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )

        sorted_cands = DecisionEngine.sort_candidates([cand_z, cand_m, cand_a])
        assert [c.symbol for c in sorted_cands] == ["AAA/USDT", "MMM/USDT", "ZZZ/USDT"]


class TestExitFirstCapacityRecyclingEndToEnd:
    """Audit exit-first capacity and cash recycling in runtime pipeline."""

    def test_signal_exit_recycles_slot_and_cash_for_ranked_entry(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=0.0)

        # Pre-seed active position on HELD/USDT
        executor.portfolio.active_positions["HELD/USDT"] = PositionRecord(
            symbol="HELD/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
        )

        df_held = _make_sample_df(long_exit=True, live_close=100.0, confirmed_close=100.0)
        df_entry1 = _make_sample_df(long_entry=True, live_close=50.0, confirmed_close=50.0)

        df_entry2 = _make_sample_df(long_entry=True, live_close=25.0, confirmed_close=25.0)

        # Pass in non-ranked dict order
        data = {
            "ENTRY2/USDT": df_entry2,
            "HELD/USDT": df_held,
            "ENTRY1/USDT": df_entry1,
        }
        scanner_scores = {
            "ENTRY1/USDT": 95.0,
            "ENTRY2/USDT": 70.0,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            scanner_scores=scanner_scores,
            freshness_by_symbol={"ENTRY1/USDT": True, "ENTRY2/USDT": True, "HELD/USDT": True},
        )

        assert len(executed) == 2
        # Exit was executed first
        assert executed[0].symbol == "HELD/USDT"
        assert executed[0].side == "CLOSE"
        assert executed[0].reason == "SIGNAL"

        # Higher-scoring entry (ENTRY1, 95.0) won the freed slot over ENTRY2 (70.0)
        assert executed[1].symbol == "ENTRY1/USDT"
        assert executed[1].side == "OPEN"
        assert "ENTRY1/USDT" in executor.portfolio.active_positions
        assert "ENTRY2/USDT" not in executor.portfolio.active_positions

    def test_dynamic_stop_recycles_slot_and_cash_for_ranked_entry(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=800.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=0.0)

        # Pre-seed active position with stop loss
        executor.portfolio.active_positions["STOPPED/USDT"] = PositionRecord(
            symbol="STOPPED/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=95.0,
            take_profit_price=120.0,
        )

        # Live price drops to 90 (below SL 95)
        df_stopped = _make_sample_df(live_close=90.0, confirmed_close=98.0)
        df_new = _make_sample_df(long_entry=True, live_close=40.0, confirmed_close=40.0)

        data = {
            "NEW/USDT": df_new,
            "STOPPED/USDT": df_stopped,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            freshness_by_symbol={"NEW/USDT": True, "STOPPED/USDT": True},
        )

        assert len(executed) == 2
        assert executed[0].symbol == "STOPPED/USDT"
        assert executed[0].reason == "STOP_LOSS"
        assert executed[1].symbol == "NEW/USDT"
        assert executed[1].side == "OPEN"


class TestSequentialWorkingPortfolioRiskConstraints:
    """Audit sequential working portfolio sizing and risk limits across opportunities."""

    def test_portfolio_risk_budget_exhaustion(self):
        risk_cfg = RiskConfig(
            max_portfolio_risk_pct=0.03,  # 3% total portfolio risk cap
            max_risk_per_trade_pct=0.02,  # 2% risk per trade
        )
        risk_engine = RiskEngine(risk_cfg)
        portfolio = Portfolio(cash=10000.0)

        cand1 = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=95.0,
            market_data_fresh=True,
            metadata={"atr": 1000.0},
        )
        cand2 = DecisionCandidate(
            symbol="ETH/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=3000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=85.0,
            market_data_fresh=True,
            metadata={"atr": 60.0},
        )
        cand3 = DecisionCandidate(
            symbol="SOL/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=150.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=75.0,
            market_data_fresh=True,
            metadata={"atr": 5.0},
        )

        plan = DecisionEngine.plan_decisions(
            [cand3, cand2, cand1],
            portfolio,
            risk_engine=risk_engine,
            starting_day_equity=10000.0,
            current_prices={"BTC/USDT": 50000.0, "ETH/USDT": 3000.0, "SOL/USDT": 150.0},
        )

        assert plan.total_count == 3
        # BTC (rank 1, score 95) gets full 2% risk allocation
        assert plan.decisions[0].candidate.symbol == "BTC/USDT"
        assert plan.decisions[0].approved is True

        # ETH (rank 2, score 85) is reduced to fit remaining 1% risk budget
        assert plan.decisions[1].candidate.symbol == "ETH/USDT"
        assert plan.decisions[1].approved is True
        assert "REDUCED_BY_PORTFOLIO_RISK_CAP" in plan.decisions[1].record.reasons

        # SOL (rank 3, score 75) is blocked as portfolio risk budget is fully exhausted (3% reached)
        assert plan.decisions[2].candidate.symbol == "SOL/USDT"
        assert plan.decisions[2].approved is False
        assert plan.decisions[2].record.outcome == DecisionOutcome.BLOCKED_RISK
        assert (
            RiskReason.BLOCK_MIN_NOTIONAL.value in plan.decisions[2].record.reasons
            or RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value in plan.decisions[2].record.reasons
        )

    def test_pre_existing_max_portfolio_risk_blocks_immediately(self):
        risk_cfg = RiskConfig(
            max_portfolio_risk_pct=0.03,
            max_risk_per_trade_pct=0.02,
        )
        risk_engine = RiskEngine(risk_cfg)
        portfolio = Portfolio(cash=10000.0)
        # Pre-seed active position with 4% risk (exceeding 3% cap)
        portfolio.active_positions["HELD/USDT"] = PositionRecord(
            symbol="HELD/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=60.0,  # 10 * 40 = $400 risk = 4% on $10k
        )

        cand = DecisionCandidate(
            symbol="NEW/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=90.0,
            market_data_fresh=True,
            metadata={"atr": 5.0},
        )

        plan = DecisionEngine.plan_decisions(
            [cand],
            portfolio,
            risk_engine=risk_engine,
            starting_day_equity=10000.0,
            current_prices={"HELD/USDT": 100.0, "NEW/USDT": 100.0},
        )

        assert plan.total_count == 1
        assert plan.decisions[0].approved is False
        assert plan.decisions[0].record.outcome == DecisionOutcome.BLOCKED_RISK
        assert RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value in plan.decisions[0].record.reasons





class TestFailClosedFreshnessGatingEndToEnd:
    """Audit fail-closed freshness gating across pipeline execution."""

    def test_stale_data_blocks_entry_allows_stop(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio.active_positions["HELD/USDT"] = PositionRecord(
            symbol="HELD/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=95.0,
        )

        # HELD price drops to 90 (SL triggered), STALE_ENTRY has entry signal
        df_held = _make_sample_df(live_close=90.0, confirmed_close=98.0)
        df_stale = _make_sample_df(long_entry=True, live_close=50.0, confirmed_close=50.0)

        data = {
            "STALE_ENTRY/USDT": df_stale,
            "HELD/USDT": df_held,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            risk_engine=RiskEngine(RiskConfig()),
            freshness_by_symbol={"STALE_ENTRY/USDT": False, "HELD/USDT": True},
        )

        # Only stop was executed; entry was blocked by freshness
        assert len(executed) == 1
        assert executed[0].symbol == "HELD/USDT"
        assert executed[0].reason == "STOP_LOSS"
        assert "STALE_ENTRY/USDT" not in executor.portfolio.active_positions


class TestRetryabilityAndPersistenceInvariants:
    """Audit retryable vs terminal outcomes and persistence advancing."""

    def test_skipped_capacity_remains_retryable(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        df1 = _make_sample_df(long_entry=True)
        df2 = _make_sample_df(long_entry=True)

        data = {"SYM1/USDT": df1, "SYM2/USDT": df2}
        scanner_scores = {"SYM1/USDT": 90.0, "SYM2/USDT": 80.0}

        executed = evaluate_and_trade_all(
            data,
            executor,
            scanner_scores=scanner_scores,
            freshness_by_symbol={"SYM1/USDT": True, "SYM2/USDT": True},
        )

        assert len(executed) == 1
        assert executed[0].symbol == "SYM1/USDT"
        # SYM1 was executed -> advanced in last_processed_ts
        assert "SYM1/USDT" in executor.last_processed_ts
        # SYM2 was skipped for capacity -> NOT in last_processed_ts (retryable)
        assert "SYM2/USDT" not in executor.last_processed_ts


class TestDecisionObservabilityAndPresentation:
    """Audit plan retention, console rendering, and UI dataframe generation."""

    def test_plan_observability_and_display(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_sample_df(long_entry=True)
        evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
        )

        plan = executor.last_decision_plan
        assert plan is not None
        assert isinstance(plan, DecisionPlan)
        assert plan.total_count == 1
        assert plan.approved_count == 1

        # DataFrame conversion
        df_pres = decision_plan_to_dataframe(plan)
        assert not df_pres.empty
        assert "Rank" in df_pres.columns
        assert df_pres.iloc[0]["Symbol"] == "BTC/USDT"
        assert df_pres.iloc[0]["Status"] == "EXECUTED"

        # Console printing
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            print_decision_plan_summary(plan)
        out = buf.getvalue()
        assert "BTC/USDT" in out
        assert "EXECUTED" in out
        assert "Total Evaluated: 1" in out
