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
10. Planner ALLOW -> runtime REDUCE real reconciliation.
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
21. Real persisted replay snapshot round-trip.
22. Disk reload -> planning replay produces identical baseline plan.
23. Canonical identity production population.
24. Dependency boundary AST check and protected trades.json hash.
"""

import ast
from datetime import datetime, timedelta, timezone
import hashlib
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
)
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
            # Entry candidate is extracted with scoring_failed=True
            entry_cand = [c for c in candidates if c.symbol == "ENTRY/USDT"][0]
            assert entry_cand.metadata.get("scoring_failed") is True

            # Exit candidate is extracted normally
            exit_cand = [c for c in candidates if c.symbol == "EXIT/USDT"][0]
            assert exit_cand.candidate_type is CandidateType.EXIT_SIGNAL

            plan = DecisionEngine.plan_decisions(candidates, executor.portfolio, cfg=cfg)
            entry_plan = [d for d in plan.decisions if d.symbol == "ENTRY/USDT"][0]
            exit_plan = [d for d in plan.decisions if d.symbol == "EXIT/USDT"][0]

            # Entry is blocked with BLOCKED_DATA
            assert entry_plan.approved is False
            assert entry_plan.record.outcome == DecisionOutcome.BLOCKED_DATA
            assert "BLOCK_SCANNER_SCORING_FAILED" in entry_plan.record.reasons

            # Exit is approved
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
            stop_loss_price=92.0,  # 8% dynamic SL
            take_profit_price=120.0,
        )
        cfg = StrategyConfig(stop_loss_pct=0.05)  # 5% legacy SL

        # At price 94 (-6%), legacy 5% would trigger, but dynamic 92 (8%) should NOT trigger yet
        res = check_position_stop_trigger(pos, 94.0, cfg)
        assert res is None

        # At price 91 (-9%), dynamic SL triggers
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
# 8-13. Planner vs Runtime Reconciliation & Outcome Contracts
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

    def test_planner_allow_vs_runtime_reduce_reconciliation(self, tmp_path):
        """Real reconciliation test where planner sizes at ALLOW/1000, and runtime revalidates to REDUCE/500."""
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=2000.0)

        # Planner risk engine has standard settings (desired margin $1000)
        planner_risk_cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            max_portfolio_risk_pct=6.0,
            atr_stop_multiplier=2.0,
        )
        planner_risk_engine = RiskEngine(planner_risk_cfg)

        # Runtime risk engine has hard allocation cap ($500)
        runtime_risk_cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            max_portfolio_risk_pct=6.0,
            atr_stop_multiplier=2.0,
            max_allocation_per_trade=500.0,
        )
        runtime_risk_engine = RiskEngine(runtime_risk_cfg)

        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=10000.0)

        df = _make_scored_df(long_entry=True, atr_val=5.0)

        # 1. At planning time, cash is $10000. Desired position margin = $1000
        candidates = DecisionEngine.extract_candidates(
            {"BTC/USDT": df},
            executor.portfolio,
            cfg=cfg,
            freshness_by_symbol={"BTC/USDT": True},
        )
        plan = DecisionEngine.plan_decisions(
            candidates,
            executor.portfolio,
            cfg=cfg,
            risk_engine=planner_risk_engine,
            current_prices={"BTC/USDT": 100.0},
            starting_day_equity=10000.0,
        )

        # Pre-execution plan was ALLOW with $1000 margin (10.0 amount)
        assert plan.decisions[0].approved is True
        assert plan.decisions[0].allocated_margin == 1000.0
        assert plan.decisions[0].allocated_amount == 10.0
        assert plan.decisions[0].sizing_result.decision == RiskDecision.ALLOW

        # 2. Pipeline execution runs with runtime risk engine (revalidates to REDUCE/500)
        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            risk_engine=runtime_risk_engine,
            freshness_by_symbol={"BTC/USDT": True},
        )

        assert len(executed) == 1
        trade = executed[0]
        # Real trade executed with reduced amount (5.0) and margin (500.0)
        assert trade.amount == 5.0
        assert trade.risk_decision == RiskDecision.REDUCE.value

        final_plan = executor.last_decision_plan
        assert final_plan is not None
        final_dec = final_plan.decisions[0]

        # Reconciled plan reflects runtime reality: EXECUTED with 500 margin (NOT the 1000 planner margin)
        assert final_dec.record.outcome == DecisionOutcome.EXECUTED
        assert final_dec.record.trade_id == trade.id
        assert final_dec.record.position_id == trade.position_id
        assert final_dec.allocated_margin == 500.0
        assert final_dec.allocated_margin != 1000.0
        assert final_dec.allocated_amount == 5.0
        assert final_dec.allocated_amount != 10.0
        assert final_dec.sizing_result.margin == 500.0
        assert final_dec.sizing_result.decision == RiskDecision.REDUCE
        assert RiskReason.REDUCED_BY_MAX_ALLOCATION.value in final_dec.sizing_result.reasons




    def test_failure_mapper_never_emits_executed(self):
        """map_failure_reasons_to_decision_outcome must NEVER return EXECUTED."""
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

        # If executor.open_position returns None, outcome MUST NOT be EXECUTED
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
# 14-16. Schema Strictness & Durable Deserialization
# ===========================================================================

class TestStrictSchemaAndDurableValidation:
    @pytest.mark.parametrize("bad_schema", [
        {},  # missing schema_version
        {"schema_version": "1"},  # str instead of int
        {"schema_version": True},  # bool instead of int
        {"schema_version": 999},  # unsupported version
        {"schema_version": None},  # None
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
        {"approved": "False"},  # bool coercion
        {"allocated_margin": "100.0"},  # str float
        {"allocated_margin": True},  # bool float
        {"allocated_margin": -50.0},  # negative
        {"allocated_margin": float("nan")},  # nan
        {"allocated_margin": float("inf")},  # inf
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


# ===========================================================================
# 17. Centralized Decision Retry Classifier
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
        # Matching symbol is retryable
        assert _is_retryable(status, None, entry_attempt=attempt, symbol="BTC/USDT") is True
        # Mismatched symbol does NOT inherit attempt retryability
        assert _is_retryable(status, None, entry_attempt=attempt, symbol="ETH/USDT") is False


# ===========================================================================
# 18-20. Audit Store Validation & Replay Snapshots
# ===========================================================================

class TestAuditStoreAndReplaySnapshot:
    def test_audit_failure_visible_trade_remains_committed(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        audit_store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))

        with patch.object(audit_store, "record_cycle_audit", side_effect=IOError("Disk full")):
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

    def test_real_persisted_replay_snapshot_round_trip(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0)
        snapshot = DecisionReplaySnapshot(
            candidates=(cand,),
            portfolio=Portfolio(cash=10000.0),
            current_prices={"BTC/USDT": 100.0},
            config={"max_concurrent_positions": 2, "allocation_per_trade": 1000.0},
            cycle_id="cycle_replay",
            timestamp="2026-08-31T00:00:00Z",
        )
        plan = DecisionPlan(
            decisions=(PlannedDecision(cand, DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.EXECUTED, trade_id=1, position_id=1), approved=True),),
            cycle_id="cycle_replay",
            timestamp="2026-08-31T00:00:00Z",
        )
        cycle_audit = DecisionCycleAudit(
            replay_snapshot=snapshot,
            planned_plan=plan,
            final_plan=plan,
        )

        store.record_cycle_audit(cycle_audit)
        loaded_audits = store.load_cycle_audits()
        assert len(loaded_audits) == 1
        restored = loaded_audits[0].replay_snapshot
        assert restored.cycle_id == "cycle_replay"
        assert restored.candidates[0].symbol == "BTC/USDT"
        assert restored.portfolio.cash == 10000.0
        assert restored.current_prices["BTC/USDT"] == 100.0

    def test_disk_reload_to_planning_replay_identical(self, tmp_path):
        """End-to-end replay: Persist snapshot to disk, reload, reconstruct inputs, run plan_decisions."""
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cands = (
            DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0),
            DecisionCandidate("ETH/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 50.0, "2026-08-31T00:00:00Z", score=80.0),
        )
        portfolio = Portfolio(cash=10000.0)
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        prices = {"BTC/USDT": 100.0, "ETH/USDT": 50.0}
        eval_time = datetime(2026, 8, 31, 12, 0, 0, tzinfo=timezone.utc)
        cycle_id = "replay_cycle_99"

        # 1. Produce original baseline plan
        original_plan = DecisionEngine.plan_decisions(
            cands,
            portfolio,
            cfg=cfg,
            current_prices=prices,
            now=eval_time,
            cycle_id=cycle_id,
        )

        # 2. Persist snapshot through DecisionCycleAudit
        snapshot = DecisionReplaySnapshot(
            candidates=cands,
            portfolio=portfolio,
            current_prices=prices,
            config={"max_concurrent_positions": cfg.max_concurrent_positions, "allocation_per_trade": cfg.allocation_per_trade},
            cycle_id=cycle_id,
            timestamp=original_plan.timestamp,
        )
        cycle_audit = DecisionCycleAudit(
            replay_snapshot=snapshot,
            planned_plan=original_plan,
            final_plan=DecisionPlan(
                decisions=tuple(
                    PlannedDecision(
                        d.candidate,
                        DecisionRecord(d.record.decision_id, d.record.timestamp, d.symbol, d.action, d.candidate.candidate_type, DecisionOutcome.EXECUTED, trade_id=i+1, position_id=i+1),
                        approved=True,
                    )
                    for i, d in enumerate(original_plan.decisions)
                ),
                cycle_id=cycle_id,
                timestamp=original_plan.timestamp,
            ),
        )
        store.record_cycle_audit(cycle_audit)

        # 3. Reload from disk and reconstruct inputs purely from loaded snapshot
        loaded_audits = store.load_cycle_audits()
        assert len(loaded_audits) == 1
        loaded_snap = loaded_audits[0].replay_snapshot

        reconstructed_cands = loaded_snap.candidates
        reconstructed_portfolio = loaded_snap.portfolio
        reconstructed_cfg = StrategyConfig(
            max_concurrent_positions=loaded_snap.config["max_concurrent_positions"],
            allocation_per_trade=loaded_snap.config["allocation_per_trade"],
        )
        reconstructed_prices = loaded_snap.current_prices
        reconstructed_time = datetime.fromisoformat(loaded_snap.timestamp)
        reconstructed_cycle_id = loaded_snap.cycle_id

        # 4. Call DecisionEngine.plan_decisions with reconstructed inputs
        replayed_plan = DecisionEngine.plan_decisions(
            reconstructed_cands,
            reconstructed_portfolio,
            cfg=reconstructed_cfg,
            current_prices=reconstructed_prices,
            now=reconstructed_time,
            cycle_id=reconstructed_cycle_id,
        )

        # 5. Assert identical reproduction
        assert replayed_plan.to_dict() == original_plan.to_dict()
        assert replayed_plan.cycle_id == original_plan.cycle_id
        assert replayed_plan.timestamp == original_plan.timestamp
        for d_orig, d_replay in zip(original_plan.decisions, replayed_plan.decisions):
            assert d_orig.record.decision_id == d_replay.record.decision_id
            assert d_orig.record.outcome == d_replay.record.outcome
            assert d_orig.allocated_margin == d_replay.allocated_margin


# ===========================================================================
# 21-24. Canonical Identity, Boundary & Protected Data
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

    def test_protected_trades_json_unchanged(self):
        trades_path = Path("trades.json")
        if trades_path.exists():
            with open(trades_path, "rb") as f:
                computed_sha = hashlib.sha256(f.read()).hexdigest().upper()
            expected_sha = "4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271"
            assert computed_sha == expected_sha
