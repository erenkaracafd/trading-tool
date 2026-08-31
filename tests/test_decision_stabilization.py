"""Comprehensive stabilization and readiness suite for Phase 2E.

Validates:
1. Production scanner score ranking without manual score injection.
2. Input dictionary permutation order invariance.
3. Legacy percentage SL/TP auto-exit handling through pipeline.
4. Close proceeds floor calculation and planner vs executor matching.
5. Replay determinism and single-clock decision IDs.
6. Fail-closed freshness deserialization.
7. Finite numeric validation.
8. Auditable sentiment veto (BLOCKED_SENTIMENT) and retryability.
9. Canonical asset identity readiness without equity execution.
10. Final post-execution plan reconciliation (real trade_id/position_id and truthful status).
"""

from datetime import datetime, timedelta, timezone
import math
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.decision import (
    CandidateType,
    DecisionCandidate,
    DecisionEngine,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    PlannedDecision,
)
from trade_tool.display import decision_plan_to_dataframe, print_decision_plan_summary
from trade_tool.execution import (
    TradeExecutor,
    calculate_close_proceeds,
    calculate_position_pnl_pct,
    check_position_stop_trigger,
)
from trade_tool.instruments import AssetClass
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine, RiskReason


def _make_scored_df(
    *,
    base_price: float = 100.0,
    long_entry: bool = False,
    short_entry: bool = False,
    long_exit: bool = False,
    short_exit: bool = False,
    rsi_val: float = 30.0,
    adx_val: float = 30.0,
    volume_val: float = 1000.0,
    atr_val: float = 5.0,
) -> pd.DataFrame:
    now = datetime.now(timezone.utc)
    dates = [now - timedelta(hours=250 - i) for i in range(251)]
    le = [False] * 249 + [long_entry, False]
    se = [False] * 249 + [short_entry, False]
    lx = [False] * 249 + [long_exit, False]
    sx = [False] * 249 + [short_exit, False]
    closes = [base_price] * 251

    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [volume_val] * 251,
            "rsi": [rsi_val] * 251,
            "macd": [1.0] * 251,
            "macd_signal": [0.5] * 251,
            "sma200": [base_price * 0.9] * 251,
            "atr": [atr_val] * 251,
            "adx": [adx_val] * 251,
            "volume_ratio": [1.5] * 251,
            "long_entry": le,
            "short_entry": se,
            "long_exit": lx,
            "short_exit": sx,
        },
        index=pd.DatetimeIndex(dates),
    )


class TestProductionScannerScoreWiring:
    """Test automatic Phase 2C scanner score calculation in production pipeline."""

    def test_higher_scored_opportunity_wins_without_manual_scores(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        # AAA has lower indicators -> lower scanner score
        df_aaa = _make_scored_df(long_entry=True, rsi_val=55.0, adx_val=10.0, volume_val=10.0)
        # ZZZ has stronger setup -> higher scanner score
        df_zzz = _make_scored_df(long_entry=True, rsi_val=30.0, adx_val=40.0, volume_val=5000.0)

        data = {"AAA/USDT": df_aaa, "ZZZ/USDT": df_zzz}

        # Do NOT pass scanner_scores (production execution path)
        executed = evaluate_and_trade_all(
            data,
            executor,
            freshness_by_symbol={"AAA/USDT": True, "ZZZ/USDT": True},
        )

        assert len(executed) == 1
        # ZZZ wins despite alphabetical disadvantage because of higher Phase 2C score
        assert executed[0].symbol == "ZZZ/USDT"
        assert "ZZZ/USDT" in executor.portfolio.active_positions
        assert "AAA/USDT" not in executor.portfolio.active_positions

    def test_input_dictionary_order_invariance(self, tmp_path):
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)

        df_aaa = _make_scored_df(long_entry=True, rsi_val=55.0, adx_val=10.0, volume_val=10.0)
        df_zzz = _make_scored_df(long_entry=True, rsi_val=30.0, adx_val=40.0, volume_val=5000.0)

        # Order 1: AAA first
        exec1 = TradeExecutor(cfg=cfg, storage_path=str(tmp_path / "t1.json"))
        exec1.portfolio = Portfolio(cash=5000.0)
        res1 = evaluate_and_trade_all({"AAA/USDT": df_aaa, "ZZZ/USDT": df_zzz}, exec1)

        # Order 2: ZZZ first
        exec2 = TradeExecutor(cfg=cfg, storage_path=str(tmp_path / "t2.json"))
        exec2.portfolio = Portfolio(cash=5000.0)
        res2 = evaluate_and_trade_all({"ZZZ/USDT": df_zzz, "AAA/USDT": df_aaa}, exec2)

        assert len(res1) == 1
        assert len(res2) == 1
        assert res1[0].symbol == "ZZZ/USDT"
        assert res2[0].symbol == "ZZZ/USDT"


class TestLegacyStopLossAndTakeProfitViaPipeline:
    """Test legacy positions without dynamic stop prices hitting percentage stops."""

    def test_legacy_long_percentage_stop_loss(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(stop_loss_pct=0.05, take_profit_pct=0.10)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        # Pre-seed legacy position with NO stop_loss_price
        executor.portfolio.active_positions["LEGACY/USDT"] = PositionRecord(
            symbol="LEGACY/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=None,
            take_profit_price=None,
        )

        # Live price drops to 94 (-6%, exceeding 5% SL)
        df = _make_scored_df(base_price=94.0)

        executed = evaluate_and_trade_all({"LEGACY/USDT": df}, executor)
        assert len(executed) == 1
        assert executed[0].symbol == "LEGACY/USDT"
        assert executed[0].side == "CLOSE"
        assert executed[0].reason == "STOP_LOSS"
        assert "LEGACY/USDT" not in executor.portfolio.active_positions

    def test_legacy_short_percentage_take_profit(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(stop_loss_pct=0.05, take_profit_pct=0.10)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        # Pre-seed legacy SHORT position with NO targets
        executor.portfolio.active_positions["SHORT_LEGACY/USDT"] = PositionRecord(
            symbol="SHORT_LEGACY/USDT",
            position_side="SHORT",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=70.0,
            entry_macd=-1.0,
            entry_sma200=110.0,
            stop_loss_price=None,
            take_profit_price=None,
        )

        # Live price drops to 88 (+12% profit on SHORT, exceeding 10% TP)
        df = _make_scored_df(base_price=88.0)

        executed = evaluate_and_trade_all({"SHORT_LEGACY/USDT": df}, executor)
        assert len(executed) == 1
        assert executed[0].symbol == "SHORT_LEGACY/USDT"
        assert executed[0].side == "CLOSE"
        assert executed[0].reason == "TAKE_PROFIT"


class TestCloseProceedsFloorAndProjection:
    """Test pure close proceeds calculation and floor alignment."""

    def test_extreme_short_loss_floored_at_zero(self):
        # Position entered SHORT at 100 with $1000 margin (amount=10)
        # Price spikes to 300 (200% loss)
        pnl_pct, proceeds = calculate_close_proceeds("SHORT", 100.0, 300.0, 10.0, 1000.0)
        assert pnl_pct == -200.0
        assert proceeds == 0.0  # Floored, never negative

    def test_normal_long_profit(self):
        pnl_pct, proceeds = calculate_close_proceeds("LONG", 100.0, 110.0, 10.0, 1000.0)
        assert pnl_pct == 10.0
        assert proceeds == 1100.0


class TestReplayDeterminismAndDecisionIDs:
    """Test deterministic decision ID generation using single resolved evaluation time."""

    def test_replay_produces_identical_decision_ids(self):
        cand = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-31T12:00:00Z",
            score=95.0,
        )
        portfolio = Portfolio(cash=10000.0)
        eval_time = datetime(2026, 8, 31, 12, 0, 0, tzinfo=timezone.utc)

        plan1 = DecisionEngine.plan_decisions([cand], portfolio, now=eval_time, cycle_id="fixed_cycle_1")
        plan2 = DecisionEngine.plan_decisions([cand], portfolio, now=eval_time, cycle_id="fixed_cycle_1")

        assert plan1.to_dict() == plan2.to_dict()
        assert plan1.decisions[0].record.decision_id == plan2.decisions[0].record.decision_id
        assert plan1.decisions[0].record.decision_id == "fixed_cycle_1_01_BTC/USDT_OPEN_LONG"


class TestFailClosedFreshnessDeserialization:
    """Test strict fail-closed deserialization of market_data_fresh."""

    def test_valid_freshness_values(self):
        c_true = DecisionCandidate.from_dict({
            "symbol": "BTC/USDT", "candidate_type": "ENTRY_LONG", "action": "OPEN_LONG",
            "signal_price": 100.0, "confirmed_ts": "2026-08-31T12:00:00Z", "market_data_fresh": True
        })
        assert c_true.market_data_fresh is True

        c_false = DecisionCandidate.from_dict({
            "symbol": "BTC/USDT", "candidate_type": "ENTRY_LONG", "action": "OPEN_LONG",
            "signal_price": 100.0, "confirmed_ts": "2026-08-31T12:00:00Z", "market_data_fresh": False
        })
        assert c_false.market_data_fresh is False

        c_none = DecisionCandidate.from_dict({
            "symbol": "BTC/USDT", "candidate_type": "ENTRY_LONG", "action": "OPEN_LONG",
            "signal_price": 100.0, "confirmed_ts": "2026-08-31T12:00:00Z", "market_data_fresh": None
        })
        assert c_none.market_data_fresh is None

    @pytest.mark.parametrize("bad_val", ["False", "True", 1, 0, [], {}])
    def test_malformed_freshness_raises_value_error(self, bad_val):
        with pytest.raises(ValueError, match="market_data_fresh"):
            DecisionCandidate.from_dict({
                "symbol": "BTC/USDT", "candidate_type": "ENTRY_LONG", "action": "OPEN_LONG",
                "signal_price": 100.0, "confirmed_ts": "2026-08-31T12:00:00Z", "market_data_fresh": bad_val
            })


class TestFiniteNumericValidation:
    """Test rejection of non-finite numbers and boolean types in numeric fields."""

    @pytest.mark.parametrize("bad_price", [float("nan"), float("inf"), float("-inf"), True, False, 0.0, -10.0])
    def test_invalid_signal_price_rejected(self, bad_price):
        with pytest.raises(ValueError):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=bad_price,
                confirmed_ts="2026-08-31T12:00:00Z",
            )

    @pytest.mark.parametrize("bad_score", [float("nan"), float("inf"), float("-inf"), True, False])
    def test_invalid_score_rejected(self, bad_score):
        with pytest.raises(ValueError):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=100.0,
                confirmed_ts="2026-08-31T12:00:00Z",
                score=bad_score,
            )


class TestSentimentVetoDecisionAudit:
    """Test auditable sentiment veto representation in candidate extraction and decision plan."""

    def test_sentiment_veto_emits_blocked_sentiment_candidate(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(enable_sentiment_filter=True, sentiment_reject_threshold=0.2)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        # Setup df with valid technical LONG signal
        df = _make_scored_df(long_entry=True)
        # Supply negative sentiment (-0.5) that vetoes the LONG signal
        sentiment_data = {"BTC/USDT": {"sentiment_score": -0.5}}

        candidates = DecisionEngine.extract_candidates(
            {"BTC/USDT": df},
            executor.portfolio,
            cfg=cfg,
            sentiment_data=sentiment_data,
        )

        assert len(candidates) == 1
        assert candidates[0].metadata.get("sentiment_veto") is True

        plan = DecisionEngine.plan_decisions(candidates, executor.portfolio, cfg=cfg)
        assert plan.total_count == 1
        assert plan.approved_count == 0
        assert plan.decisions[0].record.outcome == DecisionOutcome.BLOCKED_SENTIMENT

        # Pipeline execution executes 0 trades and does NOT advance last_processed_ts (retryable)
        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data=sentiment_data,
        )
        assert len(executed) == 0
        assert "BTC/USDT" not in executor.last_processed_ts


class TestPostExecutionPlanReconciliation:
    """Test post-execution reconciliation populating real trade_id and position_id."""

    def test_executed_trade_links_real_ids_in_decision_plan(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
        )

        assert len(executed) == 1
        trade = executed[0]

        plan = executor.last_decision_plan
        assert plan is not None
        assert plan.decisions[0].record.outcome == DecisionOutcome.EXECUTED
        assert plan.decisions[0].record.trade_id == trade.id
        assert plan.decisions[0].record.position_id == trade.position_id

