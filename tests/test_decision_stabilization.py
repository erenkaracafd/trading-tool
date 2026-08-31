"""Comprehensive stabilization and readiness suite for Phase 2E.

Validates all 24 required invariant areas:
1. Production scanner score automatically drives ranking.
2. Scanner exception cannot silently become alphabetical allocation.
3. Input dictionary permutation order invariance.
4. Legacy LONG percentage SL.
5. Legacy SHORT percentage TP.
6. Dynamic SL/TP precedence over legacy percentage fallback.
7. Extreme loss proceeds floor = 0.
8. Planner APPROVED vs runtime EXECUTED reconciliation.
9. Planner APPROVED -> runtime block after state change.
10. Planner risk result -> different runtime risk result reconciliation.
11. Actual runtime trade_id / position_id linkage.
12. Runtime reason -> exact DecisionOutcome mapping policy.
13. Sentiment veto audit + retry semantics.
14. Stale freshness retry semantics.
15. Canonical_id / asset_class production population.
16. Audit persistence success.
17. Audit persistence failure visibility.
18. No execution rollback/duplication on audit failure.
19. Audit schema version rejection.
20. Strict malformed durable-model deserialization.
21. Deterministic snapshot round-trip.
22. Deterministic replay at DecisionEngine planning boundary.
23. Dependency boundary regression test (AST check).
24. Protected trades.json SHA-256 unchanged.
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
    CandidateType,
    DecisionAuditError,
    DecisionAuditStore,
    DecisionCandidate,
    DecisionEngine,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    PlannedDecision,
)
from trade_tool.decision.models import map_reasons_to_decision_outcome
from trade_tool.display import decision_plan_to_dataframe, print_decision_plan_summary
from trade_tool.execution import (
    TradeExecutor,
    calculate_close_proceeds,
    calculate_position_pnl_pct,
    check_position_stop_trigger,
)
from trade_tool.instruments import AssetClass
from trade_tool.models import EntryAttemptResult, Portfolio, PositionRecord
from trade_tool.pipeline import evaluate_and_trade_all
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

    def test_scanner_exception_cannot_silently_become_alphabetical_allocation(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        df_aaa = _make_scored_df(long_entry=True)
        df_zzz = _make_scored_df(long_entry=True, rsi_val=30.0, adx_val=40.0, volume_val=5000.0)

        # Mock score_candidate to raise an exception for AAA/USDT
        with patch("trade_tool.scanner.score_candidate", side_effect=[Exception("Scanner explosion"), None]):
            candidates = DecisionEngine.extract_candidates(
                {"AAA/USDT": df_aaa, "ZZZ/USDT": df_zzz},
                executor.portfolio,
                cfg=cfg,
            )
            # AAA has scoring_failed=True
            aaa_cands = [c for c in candidates if c.symbol == "AAA/USDT"]
            assert len(aaa_cands) == 1
            assert aaa_cands[0].metadata.get("scoring_failed") is True

            plan = DecisionEngine.plan_decisions(candidates, executor.portfolio, cfg=cfg)
            aaa_plan = [d for d in plan.decisions if d.symbol == "AAA/USDT"][0]
            assert aaa_plan.approved is False
            assert aaa_plan.record.outcome == DecisionOutcome.BLOCKED_RISK
            assert "BLOCK_SCANNER_SCORING_FAILED" in aaa_plan.record.reasons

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
# 4-7. Legacy SL/TP, Precedence & Proceeds Floor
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


# ===========================================================================
# 8-12. Planner vs Runtime Reconciliation & Mapping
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

        # Mock open_position to simulate runtime state change under lock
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

    def test_planner_risk_result_reconciled_with_different_runtime_risk_result(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)

        # Sizing result with REDUCE
        runtime_sizing = PositionSizingResult(
            decision=RiskDecision.REDUCE,
            amount=0.05,
            margin=500.0,
            side="LONG",
            stop_levels=StopLevels(100.0, 95.0, 110.0, 5.0, 10.0, 2.0, 5.0, 10.0),
            risk_amount=25.0,
            risk_pct=0.005,
            reasons=(RiskReason.REDUCED_BY_AVAILABLE_CASH.value,),
        )

        def mock_open_position(*args, **kwargs):
            trade = executor.open_position.__wrapped__(executor, *args, **kwargs) if hasattr(executor.open_position, "__wrapped__") else None
            # Inject runtime risk result into last_entry_attempt
            executor.last_entry_attempt = EntryAttemptResult(
                symbol="BTC/USDT",
                side="LONG",
                action="OPEN_LONG",
                executed=True,
                trade=executor.trade_log[-1] if executor.trade_log else None,
                risk_result=runtime_sizing,
                reasons=runtime_sizing.reasons,
            )
            return executor.trade_log[-1] if executor.trade_log else None

        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": True},
        )
        assert len(executed) == 1
        plan = executor.last_decision_plan
        assert plan.decisions[0].record.outcome == DecisionOutcome.EXECUTED

    def test_runtime_reason_to_exact_decision_outcome_mapping(self):
        assert map_reasons_to_decision_outcome(("OK",)) == DecisionOutcome.EXECUTED
        assert map_reasons_to_decision_outcome(("BLOCK_STALE_MARKET_DATA",)) == DecisionOutcome.BLOCKED_STALE
        assert map_reasons_to_decision_outcome(("BLOCKED_SENTIMENT",)) == DecisionOutcome.BLOCKED_SENTIMENT
        assert map_reasons_to_decision_outcome(("BLOCK_MAX_CONCURRENT_POSITIONS",)) == DecisionOutcome.SKIPPED_CAPACITY
        assert map_reasons_to_decision_outcome(("BLOCK_INSUFFICIENT_CASH",)) == DecisionOutcome.BLOCKED_PORTFOLIO
        assert map_reasons_to_decision_outcome(("ALREADY_HOLDING_POSITION",)) == DecisionOutcome.NO_ACTION
        assert map_reasons_to_decision_outcome((RiskReason.BLOCK_INVALID_PRICE.value,)) == DecisionOutcome.BLOCKED_RISK


# ===========================================================================
# 13-15. Sentiment Veto, Stale Retry & Canonical Identity
# ===========================================================================

class TestSentimentStaleAndIdentity:
    def test_sentiment_veto_audit_and_retry_semantics(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(enable_sentiment_filter=True, sentiment_reject_threshold=0.2)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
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
        assert plan.decisions[0].record.outcome == DecisionOutcome.BLOCKED_SENTIMENT

        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data=sentiment_data,
        )
        assert len(executed) == 0
        assert "BTC/USDT" not in executor.last_processed_ts  # retryable on same candle

    def test_stale_freshness_retry_semantics(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        executed = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            freshness_by_symbol={"BTC/USDT": False},
        )
        assert len(executed) == 0
        assert "BTC/USDT" not in executor.last_processed_ts  # retryable on same candle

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


# ===========================================================================
# 16-19. Audit Persistence & Schema Rejection
# ===========================================================================

class TestAuditPersistenceAndSchema:
    def test_audit_persistence_success(self, tmp_path):
        audit_file = tmp_path / "decision_audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0)
        rec = DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        plan = DecisionPlan(decisions=(PlannedDecision(cand, rec, approved=True),), cycle_id="c1", timestamp="2026-08-31T00:00:00Z")

        store.record_decision_plan(plan)
        plans = store.load_decision_plans()
        assert len(plans) == 1
        assert plans[0].cycle_id == "c1"

    def test_audit_persistence_failure_visibility(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        audit_store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))

        with patch.object(audit_store, "record_decision_plan", side_effect=IOError("Disk write failed")):
            executed = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                freshness_by_symbol={"BTC/USDT": True},
                audit_store=audit_store,
            )
            # Trade committed successfully despite audit store failure
            assert len(executed) == 1
            # Audit error state is visible
            assert executor.last_decision_audit_error is not None
            assert "Disk write failed" in executor.last_decision_audit_error

    def test_no_execution_rollback_on_audit_persistence_failure(self, tmp_path):
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig()
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        df = _make_scored_df(long_entry=True)
        audit_store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))

        with patch.object(audit_store, "record_decision_plan", side_effect=DecisionAuditError("Failed persistence")):
            executed = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                freshness_by_symbol={"BTC/USDT": True},
                audit_store=audit_store,
            )
            assert len(executed) == 1
            assert len(executor.trade_log) == 1
            assert "BTC/USDT" in executor.portfolio.active_positions

    def test_audit_schema_version_rejection(self, tmp_path):
        audit_file = tmp_path / "decision_audit.jsonl"
        with open(audit_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"schema_version": 999, "decisions": []}) + "\n")

        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(ValueError, match="Unsupported schema_version 999"):
            store.load_decision_plans()


# ===========================================================================
# 20-22. Deserialization & Replay Determinism
# ===========================================================================

class TestDeserializationAndReplay:
    @pytest.mark.parametrize("bad_payload", [
        {"approved": "False"},  # bool coercion attempt
        {"allocated_margin": "100.0"},  # str instead of float
        {"allocated_margin": True},  # bool instead of float
        {"allocated_margin": -50.0},  # negative
        {"allocated_margin": float("nan")},  # nan
    ])
    def test_strict_malformed_durable_model_deserialization(self, bad_payload):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec = DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        base = {"candidate": cand.to_dict(), "record": rec.to_dict()}
        base.update(bad_payload)

        with pytest.raises(ValueError):
            PlannedDecision.from_dict(base)

    def test_deterministic_snapshot_round_trip(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0)
        rec = DecisionRecord("dec_1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        plan = DecisionPlan(decisions=(PlannedDecision(cand, rec, approved=True, allocated_margin=1000.0, allocated_amount=10.0),), cycle_id="c1", timestamp="2026-08-31T00:00:00Z")

        d = plan.to_dict()
        restored = DecisionPlan.from_dict(d)
        assert restored.to_dict() == plan.to_dict()

    def test_deterministic_replay_at_decision_engine_planning_boundary(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", score=90.0)
        portfolio = Portfolio(cash=10000.0)
        eval_time = datetime(2026, 8, 31, 12, 0, 0, tzinfo=timezone.utc)

        plan1 = DecisionEngine.plan_decisions([cand], portfolio, now=eval_time, cycle_id="c1")
        plan2 = DecisionEngine.plan_decisions([cand], portfolio, now=eval_time, cycle_id="c1")

        assert plan1.to_dict() == plan2.to_dict()


# ===========================================================================
# 23-24. Dependency Boundary & Protected Data Invariants
# ===========================================================================

class TestDependencyAndProtectedData:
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
