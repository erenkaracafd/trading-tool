"""Unit and integration tests for DecisionAuditStore (Phase 2E Stabilization)."""

from datetime import datetime, timezone
import json
import pytest

from trade_tool.decision import (
    CandidateType,
    DecisionAuditError,
    DecisionAuditStore,
    DecisionCandidate,
    DecisionCycleAudit,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    DecisionReplaySnapshot,
    PlannedDecision,
)
from trade_tool.models import Portfolio


def _sample_plan(cycle_id: str = "cycle_100") -> DecisionPlan:
    cand = DecisionCandidate(
        symbol="BTC/USDT",
        candidate_type=CandidateType.ENTRY_LONG,
        action="OPEN_LONG",
        signal_price=50000.0,
        confirmed_ts="2026-08-31T12:00:00Z",
        score=95.0,
        sentiment_score=0.3,
        market_data_fresh=True,
    )
    rec = DecisionRecord(
        decision_id=f"{cycle_id}_01_BTC/USDT_OPEN_LONG",
        timestamp="2026-08-31T12:00:00Z",
        symbol="BTC/USDT",
        action="OPEN_LONG",
        candidate_type=CandidateType.ENTRY_LONG,
        outcome=DecisionOutcome.EXECUTED,
        reasons=("ALLOW",),
        trade_id=10,
        position_id=5,
    )
    dec = PlannedDecision(
        candidate=cand,
        record=rec,
        approved=True,
        allocated_margin=1000.0,
        allocated_amount=0.02,
        stop_loss_price=48000.0,
        take_profit_price=54000.0,
    )
    return DecisionPlan(
        decisions=(dec,),
        cycle_id=cycle_id,
        timestamp="2026-08-31T12:00:00Z",
    )


from trade_tool.config import StrategyConfig


def _sample_snapshot_and_plans(cycle_id: str = "cycle_1", ts: str = "2026-08-31T12:00:00+00:00"):
    cand = DecisionCandidate(
        symbol="BTC/USDT",
        candidate_type=CandidateType.ENTRY_LONG,
        action="OPEN_LONG",
        signal_price=50000.0,
        confirmed_ts=ts,
        score=95.0,
        sentiment_score=0.3,
        market_data_fresh=True,
    )
    cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
    portfolio = Portfolio(cash=10000.0)
    current_prices = {"BTC/USDT": 50000.0}
    snapshot = DecisionReplaySnapshot(
        candidates=(cand,),
        portfolio=portfolio,
        current_prices=current_prices,
        config=cfg.to_dict(),
        cycle_id=cycle_id,
        timestamp=ts,
    )
    planned_plan = snapshot.replay_plan()
    final_decisions = []
    for d in planned_plan.decisions:
        final_rec = DecisionRecord(
            decision_id=d.record.decision_id,
            timestamp=d.record.timestamp,
            symbol=d.record.symbol,
            action=d.record.action,
            candidate_type=d.record.candidate_type,
            outcome=DecisionOutcome.EXECUTED,
            reasons=d.record.reasons,
            trade_id=10,
            position_id=5,
        )
        final_decisions.append(
            PlannedDecision(
                candidate=d.candidate,
                record=final_rec,
                approved=True,
                allocated_margin=d.allocated_margin,
                allocated_amount=d.allocated_amount,
                stop_loss_price=d.stop_loss_price,
                take_profit_price=d.take_profit_price,
            )
        )
    final_plan = DecisionPlan(tuple(final_decisions), cycle_id=cycle_id, timestamp=planned_plan.timestamp)
    return snapshot, planned_plan, final_plan



class TestDecisionAuditStore:
    """Test durable decision plan audit persistence."""

    def test_empty_store_returns_empty_list(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))
        assert store.load_decision_plans() == []
        assert store.load_latest_decision_plan() is None
        assert store.load_cycle_audits() == []

    def test_record_and_reload_round_trip(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        plan1 = _sample_plan("cycle_1")
        plan2 = _sample_plan("cycle_2")

        store.record_decision_plan(plan1)
        store.record_decision_plan(plan2)

        plans = store.load_decision_plans()
        assert len(plans) == 2
        assert plans[0].cycle_id == "cycle_1"
        assert plans[1].cycle_id == "cycle_2"
        assert plans[0].decisions[0].record.trade_id == 10
        assert plans[0].decisions[0].record.position_id == 5

        latest = store.load_latest_decision_plan()
        assert latest is not None
        assert latest.cycle_id == "cycle_2"

    def test_record_cycle_audit_round_trip(self, tmp_path):
        audit_file = tmp_path / "cycle_audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("cycle_1")
        cycle_audit = DecisionCycleAudit(
            replay_snapshot=snapshot,
            planned_plan=planned_plan,
            final_plan=final_plan,
        )

        store.record_cycle_audit(cycle_audit)
        loaded = store.load_cycle_audits()
        assert len(loaded) == 1
        assert loaded[0].replay_snapshot.cycle_id == "cycle_1"
        assert loaded[0].planned_plan.decisions[0].record.outcome == DecisionOutcome.APPROVED
        assert loaded[0].final_plan.decisions[0].record.outcome == DecisionOutcome.EXECUTED


    def test_pre_execution_approved_plan_rejected_as_final_audit(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cand = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-31T12:00:00Z",
        )
        # Record has outcome APPROVED (pre-execution only)
        rec = DecisionRecord(
            decision_id="cycle_1_01_BTC/USDT_OPEN_LONG",
            timestamp="2026-08-31T12:00:00Z",
            symbol="BTC/USDT",
            action="OPEN_LONG",
            candidate_type=CandidateType.ENTRY_LONG,
            outcome=DecisionOutcome.APPROVED,
        )
        plan = DecisionPlan(
            decisions=(PlannedDecision(candidate=cand, record=rec, approved=True),),
            cycle_id="cycle_1",
            timestamp="2026-08-31T12:00:00Z",
        )

        with pytest.raises(DecisionAuditError, match="Outcome is still pre-execution APPROVED"):
            store.record_decision_plan(plan)

    def test_executed_without_trade_or_position_id_rejected(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))

        cand = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-31T12:00:00Z",
        )
        # Record is EXECUTED but missing trade_id
        rec = DecisionRecord(
            decision_id="cycle_1_01_BTC/USDT_OPEN_LONG",
            timestamp="2026-08-31T12:00:00Z",
            symbol="BTC/USDT",
            action="OPEN_LONG",
            candidate_type=CandidateType.ENTRY_LONG,
            outcome=DecisionOutcome.EXECUTED,
            trade_id=None,
            position_id=5,
        )
        plan = DecisionPlan(
            decisions=(PlannedDecision(candidate=cand, record=rec, approved=True),),
            cycle_id="cycle_1",
            timestamp="2026-08-31T12:00:00Z",
        )

        with pytest.raises(DecisionAuditError, match="Outcome is EXECUTED but trade_id"):
            store.record_decision_plan(plan)

    def test_corrupted_json_fails_closed(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        audit_file.write_text("CORRUPT_JSON_DATA\n", encoding="utf-8")

        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(ValueError, match="Corrupt JSON"):
            store.load_decision_plans()

    def test_malformed_record_fails_closed(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        audit_file.write_text(json.dumps(["not_a_dict"]) + "\n", encoding="utf-8")

        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(ValueError, match="Malformed record"):
            store.load_decision_plans()

    def test_invalid_decision_type_rejected(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(TypeError, match="Expected DecisionPlan"):
            store.record_decision_plan({"not": "a plan"})  # type: ignore

    def test_loaded_audit_rejects_final_approved(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, _ = _sample_snapshot_and_plans("c1")

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snapshot.to_dict(),
            "planned_plan": planned_plan.to_dict(),
            "final_plan": planned_plan.to_dict(),  # Contains final APPROVED
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Outcome is still pre-execution APPROVED"):
            store.load_cycle_audits()

    def test_loaded_audit_rejects_executed_missing_ids(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("c1")

        final_dict = final_plan.to_dict()
        final_dict["decisions"][0]["record"]["trade_id"] = None

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snapshot.to_dict(),
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_dict,
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Outcome is EXECUTED but trade_id"):
            store.load_cycle_audits()

    def test_loaded_audit_rejects_mismatched_cycle_id(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("cycle_AAA")

        final_dict = final_plan.to_dict()
        final_dict["cycle_id"] = "cycle_BBB"

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snapshot.to_dict(),
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_dict,
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Cycle ID mismatch"):
            store.load_cycle_audits()

    def test_loaded_audit_rejects_mismatched_timestamp(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("c1", ts="2026-08-31T12:00:00Z")

        final_dict = final_plan.to_dict()
        final_dict["timestamp"] = "2026-08-31T12:05:00Z"

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snapshot.to_dict(),
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_dict,
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Timestamp mismatch"):
            store.load_cycle_audits()

    def test_loaded_audit_rejects_mismatched_decision_identity(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("c1")

        final_dict = final_plan.to_dict()
        final_dict["decisions"][0]["record"]["decision_id"] = "mismatched_decision_id"

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snapshot.to_dict(),
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_dict,
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Decision ID mismatch"):
            store.load_cycle_audits()

    def test_loaded_audit_rejects_tampered_snapshot_that_does_not_reproduce_planned_plan(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("c1")

        snap_dict = snapshot.to_dict()
        # Tamper with snapshot candidate score so replay doesn't match planned_plan
        snap_dict["candidates"][0]["score"] = 1.0

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snap_dict,
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_plan.to_dict(),
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            store.load_cycle_audits()

    def test_load_decision_plans_validates_complete_cycle_audit(self, tmp_path):
        audit_file = tmp_path / "audit.jsonl"
        snapshot, planned_plan, final_plan = _sample_snapshot_and_plans("c1")

        snap_dict = snapshot.to_dict()
        # Tamper with snapshot candidate score so cycle validation fails
        snap_dict["candidates"][0]["score"] = 1.0

        bad_audit_dict = {
            "schema_version": 1,
            "replay_snapshot": snap_dict,
            "planned_plan": planned_plan.to_dict(),
            "final_plan": final_plan.to_dict(),
        }
        audit_file.write_text(json.dumps(bad_audit_dict) + "\n", encoding="utf-8")
        store = DecisionAuditStore(str(audit_file))
        # load_decision_plans must NOT bypass cycle validation
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            store.load_decision_plans()


    def test_fsync_failure_raises_decision_audit_error(self, tmp_path, monkeypatch):
        import os
        def mock_fsync(fd):
            raise OSError("Fsync disk write error")
        monkeypatch.setattr(os, "fsync", mock_fsync)

        audit_file = tmp_path / "audit.jsonl"
        store = DecisionAuditStore(str(audit_file))
        plan = _sample_plan("cycle_fsync_err")

        with pytest.raises(DecisionAuditError, match="Fsync disk write error"):
            store.record_decision_plan(plan)
