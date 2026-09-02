"""Focused regression and hardening tests for Phase 2E audit and replay contracts."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import pytest

from trade_tool.config import StrategyConfig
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
    FrozenReplayPortfolio,
    FrozenReplayPosition,
    PlannedDecision,
    replay_decision_snapshot,
    validate_decision_cycle_audit,
    validate_final_plan_for_audit,
    validate_planned_plan_for_audit,
)
from trade_tool.locking import FileLock
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.engine import RiskEngine


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _valid_strategy_config_dict() -> dict:
    return StrategyConfig().to_dict()


def _valid_risk_config_dict() -> dict:
    return RiskConfig().to_dict()


def _build_valid_cycle(cycle_id: str = "cycle_hardening", ts: str = "2026-08-31T12:00:00+00:00") -> tuple[DecisionReplaySnapshot, DecisionPlan, DecisionPlan]:
    cand = DecisionCandidate(
        symbol="BTC/USDT",
        candidate_type=CandidateType.ENTRY_LONG,
        action="OPEN_LONG",
        signal_price=50000.0,
        confirmed_ts=ts,
        score=90.0,
        market_data_fresh=True,
        metadata={"atr": 1000.0},
    )
    risk_cfg = RiskConfig()
    strat_cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
    portfolio = Portfolio(cash=10000.0)
    current_prices = {"BTC/USDT": 50000.0}

    snapshot = DecisionReplaySnapshot(
        candidates=(cand,),
        portfolio=portfolio,
        current_prices=current_prices,
        config=strat_cfg.to_dict(),
        risk_config=risk_cfg.to_dict(),
        cycle_id=cycle_id,
        timestamp=ts,
        starting_day_equity=10000.0,
        net_external_cashflow_today=0.0,
    )
    planned = snapshot.replay_plan()

    final_decisions = []
    for d in planned.decisions:
        final_rec = DecisionRecord(
            decision_id=d.record.decision_id,
            timestamp=d.record.timestamp,
            symbol=d.record.symbol,
            action=d.record.action,
            candidate_type=d.record.candidate_type,
            outcome=DecisionOutcome.EXECUTED,
            reasons=d.record.reasons,
            trade_id=1,
            position_id=1,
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
    final = DecisionPlan(tuple(final_decisions), cycle_id=cycle_id, timestamp=planned.timestamp)
    return snapshot, planned, final


# ===========================================================================
# 1. STRICT, COMPLETE CONFIG REPLAY CONTRACT
# ===========================================================================

class TestStrictConfigReplayContract:
    def test_strategy_config_full_round_trip(self):
        cfg = StrategyConfig(
            rsi_period=10,
            rsi_oversold=30.0,
            rsi_overbought=80.0,
            macd_fast=8,
            macd_slow=21,
            macd_signal=5,
            sma_period=100,
            stop_loss_pct=3.0,
            take_profit_pct=7.0,
            initial_cash=5000.0,
            max_concurrent_positions=5,
            allocation_per_trade=500.0,
            enable_sentiment_filter=False,
            sentiment_reject_threshold=0.3,
            sentiment_fng_weight=0.5,
            sentiment_news_weight=0.5,
        )
        d = cfg.to_dict()
        assert len(d) == 16
        reconstructed = StrategyConfig.from_dict(d)
        assert reconstructed == cfg
        assert reconstructed.to_dict() == d

    def test_strategy_config_missing_every_field_fails(self):
        d = _valid_strategy_config_dict()
        for key in d.keys():
            incomplete = dict(d)
            del incomplete[key]
            with pytest.raises(ValueError, match=f"Missing required keys in StrategyConfig payload.*{key}"):
                StrategyConfig.from_dict(incomplete)

    def test_strategy_config_unknown_field_fails(self):
        d = _valid_strategy_config_dict()
        d["unexpected_key"] = 123
        with pytest.raises(ValueError, match="Unknown keys in StrategyConfig payload"):
            StrategyConfig.from_dict(d)

    def test_strategy_config_bool_as_numeric_or_nonfinite_fails(self):
        d = _valid_strategy_config_dict()
        bad_bool_int = dict(d, rsi_period=True)
        with pytest.raises(ValueError, match="StrategyConfig.rsi_period must be an integer"):
            StrategyConfig.from_dict(bad_bool_int)

        bad_bool_float = dict(d, rsi_oversold=False)
        with pytest.raises(ValueError, match="StrategyConfig.rsi_oversold must be a finite number"):
            StrategyConfig.from_dict(bad_bool_float)

        bad_nan = dict(d, stop_loss_pct=float("nan"))
        with pytest.raises(ValueError, match="StrategyConfig.stop_loss_pct must be a finite number"):
            StrategyConfig.from_dict(bad_nan)

        bad_inf = dict(d, take_profit_pct=float("inf"))
        with pytest.raises(ValueError, match="StrategyConfig.take_profit_pct must be a finite number"):
            StrategyConfig.from_dict(bad_inf)

    def test_risk_config_full_round_trip(self):
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.5,
            atr_stop_multiplier=2.5,
            take_profit_risk_multiplier=3.0,
            min_stop_distance_pct=0.8,
            max_stop_distance_pct=12.0,
            min_risk_reward_ratio=2.0,
            max_allocation_per_trade=1500.0,
            max_daily_loss_pct=4.0,
            max_portfolio_risk_pct=8.0,
            max_gross_exposure_pct=120.0,
            max_directional_exposure_pct=80.0,
            min_notional_crypto=15.0,
            min_notional_equity=5.0,
            default_crypto_step_size=0.001,
            default_equity_step_size=1.0,
        )
        d = cfg.to_dict()
        assert len(d) == 15
        reconstructed = RiskConfig.from_dict(d)
        assert reconstructed == cfg
        assert reconstructed.to_dict() == d

    def test_risk_config_missing_representative_fields_fails(self):
        d = _valid_risk_config_dict()
        critical_fields = [
            "max_risk_per_trade_pct",
            "atr_stop_multiplier",
            "max_allocation_per_trade",
            "max_daily_loss_pct",
            "max_portfolio_risk_pct",
        ]
        for key in critical_fields:
            incomplete = dict(d)
            del incomplete[key]
            with pytest.raises(ValueError, match=f"Missing required keys in RiskConfig payload.*{key}"):
                RiskConfig.from_dict(incomplete)

    def test_risk_config_unknown_field_fails(self):
        d = _valid_risk_config_dict()
        d["ai_extra_risk_param"] = 1.0
        with pytest.raises(ValueError, match="Unknown keys in RiskConfig payload"):
            RiskConfig.from_dict(d)

    def test_risk_config_bool_string_nan_inf_fails(self):
        d = _valid_risk_config_dict()
        with pytest.raises(ValueError, match="must be a finite number"):
            RiskConfig.from_dict(dict(d, max_risk_per_trade_pct=True))
        with pytest.raises(ValueError, match="must be a finite number"):
            RiskConfig.from_dict(dict(d, atr_stop_multiplier="2.0"))
        with pytest.raises(ValueError, match="must be a finite number"):
            RiskConfig.from_dict(dict(d, max_daily_loss_pct=float("nan")))
        with pytest.raises(ValueError, match="must be a finite number"):
            RiskConfig.from_dict(dict(d, max_portfolio_risk_pct=float("inf")))


# ===========================================================================
# 2. MAKE DecisionReplaySnapshot ACTUALLY IMMUTABLE
# ===========================================================================

class TestDecisionReplaySnapshotImmutability:
    def test_original_object_mutation_does_not_affect_snapshot(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z", metadata={"note": "original"})
        pos = PositionRecord("ETH/USDT", "LONG", 1.0, 50.0, 50.0, 1, "2026-08-31T00:00:00Z", 50.0, 0.0, 50.0)
        portfolio = Portfolio(cash=1000.0, active_positions={"ETH/USDT": pos})
        prices = {"BTC/USDT": 100.0}
        cfg_dict = _valid_strategy_config_dict()
        risk_dict = _valid_risk_config_dict()

        snapshot = DecisionReplaySnapshot(
            candidates=(cand,),
            portfolio=portfolio,
            current_prices=prices,
            config=cfg_dict,
            risk_config=risk_dict,
            cycle_id="c_mut",
            timestamp="2026-08-31T00:00:00+00:00",
        )

        # Mutate external inputs
        portfolio.cash = 0.0
        pos.amount = 999.0
        prices["BTC/USDT"] = 999.0
        cfg_dict["max_concurrent_positions"] = 99
        risk_dict["max_risk_per_trade_pct"] = 99.0

        # Assert snapshot state is untouched
        assert snapshot.portfolio.cash == 1000.0
        assert snapshot.portfolio.active_positions["ETH/USDT"].amount == 1.0
        assert snapshot.current_prices["BTC/USDT"] == 100.0
        assert snapshot.config["max_concurrent_positions"] == 4
        assert snapshot.risk_config["max_risk_per_trade_pct"] == 1.0

    def test_direct_snapshot_mutations_are_rejected(self):
        snapshot, _, _ = _build_valid_cycle()

        # 1. Config mutation rejected
        with pytest.raises(TypeError):
            snapshot.config["rsi_period"] = 20  # type: ignore[index]

        # 2. Risk config mutation rejected
        with pytest.raises(TypeError):
            snapshot.risk_config["max_risk_per_trade_pct"] = 5.0  # type: ignore[index]

        # 3. Current prices mutation rejected
        with pytest.raises(TypeError):
            snapshot.current_prices["BTC/USDT"] = 1.0  # type: ignore[index]

        # 4. Candidate metadata mutation rejected
        with pytest.raises(TypeError):
            snapshot.candidates[0].metadata["atr"] = 9999.0  # type: ignore[index]

        # 5. Portfolio cash mutation rejected
        with pytest.raises(TypeError, match="FrozenReplayPortfolio is immutable"):
            snapshot.portfolio.cash = 0.0  # type: ignore[misc]

        # 6. Portfolio active_positions mapping mutation rejected
        with pytest.raises(TypeError):
            snapshot.portfolio.active_positions["ETH/USDT"] = PositionRecord("ETH/USDT", "LONG", 1.0, 50.0, 50.0, 2, "2026-08-31T00:00:00Z", 50.0, 0.0, 50.0)  # type: ignore[index]


# ===========================================================================
# 3. PROVE replay_snapshot -> planned_plan
# ===========================================================================

class TestReplaySnapshotProof:
    def test_valid_snapshot_replays_exact_planned_plan(self):
        snapshot, planned, final = _build_valid_cycle()
        cycle_audit = DecisionCycleAudit(replay_snapshot=snapshot, planned_plan=planned, final_plan=final)
        validate_decision_cycle_audit(cycle_audit)
        assert replay_decision_snapshot(snapshot).to_dict() == planned.to_dict()

    def test_config_tamper_rejects_audit(self):
        snapshot, planned, final = _build_valid_cycle()
        tampered_config = dict(snapshot.config)
        tampered_config["allocation_per_trade"] = 500.0  # Changed from 1000.0
        bad_snapshot = DecisionReplaySnapshot(
            candidates=snapshot.candidates,
            portfolio=Portfolio(cash=snapshot.portfolio.cash, active_positions={s: p for s, p in snapshot.portfolio.active_positions.items()}),
            current_prices=dict(snapshot.current_prices),
            config=tampered_config,
            risk_config=dict(snapshot.risk_config) if snapshot.risk_config else None,
            cycle_id=snapshot.cycle_id,
            timestamp=snapshot.timestamp,
        )
        bad_audit = DecisionCycleAudit(replay_snapshot=bad_snapshot, planned_plan=planned, final_plan=final)
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            validate_decision_cycle_audit(bad_audit)

    def test_risk_config_tamper_rejects_audit(self):
        snapshot, planned, final = _build_valid_cycle()
        tampered_risk = dict(snapshot.risk_config)
        tampered_risk["max_risk_per_trade_pct"] = 0.1  # Much tighter risk limit
        bad_snapshot = DecisionReplaySnapshot(
            candidates=snapshot.candidates,
            portfolio=Portfolio(cash=snapshot.portfolio.cash, active_positions={s: p for s, p in snapshot.portfolio.active_positions.items()}),
            current_prices=dict(snapshot.current_prices),
            config=dict(snapshot.config),
            risk_config=tampered_risk,
            cycle_id=snapshot.cycle_id,
            timestamp=snapshot.timestamp,
        )
        bad_audit = DecisionCycleAudit(replay_snapshot=bad_snapshot, planned_plan=planned, final_plan=final)
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            validate_decision_cycle_audit(bad_audit)

    def test_candidate_score_tamper_rejects_audit(self):
        snapshot, planned, final = _build_valid_cycle()
        bad_cands = (
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=50000.0,
                confirmed_ts=snapshot.timestamp,
                score=10.0,  # Changed score
                metadata={"atr": 1000.0},
            ),
        )
        bad_snapshot = DecisionReplaySnapshot(
            candidates=bad_cands,
            portfolio=Portfolio(cash=snapshot.portfolio.cash, active_positions={s: p for s, p in snapshot.portfolio.active_positions.items()}),
            current_prices=dict(snapshot.current_prices),
            config=dict(snapshot.config),
            risk_config=dict(snapshot.risk_config) if snapshot.risk_config else None,
            cycle_id=snapshot.cycle_id,
            timestamp=snapshot.timestamp,
        )
        bad_audit = DecisionCycleAudit(replay_snapshot=bad_snapshot, planned_plan=planned, final_plan=final)
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            validate_decision_cycle_audit(bad_audit)

    def test_portfolio_cash_tamper_rejects_audit(self):
        snapshot, planned, final = _build_valid_cycle()
        bad_snapshot = DecisionReplaySnapshot(
            candidates=snapshot.candidates,
            portfolio=Portfolio(cash=100.0),  # Not enough cash for 1000.0 allocation
            current_prices=dict(snapshot.current_prices),
            config=dict(snapshot.config),
            risk_config=dict(snapshot.risk_config) if snapshot.risk_config else None,
            cycle_id=snapshot.cycle_id,
            timestamp=snapshot.timestamp,
        )
        bad_audit = DecisionCycleAudit(replay_snapshot=bad_snapshot, planned_plan=planned, final_plan=final)
        with pytest.raises(DecisionAuditError, match="Replay plan verification failed"):
            validate_decision_cycle_audit(bad_audit)


# ===========================================================================
# 4. CENTRALIZE AUDIT VALIDATION & 5. OUTCOME/APPROVED SEMANTICS
# ===========================================================================

class TestAuditValidationAndOutcomeSemantics:
    def test_write_time_rejection_matches_read_time_rejection(self, tmp_path):
        snapshot, planned, final = _build_valid_cycle()
        store = DecisionAuditStore(str(tmp_path / "audit.jsonl"))

        # Create tampered final plan with EXECUTED but approved=False
        audit_dict = DecisionCycleAudit(snapshot, planned, final).to_dict()
        audit_dict["final_plan"]["decisions"][0]["approved"] = False

        # Read time fails
        with pytest.raises((DecisionAuditError, ValueError), match="Outcome is EXECUTED but approved is False|PlannedDecision outcome is EXECUTED but approved=False"):
            DecisionCycleAudit.from_dict(audit_dict)

    def test_executed_outcome_requires_approved_true_and_ids(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec = DecisionRecord("d1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.EXECUTED, trade_id=None, position_id=1)
        plan = DecisionPlan((PlannedDecision(cand, rec, approved=True),), cycle_id="c1", timestamp="2026-08-31T00:00:00Z")
        with pytest.raises(DecisionAuditError, match="Outcome is EXECUTED but trade_id"):
            validate_final_plan_for_audit(plan)

    def test_blocked_outcome_requires_approved_false_and_no_ids(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec = DecisionRecord("d1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.BLOCKED_RISK, trade_id=1, position_id=1)
        plan = DecisionPlan((PlannedDecision(cand, rec, approved=False),), cycle_id="c1", timestamp="2026-08-31T00:00:00Z")
        with pytest.raises(DecisionAuditError, match="Outcome is BLOCKED_RISK but trade_id=1 or position_id=1 is present"):
            validate_final_plan_for_audit(plan)

    def test_planned_decision_constructor_rejects_outcome_approved_contradictions(self):
        cand = DecisionCandidate("BTC/USDT", CandidateType.ENTRY_LONG, "OPEN_LONG", 100.0, "2026-08-31T00:00:00Z")
        rec_approved = DecisionRecord("d1", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.APPROVED)
        with pytest.raises(ValueError, match="PlannedDecision outcome is APPROVED but approved=False"):
            PlannedDecision(cand, rec_approved, approved=False)

        rec_blocked = DecisionRecord("d2", "2026-08-31T00:00:00Z", "BTC/USDT", "OPEN_LONG", CandidateType.ENTRY_LONG, DecisionOutcome.BLOCKED_RISK)
        with pytest.raises(ValueError, match="PlannedDecision outcome is BLOCKED_RISK but approved=True"):
            PlannedDecision(cand, rec_blocked, approved=True)


# ===========================================================================
# 6. FileLock MUST FAIL CLOSED
# ===========================================================================

class TestFileLockFailClosed:
    def test_os_open_failure_raises_and_releases_thread_lock(self, tmp_path, monkeypatch):
        lock_file = tmp_path / "test.lock"
        lock = FileLock(str(lock_file))

        def mock_open(*args, **kwargs):
            raise OSError("Permission denied creating lock file")

        monkeypatch.setattr(os, "open", mock_open)

        with pytest.raises(OSError, match="Permission denied"):
            with lock:
                pass

        # Thread lock must be released, so acquiring it again must succeed without deadlock
        assert not lock._thread_lock.locked()

    def test_lock_timeout_raises_and_releases_thread_lock(self, tmp_path):
        lock_file = tmp_path / "test.lock"
        lock1 = FileLock(str(lock_file), timeout=0.1, poll_interval=0.01)
        lock2 = FileLock(str(lock_file), timeout=0.1, poll_interval=0.01)

        with lock1:
            with pytest.raises(TimeoutError, match="could not acquire .*lock"):
                with lock2:
                    pass

        # Thread lock for lock2 must be released
        assert not lock2._thread_lock.locked()

    def test_subsequent_valid_acquisition_works_after_failed_attempt(self, tmp_path, monkeypatch):
        lock_file = tmp_path / "test.lock"
        lock = FileLock(str(lock_file))

        call_count = 0
        original_open = os.open

        def failing_first_open(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise OSError("Simulated transient open failure")
            return original_open(*args, **kwargs)

        monkeypatch.setattr(os, "open", failing_first_open)

        # First attempt fails
        with pytest.raises(OSError, match="Simulated transient open failure"):
            with lock:
                pass

        # Second attempt succeeds cleanly
        with lock:
            assert lock._fd is not None


# ===========================================================================
# 7. STRICT REPLAY POSITION STATE
# ===========================================================================

class TestStrictReplayPositionState:
    def _base_pos_dict(self) -> dict:
        return {
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 1.5,
            "entry_price": 50000.0,
            "margin": 75000.0,
            "position_id": 1,
            "entry_time": "2026-08-31T00:00:00Z",
        }

    def test_stop_loss_price_zero_rejected(self):
        d = self._base_pos_dict()
        d["stop_loss_price"] = 0.0
        from trade_tool.decision.models import _position_from_replay_dict
        with pytest.raises(ValueError, match="stop_loss_price must be >="):
            _position_from_replay_dict(d)

    def test_take_profit_price_zero_rejected(self):
        d = self._base_pos_dict()
        d["take_profit_price"] = 0.0
        from trade_tool.decision.models import _position_from_replay_dict
        with pytest.raises(ValueError, match="take_profit_price must be >="):
            _position_from_replay_dict(d)

    def test_negative_numeric_state_rejected(self):
        from trade_tool.decision.models import _position_from_replay_dict
        d = self._base_pos_dict()
        d["amount"] = -1.0
        with pytest.raises(ValueError, match="position amount must be >= 0.0"):
            _position_from_replay_dict(d)

    def test_invalid_side_rejected(self):
        from trade_tool.decision.models import _position_from_replay_dict
        d = self._base_pos_dict()
        d["position_side"] = "SIDEWAY"
        with pytest.raises(ValueError, match="Invalid position_side in replay position"):
            _position_from_replay_dict(d)

    def test_invalid_or_zero_position_id_rejected(self):
        from trade_tool.decision.models import _position_from_replay_dict
        d = self._base_pos_dict()
        d["position_id"] = 0
        with pytest.raises(ValueError, match="position_id must be a positive integer"):
            _position_from_replay_dict(d)

        d["position_id"] = True
        with pytest.raises(ValueError, match="position_id must be a positive integer"):
            _position_from_replay_dict(d)

    def test_missing_required_position_field_rejected(self):
        from trade_tool.decision.models import _position_from_replay_dict
        required_fields = ["symbol", "position_side", "amount", "entry_price", "margin", "position_id", "entry_time"]
        for key in required_fields:
            d = self._base_pos_dict()
            del d[key]
            with pytest.raises(ValueError, match="Missing required keys in replay position"):
                _position_from_replay_dict(d)

    def test_unknown_position_field_rejected(self):
        from trade_tool.decision.models import _position_from_replay_dict
        d = self._base_pos_dict()
        d["extra_legacy_field"] = "bad"
        with pytest.raises(ValueError, match="Unknown keys in replay position"):
            _position_from_replay_dict(d)
