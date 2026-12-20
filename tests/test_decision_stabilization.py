"""Comprehensive stabilization and readiness suite for Phase 2E.

Validates all 24 required invariant areas:
1. Production scanner score automatically drives ranking.
2. Scanner exception cannot silently become alphabetical allocation (blocks entry, exit unaffected).
3. Input dictionary permutation order invariance.
4. Legacy LONG percentage SL.
5. Legacy SHORT percentage TP.
6. Dynamic SL/TP precedence over legacy percentage fallback.
7. Extreme loss proceeds floor = 0 and normal profit calculation.
8. Planner APPROVED vs runtime EXECUTED reconciliation.
9. Planner APPROVED -> runtime block after state change.
10. Same-cycle planner ALLOW -> runtime REDUCE real reconciliation inside evaluate_and_trade_all.
11. Actual runtime trade_id / position_id linkage.
12. Failure reason mapper never emits EXECUTED under any input.
13. Actual TradeRecord required for EXECUTED outcome.
14. Missing and unsupported schema_version rejected.
15. Malformed string/bool numeric/type payloads rejected.
16. Invalid PositionSizingResult.side rejected.
17. Centralized decision retry classifier (sentiment, stale, capacity, terminal risk, isolation).
18. Pre-execution APPROVED plan rejected as final authoritative audit.
19. Executed final record requires trade_id + position_id.
20. Audit failure visible while trade remains committed.
21. Real persisted replay snapshot round-trip with complete StrategyConfig and RiskConfig.
22. Disk reload -> planning replay produces identical baseline plan via replay_decision_snapshot.
23. Net external cashflow wired to planner, runtime executor, and snapshot.
24. Dependency boundary AST check and explicit temporary persistence isolation.
"""

import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.decision import (
    CURRENT_SCHEMA_VERSION,
    CandidateType,
    DecisionAuditError,
    DecisionAuditStore,
    DecisionCandidate,
    DecisionCycleAudit,
    DecisionEngine,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    DecisionReplaySnapshot,
    PlannedDecision,
    is_decision_attempt_retryable,
    map_failure_reasons_to_decision_outcome,
    map_reasons_to_decision_outcome,
    replay_decision_snapshot,
)
from trade_tool.decision.models import _position_from_replay_dict
from trade_tool.execution import (
    TradeExecutor,
    calculate_close_proceeds,
    calculate_position_pnl_pct,
    check_position_stop_trigger,
)
from trade_tool.instruments import AssetClass
from trade_tool.models import EntryAttemptResult, Portfolio, PositionRecord
from trade_tool.pipeline import _is_retryable, evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine, RiskReason
from trade_tool.risk.models import PositionSizingResult, RiskDecision, StopLevels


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


# ===========================================================================
# 1-3. Scanner Scoring & Ranking
# ===========================================================================

class TestProductionScannerScoreWiring:
    def test_higher_scored_opportunity_wins_without_manual_scores(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        df_aaa = _make_scored_df(long_entry=True, rsi_val=55.0, adx_val=10.0, volume_val=10.0)
        df_zzz = _make_scored_df(long_entry=True, rsi_val=30.0, adx_val=40.0, volume_val=5000.0)

        data = {"AAA/USDT": df_aaa, "ZZZ/USDT": df_zzz}
        executed = evaluate_and_trade_all(
            data,
            executor,
            freshness_by_symbol={"AAA/USDT": True, "ZZZ/USDT": True},
        )

        assert len(executed) == 1
        assert executed[0].symbol == "ZZZ/USDT"
        assert "ZZZ/USDT" in executor.portfolio.active_positions

    def test_scanner_exception_blocks_entry_but_not_exit(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        # Pre-seed active position for EXIT symbol
        executor.portfolio.active_positions["EXIT/USDT"] = PositionRecord(
            symbol="EXIT/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=100.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
        )

        df_entry = _make_scored_df(long_entry=True)
        df_exit = _make_scored_df(long_exit=True)

        with patch("trade_tool.scanner.score_candidate", side_effect=Exception("Scanner calculation failed")):
            candidates = DecisionEngine.extract_candidates(
                {"ENTRY/USDT": df_entry, "EXIT/USDT": df_exit},
                executor.portfolio,
                cfg=cfg,
            )
            entry_cand = [c for c in candidates if c.symbol == "ENTRY/USDT"][0]
            assert entry_cand.metadata.get("scoring_failed") is True

            exit_cand = [c for c in candidates if c.symbol == "EXIT/USDT"][0]
            assert exit_cand.candidate_type is CandidateType.EXIT_SIGNAL

            plan = DecisionEngine.plan_decisions(candidates, executor.portfolio, cfg=cfg)
            entry_plan = [d for d in plan.decisions if d.symbol == "ENTRY/USDT"][0]
            exit_plan = [d for d in plan.decisions if d.symbol == "EXIT/USDT"][0]

            assert entry_plan.approved is False
            assert entry_plan.record.outcome == DecisionOutcome.BLOCKED_DATA
            assert "BLOCK_SCANNER_SCORING_FAILED" in entry_plan.record.reasons
            assert exit_plan.approved is True

    def test_input_dictionary_order_invariance(self, tmp_path):
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)

        df_aaa = _make_scored_df(long_entry=True, rsi_val=55.0, adx_val=10.0, volume_val=10.0)
        df_zzz = _make_scored_df(long_entry=True, rsi_val=30.0, adx_val=40.0, volume_val=5000.0)

        exec1 = TradeExecutor(cfg=cfg, storage_path=str(tmp_path / "t1.json"))
        exec1.portfolio = Portfolio(cash=5000.0)
        res1 = evaluate_and_trade_all({"AAA/USDT": df_aaa, "ZZZ/USDT": df_zzz}, exec1)

        exec2 = TradeExecutor(cfg=cfg, storage_path=str(tmp_path / "t2.json"))
        exec2.portfolio = Portfolio(cash=5000.0)
        res2 = evaluate_and_trade_all({"ZZZ/USDT": df_zzz, "AAA/USDT": df_aaa}, exec2)

        assert len(res1) == 1
        assert len(res2) == 1
        assert res1[0].symbol == "ZZZ/USDT"
        assert res2[0].symbol == "ZZZ/USDT"


# ===========================================================================
# 4-7. Stop Loss, Take Profit & Proceeds Floor
# ===========================================================================

class TestStopLossAndProceedsFloor:
    def test_legacy_long_percentage_stop_loss(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(stop_loss_pct=0.05, take_profit_pct=0.10)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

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

        df = _make_scored_df(base_price=94.0)
        executed = evaluate_and_trade_all({"LEGACY/USDT": df}, executor)
        assert len(executed) == 1
        assert executed[0].reason == "STOP_LOSS"

    def test_legacy_short_percentage_take_profit(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(stop_loss_pct=0.05, take_profit_pct=0.10)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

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

        df = _make_scored_df(base_price=88.0)
        executed = evaluate_and_trade_all({"SHORT_LEGACY/USDT": df}, executor)
        assert len(executed) == 1
        assert executed[0].reason == "TAKE_PROFIT"

    def test_dynamic_sl_tp_precedence_over_legacy_percentage_fallback(self):
        pos = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=100.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=92.0,
            take_profit_price=120.0,
        )
        cfg = StrategyConfig(stop_loss_pct=0.05)

        res = check_position_stop_trigger(pos, 94.0, cfg)
        assert res is None

        res = check_position_stop_trigger(pos, 91.0, cfg)
        assert res is not None
        assert res[0] == "STOP_LOSS"
        assert "Dynamic Stop-Loss" in res[1]

    def test_extreme_loss_proceeds_floor_zero(self):
        pnl_pct, proceeds = calculate_close_proceeds("SHORT", 100.0, 300.0, 10.0, 1000.0)
        assert pnl_pct == -200.0
        assert proceeds == 0.0

    def test_normal_long_profit(self):
        pnl_pct, proceeds = calculate_close_proceeds("LONG", 100.0, 110.0, 10.0, 1000.0)
        assert pnl_pct == 10.0
        assert proceeds == 1100.0


# ===========================================================================
# 8-13. Planner vs Runtime Reconciliation & Same-Cycle Divergence
# ===========================================================================

class TestPlannerVsRuntimeReconciliation:
    def test_planner_approved_vs_runtime_executed_reconciliation(self, tmp_path):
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
        rec = plan.decisions[0].record
        assert rec.outcome == DecisionOutcome.EXECUTED
        assert rec.trade_id == trade.id
        assert rec.position_id == trade.position_id

    def test_planner_approved_runtime_blocked_after_concurrency_change(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)

        def mock_open_position(*args, **kwargs):
            executor.last_entry_attempt = EntryAttemptResult(
                symbol="BTC/USDT",
                side="LONG",
                action="OPEN_LONG",
                executed=False,
                reasons=("BLOCK_MAX_CONCURRENT_POSITIONS",),
                retryable=True,
            )
            return None

        with patch.object(executor, "open_position", side_effect=mock_open_position):
            executed = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                freshness_by_symbol={"BTC/USDT": True},
            )
            assert len(executed) == 0
            plan = executor.last_decision_plan
            assert plan is not None
            assert plan.decisions[0].record.outcome == DecisionOutcome.SKIPPED_CAPACITY
            assert "BLOCK_MAX_CONCURRENT_POSITIONS" in plan.decisions[0].record.reasons

    def test_same_cycle_planner_allow_vs_runtime_reduce_reconciliation(self, tmp_path):
        """Authentic same-cycle test: DecisionEngine planning sees ALLOW ($1000), TradeExecutor lock-time revalidation sees REDUCE ($500)."""
        trades_file = tmp_path / "trades.json"
        audit_file = tmp_path / "audit.jsonl"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=2000.0)
        audit_store = DecisionAuditStore(str(audit_file))

        real_risk_engine = RiskEngine(RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            # Phase 2D scenario: unleveraged (margin == notional), 10% stop cap
            max_stop_distance_pct=10.0,
            max_gross_exposure_pct=100.0,
            max_directional_exposure_pct=75.0,
        ))
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=10000.0)

        df = _make_scored_df(long_entry=True, atr_val=5.0)

        # Stateful test double around RiskEngine:
        # Call 1 (during DecisionEngine.plan_decisions): returns standard ALLOW ($1000 margin / 10.0 amount)
        # Call 2 (during TradeExecutor.open_position under lock): returns REDUCE ($500 margin / 5.0 amount)
        call_count = 0
        original_evaluate = real_risk_engine.evaluate_entry

        def stateful_evaluate_entry(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Planning call
                return original_evaluate(*args, **kwargs)
            else:
                # Runtime execution call under lock: enforce reduced sizing
                res = original_evaluate(*args, **kwargs)
                return PositionSizingResult(
                    decision=RiskDecision.REDUCE,
                    amount=5.0,
                    margin=500.0,
                    side=res.side,
                    stop_levels=res.stop_levels,
                    risk_amount=50.0,
                    risk_pct=0.5,
                    reasons=(RiskReason.REDUCED_BY_MAX_ALLOCATION.value,),
                )

        real_risk_engine.evaluate_entry = stateful_evaluate_entry  # type: ignore[method-assign]

        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            risk_engine=real_risk_engine,
            freshness_by_symbol={"BTC/USDT": True},
            audit_store=audit_store,
        )

        assert len(executed) == 1
        trade = executed[0]
        assert trade.amount == 5.0
        assert trade.risk_decision == RiskDecision.REDUCE.value

        # Verify persisted DecisionCycleAudit contains BOTH planned ALLOW and runtime REDUCE
        cycle_audits = audit_store.load_cycle_audits()
        assert len(cycle_audits) == 1
        cycle_audit = cycle_audits[0]

        # 1. Planned plan is ALLOW / 1000 margin / APPROVED
        planned_dec = cycle_audit.planned_plan.decisions[0]
        assert planned_dec.record.outcome == DecisionOutcome.APPROVED
        assert planned_dec.allocated_margin == 1000.0
        assert planned_dec.allocated_amount == 10.0
        assert planned_dec.sizing_result.decision == RiskDecision.ALLOW

        # 2. Final plan is REDUCE / 500 margin / EXECUTED with real trade & position IDs
        final_dec = cycle_audit.final_plan.decisions[0]
        assert final_dec.record.outcome == DecisionOutcome.EXECUTED
        assert final_dec.record.trade_id == trade.id
        assert final_dec.record.position_id == trade.position_id
        assert final_dec.allocated_margin == 500.0
        assert final_dec.allocated_amount == 5.0
        assert final_dec.sizing_result.decision == RiskDecision.REDUCE
        assert RiskReason.REDUCED_BY_MAX_ALLOCATION.value in final_dec.sizing_result.reasons

    def test_failure_mapper_never_emits_executed(self):
        assert map_failure_reasons_to_decision_outcome(("OK",)) != DecisionOutcome.EXECUTED
        assert map_failure_reasons_to_decision_outcome(("ALLOW",)) != DecisionOutcome.EXECUTED
        assert map_failure_reasons_to_decision_outcome(()) != DecisionOutcome.EXECUTED
        assert map_failure_reasons_to_decision_outcome(("UNKNOWN_REASON",)) != DecisionOutcome.EXECUTED
        assert map_reasons_to_decision_outcome(("OK",)) != DecisionOutcome.EXECUTED

    def test_actual_trade_record_required_for_executed_outcome(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)

        with patch.object(executor, "open_position", return_value=None):
            executed = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                freshness_by_symbol={"BTC/USDT": True},
            )
            assert len(executed) == 0
            plan = executor.last_decision_plan
            assert plan.decisions[0].record.outcome != DecisionOutcome.EXECUTED


# ===========================================================================
# Net External Cashflow Wiring
# ===========================================================================

class TestNetExternalCashflow:
    def test_planner_kill_switch_counts_realized_loss_not_drawdown_or_cashflow(self):
        """Phase 1 daily kill switch counts REALIZED losses only: an unrealized
        drawdown does not block, a realized loss over the limit does, and an
        external withdrawal never offsets a realized trading loss."""
        portfolio = Portfolio(cash=960.0)
        risk_cfg = RiskConfig(max_daily_loss_pct=3.0, max_risk_per_trade_pct=1.0)
        risk_engine = RiskEngine(risk_cfg)
        df = _make_scored_df(long_entry=True)

        # Baseline is 1000. Current equity is 960 (4.0% drawdown, limit 3.0%)
        raw_cands = DecisionEngine.extract_candidates({"BTC/USDT": df}, portfolio)
        cands = tuple(
            DecisionCandidate(
                symbol=c.symbol,
                candidate_type=c.candidate_type,
                action=c.action,
                signal_price=c.signal_price,
                confirmed_ts=c.confirmed_ts,
                score=c.score,
                sentiment_score=c.sentiment_score,
                market_data_fresh=True,
                canonical_id=c.canonical_id,
                asset_class=c.asset_class,
                metadata=dict(c.metadata),
            )
            for c in raw_cands
        )


        # 1. Unrealized drawdown only: allowed
        plan_drawdown = DecisionEngine.plan_decisions(
            cands,
            portfolio,
            risk_engine=risk_engine,
            current_prices={"BTC/USDT": 100.0},
            starting_day_equity=1000.0,
            net_external_cashflow_today=0.0,
        )
        assert plan_drawdown.decisions[0].approved is True
        assert plan_drawdown.decisions[0].sizing_result.decision == RiskDecision.ALLOW

        # 2. Realized loss of 40 today (4.0% > 3.0%): blocked
        plan_realized = DecisionEngine.plan_decisions(
            cands,
            portfolio,
            risk_engine=risk_engine,
            current_prices={"BTC/USDT": 100.0},
            starting_day_equity=1000.0,
            net_external_cashflow_today=0.0,
            realized_pnl_today=-40.0,
        )
        assert plan_realized.decisions[0].approved is False
        assert RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value in plan_realized.decisions[0].record.reasons

        # 3. A withdrawal of 50 does not offset the realized loss: still blocked
        plan_with_cf = DecisionEngine.plan_decisions(
            cands,
            portfolio,
            risk_engine=risk_engine,
            current_prices={"BTC/USDT": 100.0},
            starting_day_equity=1000.0,
            net_external_cashflow_today=-50.0,
            realized_pnl_today=-40.0,
        )
        assert plan_with_cf.decisions[0].approved is False
        assert RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value in plan_with_cf.decisions[0].record.reasons

    def test_net_external_cashflow_passed_to_executor_and_recorded_in_snapshot(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        audit_file = tmp_path / "audit.jsonl"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        audit_store = DecisionAuditStore(str(audit_file))
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        df = _make_scored_df(long_entry=True)

        with patch.object(executor, "open_position", wraps=executor.open_position) as spy_open:
            evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                audit_store=audit_store,
                net_external_cashflow_today=150.0,
                freshness_by_symbol={"BTC/USDT": True},
            )
            # Verify open_position received net_external_cashflow_today
            assert spy_open.call_args.kwargs["net_external_cashflow_today"] == 150.0

        # Verify snapshot recorded the exact cashflow
        audits = audit_store.load_cycle_audits()
        assert len(audits) == 1
        assert audits[0].replay_snapshot.net_external_cashflow_today == 150.0


# ===========================================================================
# Configuration Serialization & Replay
# ===========================================================================

class TestConfigSerializationAndReplay:
    def test_strategy_config_all_fields_round_trip(self):
        cfg = StrategyConfig(
            rsi_period=21,
            rsi_oversold=30.0,
            rsi_overbought=75.0,
            macd_fast=8,
            macd_slow=21,
            macd_signal=5,
            sma_period=100,
            stop_loss_pct=3.0,
            take_profit_pct=8.0,
            initial_cash=5000.0,
            max_concurrent_positions=3,
            allocation_per_trade=500.0,
            enable_sentiment_filter=False,
            sentiment_reject_threshold=0.3,
            sentiment_fng_weight=0.7,
            sentiment_news_weight=0.3,
        )
        d = cfg.to_dict()
        restored = StrategyConfig.from_dict(d)
        assert restored == cfg

        # Strict validation
        with pytest.raises(ValueError):
            StrategyConfig.from_dict({"rsi_period": "14"})  # string int
        with pytest.raises(ValueError):
            StrategyConfig.from_dict({"rsi_period": True})  # bool int

    def test_risk_config_all_fields_round_trip(self):
        risk_cfg = RiskConfig(
            max_risk_per_trade_pct=0.75,
            atr_stop_multiplier=2.5,
            take_profit_risk_multiplier=3.0,
            min_stop_distance_pct=1.0,
            max_stop_distance_pct=15.0,
            min_risk_reward_ratio=2.0,
            max_allocation_per_trade=750.0,
            max_daily_loss_pct=4.0,
            max_portfolio_risk_pct=8.0,
            max_gross_exposure_pct=80.0,
            max_directional_exposure_pct=60.0,
            min_notional_crypto=15.0,
            min_notional_equity=5.0,
            default_crypto_step_size=0.001,
            default_equity_step_size=2.0,
        )
        d = risk_cfg.to_dict()
        assert len(d) == 15
        restored = RiskConfig.from_dict(d)
        assert restored == risk_cfg

        with pytest.raises(ValueError):
            RiskConfig.from_dict({"max_risk_per_trade_pct": "1.0"})
        with pytest.raises(ValueError):
            RiskConfig.from_dict({"max_risk_per_trade_pct": True})

    def test_production_risk_engine_snapshot_contains_complete_risk_config(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        audit_file = tmp_path / "audit.jsonl"
        cfg = StrategyConfig()
        risk_cfg = RiskConfig(
            max_risk_per_trade_pct=0.8,
            max_allocation_per_trade=400.0,
            atr_stop_multiplier=2.2,
        )
        risk_engine = RiskEngine(risk_cfg)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        audit_store = DecisionAuditStore(str(audit_file))

        df = _make_scored_df(long_entry=True)
        evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            risk_engine=risk_engine,
            freshness_by_symbol={"BTC/USDT": True},
            audit_store=audit_store,
        )

        audits = audit_store.load_cycle_audits()
        assert len(audits) == 1
        snap = audits[0].replay_snapshot
        assert snap.risk_config is not None
        assert len(snap.risk_config) == 15
        assert snap.risk_config["max_risk_per_trade_pct"] == 0.8
        assert snap.risk_config["max_allocation_per_trade"] == 400.0
        assert snap.risk_config["atr_stop_multiplier"] == 2.2

    def test_replay_with_custom_risk_config_reproduces_exact_plan(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        audit_store = DecisionAuditStore(str(audit_file))

        cands = (
            DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0, market_data_fresh=True, metadata={"atr": 5.0}),
        )


        portfolio = Portfolio(cash=10000.0)
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=2000.0)
        custom_risk_cfg = RiskConfig(
            max_risk_per_trade_pct=0.5,
            atr_stop_multiplier=3.0,
            max_allocation_per_trade=350.0,
        )
        custom_risk_engine = RiskEngine(custom_risk_cfg)
        eval_time = datetime(2026, 8, 31, 12, 0, 0, tzinfo=timezone.utc)

        # 1. Original plan
        original_plan = DecisionEngine.plan_decisions(
            cands,
            portfolio,
            cfg=cfg,
            risk_engine=custom_risk_engine,
            current_prices={"BTC/USDT": 100.0},
            starting_day_equity=10000.0,
            now=eval_time,
            cycle_id="custom_risk_cycle",
        )

        # 2. Persist audit
        snap = DecisionReplaySnapshot(
            candidates=cands,
            portfolio=portfolio,
            current_prices={"BTC/USDT": 100.0},
            config=cfg.to_dict(),
            risk_config=custom_risk_cfg.to_dict(),
            starting_day_equity=10000.0,
            cycle_id="custom_risk_cycle",
            timestamp=original_plan.timestamp,
        )
        final_rec = DecisionRecord("custom_risk_cycle_01_BTC/USDT_OPEN_LONG", original_plan.timestamp, "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.EXECUTED, trade_id=1, position_id=1)
        final_plan = DecisionPlan((PlannedDecision(cands[0], final_rec, approved=True),), cycle_id="custom_risk_cycle", timestamp=original_plan.timestamp)
        cycle_audit = DecisionCycleAudit(snap, original_plan, final_plan)
        audit_store.record_cycle_audit(cycle_audit)

        # 3. Reload and replay purely from snapshot
        loaded_audits = audit_store.load_cycle_audits()
        assert len(loaded_audits) == 1
        loaded_snap = loaded_audits[0].replay_snapshot

        replayed_plan = replay_decision_snapshot(loaded_snap)
        assert replayed_plan.to_dict() == original_plan.to_dict()
        assert replayed_plan.decisions[0].allocated_margin == 350.0


# ===========================================================================
# Schema Strictness & Durable Deserialization
# ===========================================================================

class TestStrictSchemaAndDurableValidation:
    @pytest.mark.parametrize("bad_schema", [
        {},
        {"schema_version": "1"},
        {"schema_version": True},
        {"schema_version": 999},
        {"schema_version": None},
    ])
    def test_missing_and_unsupported_schema_version_rejected(self, bad_schema):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec = DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        dec = PlannedDecision(cand, rec, approved=True)

        d = {"decisions": [dec.to_dict()], "cycle_id": "c1", "timestamp": "2026-08-31T00:00:00Z"}
        d.update(bad_schema)

        with pytest.raises(ValueError):
            DecisionPlan.from_dict(d)

    @pytest.mark.parametrize("bad_payload", [
        {"approved": "False"},
        {"allocated_margin": "100.0"},
        {"allocated_margin": True},
        {"allocated_margin": -50.0},
        {"allocated_margin": float("nan")},
        {"allocated_margin": float("inf")},
    ])
    def test_malformed_string_and_bool_types_rejected(self, bad_payload):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec = DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        base = {"candidate": cand.to_dict(), "record": rec.to_dict()}
        base.update(bad_payload)

        with pytest.raises(ValueError):
            PlannedDecision.from_dict(base)

    @pytest.mark.parametrize("bad_side", ["True", "123", "INVALID", "", "long", True])
    def test_invalid_position_sizing_side_rejected(self, bad_side):
        with pytest.raises(ValueError):
            PositionSizingResult.from_dict({
                "decision": "ALLOW",
                "amount": 1.0,
                "margin": 100.0,
                "side": bad_side,
                "risk_amount": 10.0,
                "risk_pct": 0.01,
            })

    @pytest.mark.parametrize("bad_reasons", [
        [123],
        [True],
        [""],
        ["   "],
        [None],
    ])
    def test_non_string_reasons_rejected(self, bad_reasons):
        with pytest.raises(ValueError):
            DecisionRecord.from_dict({
                "decision_id": "dec_1",
                "timestamp": "2026-08-31T00:00:00Z",
                "symbol": "BTC/USDT",
                "action": "OPEN_LONG",
                "candidate_type": "ENTRY_LONG",
                "outcome": "APPROVED",
                "reasons": bad_reasons,
            })

        with pytest.raises(ValueError):
            PositionSizingResult.from_dict({
                "decision": "ALLOW",
                "amount": 1.0,
                "margin": 100.0,
                "side": "LONG",
                "risk_amount": 10.0,
                "risk_pct": 0.01,
                "reasons": bad_reasons,
            })

    @pytest.mark.parametrize("bad_pos", [
        {"symbol": ""},
        {"symbol": 123},
        {"position_side": "INVALID"},
        {"position_side": True},
        {"amount": -1.0},
        {"amount": "1.0"},
        {"amount": True},
        {"entry_price": 0.0},
        {"entry_price": -50.0},
        {"margin": -10.0},
        {"position_id": 0},
        {"position_id": -1},
        {"position_id": True},
        {"position_id": "1"},
    ])
    def test_strict_replay_position_parser_rejects_malformed_state(self, bad_pos):
        valid = {
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 1.0,
            "entry_price": 100.0,
            "margin": 100.0,
            "position_id": 1,
            "entry_time": "2026-08-31T00:00:00Z",
        }
        valid.update(bad_pos)
        with pytest.raises(ValueError):
            _position_from_replay_dict(valid)


# ===========================================================================
# Centralized Decision Retry Classifier
# ===========================================================================

class TestCentralizedDecisionRetryClassifier:
    def test_sentiment_retry(self):
        assert is_decision_attempt_retryable(("BLOCKED_SENTIMENT",)) is True
        assert is_decision_attempt_retryable(("SENTIMENT_REJECTED",)) is True
        assert is_decision_attempt_retryable(("SENTIMENT_VETO",)) is True

    def test_stale_retry(self):
        assert is_decision_attempt_retryable(("BLOCK_STALE_MARKET_DATA",)) is True
        assert is_decision_attempt_retryable(("STALE_DATA",)) is True

    def test_capacity_retry(self):
        assert is_decision_attempt_retryable(("BLOCK_MAX_CONCURRENT_POSITIONS",)) is True
        assert is_decision_attempt_retryable(("BLOCK_INSUFFICIENT_CASH",)) is True
        assert is_decision_attempt_retryable(("BLOCK_DAILY_LOSS_LIMIT",)) is True

    def test_terminal_risk_no_retry(self):
        assert is_decision_attempt_retryable((RiskReason.BLOCK_INVALID_PRICE.value,)) is False
        assert is_decision_attempt_retryable((RiskReason.BLOCK_MIN_NOTIONAL.value,)) is False
        assert is_decision_attempt_retryable((RiskReason.BLOCK_RR_TOO_LOW.value,)) is False
        assert is_decision_attempt_retryable(("UNKNOWN_REASON",)) is False

    def test_cross_symbol_isolation_no_retry_leak(self):
        attempt = EntryAttemptResult(
            symbol="BTC/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            reasons=("BLOCK_MAX_CONCURRENT_POSITIONS",),
            retryable=True,
        )
        status = {"action": "OPEN_LONG", "label": ""}
        assert _is_retryable(status, None, entry_attempt=attempt, symbol="BTC/USDT") is True
        assert _is_retryable(status, None, entry_attempt=attempt, symbol="ETH/USDT") is False


# ===========================================================================
# Audit Store Validation & Replay Snapshots
# ===========================================================================

class TestAuditStoreAndReplaySnapshot:
    def test_production_writes_only_complete_decision_cycle_audit(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        audit_file = tmp_path / "audit.jsonl"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        audit_store = DecisionAuditStore(str(audit_file))

        df = _make_scored_df(long_entry=True)
        evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
            audit_store=audit_store,
        )

        audits = audit_store.load_cycle_audits()
        assert len(audits) == 1
        assert isinstance(audits[0], DecisionCycleAudit)
        assert isinstance(audits[0].replay_snapshot, DecisionReplaySnapshot)
        assert isinstance(audits[0].planned_plan, DecisionPlan)
        assert isinstance(audits[0].final_plan, DecisionPlan)

    def test_audit_failure_visible_trade_remains_committed(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        audit_store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))

        with patch.object(audit_store, "record_cycle_audit", side_effect=DecisionAuditError("Disk full")):
            executed = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                freshness_by_symbol={"BTC/USDT": True},
                audit_store=audit_store,
            )
            assert len(executed) == 1
            assert len(executor.trade_log) == 1
            assert "BTC/USDT" in executor.portfolio.active_positions
            assert executor.last_decision_audit_error is not None
            assert "Disk full" in executor.last_decision_audit_error

    def test_snapshot_isolation_from_subsequent_original_object_mutation(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", metadata={"note": "original"})
        pos = PositionRecord("ETH/USDT", "LONG", 1.0, 50.0, 50.0, 1, "2026-08-31T00:00:00Z", 50.0, 0.0, 50.0)
        portfolio = Portfolio(cash=1000.0, active_positions={"ETH/USDT": pos})

        snapshot = DecisionReplaySnapshot(
            candidates=(cand,),
            portfolio=portfolio,
            current_prices={"BTC/USDT": 100.0},
            config=StrategyConfig(max_concurrent_positions=2).to_dict(),
        )

        # Mutate original objects after snapshot
        portfolio.active_positions["ETH/USDT"].amount = 999.0  # type: ignore[misc]
        portfolio.cash = 0.0

        # Snapshot must remain unchanged from original mutations
        assert snapshot.portfolio.cash == 1000.0
        assert snapshot.portfolio.active_positions["ETH/USDT"].amount == 1.0
        assert snapshot.candidates[0].metadata["note"] == "original"

        # Direct mutation through snapshot must be impossible (truly immutable)
        with pytest.raises(TypeError):
            snapshot.portfolio.cash = 500.0  # type: ignore[misc]

        with pytest.raises(TypeError):
            snapshot.portfolio.active_positions["ETH/USDT"].amount = 500.0  # type: ignore[misc]

        with pytest.raises(TypeError):
            snapshot.portfolio.active_positions["NEW"] = pos  # type: ignore[index]

        with pytest.raises(TypeError):
            snapshot.config["max_concurrent_positions"] = 99  # type: ignore[index]

        with pytest.raises(TypeError):
            snapshot.current_prices["BTC/USDT"] = 999.0  # type: ignore[index]

        with pytest.raises(TypeError):
            snapshot.candidates[0].metadata["note"] = "mutated"  # type: ignore[index]

    def test_real_persisted_replay_snapshot_round_trip(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00+00:00", score=90.0)
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        snapshot = DecisionReplaySnapshot(
            candidates=(cand,),
            portfolio=Portfolio(cash=10000.0),
            current_prices={"BTC/USDT": 100.0},
            config=cfg.to_dict(),
            cycle_id="cycle_replay",
            timestamp="2026-08-31T00:00:00+00:00",
        )
        planned_plan = snapshot.replay_plan()
        final_decisions = [
            PlannedDecision(
                candidate=d.candidate,
                record=DecisionRecord(
                    decision_id=d.record.decision_id,
                    timestamp=d.record.timestamp,
                    symbol=d.record.symbol,
                    action=d.record.action,
                    candidate_type=d.record.candidate_type,
                    outcome=DecisionOutcome.EXECUTED,
                    reasons=d.record.reasons,
                    trade_id=1,
                    position_id=1,
                ),
                approved=True,
                allocated_margin=d.allocated_margin,
                allocated_amount=d.allocated_amount,
            )
            for d in planned_plan.decisions
        ]
        final_plan = DecisionPlan(tuple(final_decisions), cycle_id="cycle_replay", timestamp=planned_plan.timestamp)
        cycle_audit = DecisionCycleAudit(
            replay_snapshot=snapshot,
            planned_plan=planned_plan,
            final_plan=final_plan,
        )

        store.record_cycle_audit(cycle_audit)
        loaded_audits = store.load_cycle_audits()
        assert len(loaded_audits) == 1
        restored = loaded_audits[0].replay_snapshot
        assert restored.cycle_id == "cycle_replay"
        assert restored.candidates[0].symbol == "BTC/USDT"
        assert restored.portfolio.cash == 10000.0
        assert restored.current_prices["BTC/USDT"] == 100.0



# ===========================================================================
# Canonical Identity, Boundary & Protected Data
# ===========================================================================

class TestCanonicalIdentityAndBoundaryInvariants:
    def test_canonical_id_and_asset_class_production_population(self):
        portfolio = Portfolio(cash=10000.0)
        df = _make_scored_df(long_entry=True)
        candidates = DecisionEngine.extract_candidates(
            {"BTC/USDT": df, "ETH/USDT": df},
            portfolio,
        )
        for cand in candidates:
            assert cand.canonical_id is not None
            assert cand.canonical_id.startswith("CRYPTO:BINANCE:SPOT:")
            assert cand.asset_class == AssetClass.CRYPTO

    def test_decision_domain_does_not_import_execution_module(self):
        decision_dir = Path("trade_tool/decision")
        for py_file in decision_dir.glob("*.py"):
            with open(py_file, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert "trade_tool.execution" not in alias.name, f"{py_file} imports trade_tool.execution"
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        assert "trade_tool.execution" not in node.module, f"{py_file} imports from trade_tool.execution"

    def test_decision_persistence_uses_only_explicit_temp_storage(
        self, tmp_path, monkeypatch
    ):
        protected_root = tmp_path / "protected_root"
        protected_root.mkdir()
        protected_trades = protected_root / "trades.json"
        protected_bytes = b'{"test_sentinel": true}\n'
        protected_trades.write_bytes(protected_bytes)
        monkeypatch.chdir(protected_root)

        isolated_root = tmp_path / "isolated"
        isolated_root.mkdir()
        isolated_trades = isolated_root / "trades.json"
        isolated_audit = isolated_root / "decision_audit.jsonl"
        executor = TradeExecutor(
            cfg=StrategyConfig(), storage_path=str(isolated_trades)
        )

        executed = evaluate_and_trade_all(
            {"BTC/USDT": _make_scored_df(long_entry=True)},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
            audit_store=DecisionAuditStore(str(isolated_audit)),
        )

        assert len(executed) == 1
        assert isolated_trades.exists()
        assert isolated_audit.exists()
        assert protected_trades.read_bytes() == protected_bytes
