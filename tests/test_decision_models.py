"""Unit tests for Phase 2E Decision Engine domain models and serializations."""

import pytest

from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
    DecisionRecord,
)
from trade_tool.risk.models import PositionSizingResult, RiskDecision, RiskReason


class TestDecisionCandidate:
    """Test validations and serialization for DecisionCandidate."""

    def test_valid_candidate_creation(self):
        cand = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=85.5,
            sentiment_score=0.45,
            market_data_fresh=True,
            metadata={"source": "scanner"},
        )
        assert cand.symbol == "BTC/USDT"
        assert cand.candidate_type is CandidateType.ENTRY_LONG
        assert cand.action == "OPEN_LONG"
        assert cand.signal_price == 50000.0
        assert cand.score == 85.5
        assert cand.sentiment_score == 0.45
        assert cand.market_data_fresh is True
        assert cand.metadata == {"source": "scanner"}

    def test_candidate_serialization_round_trip(self):
        cand = DecisionCandidate(
            symbol="ETH/USDT",
            candidate_type=CandidateType.EXIT_SIGNAL,
            action="CLOSE_LONG",
            signal_price=3000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=9000.0,
            sentiment_score=-0.1,
            market_data_fresh=False,
            metadata={"indicator": "rsi_overbought"},
        )
        d = cand.to_dict()
        assert d["symbol"] == "ETH/USDT"
        assert d["candidate_type"] == "EXIT_SIGNAL"
        assert d["action"] == "CLOSE_LONG"
        assert d["signal_price"] == 3000.0
        assert d["market_data_fresh"] is False

        restored = DecisionCandidate.from_dict(d)
        assert restored == cand

    def test_candidate_validation_errors(self):
        with pytest.raises(ValueError, match="symbol"):
            DecisionCandidate(
                symbol="",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=50000.0,
                confirmed_ts="2026-08-30T12:00:00Z",
            )

        with pytest.raises(ValueError, match="candidate_type"):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type="INVALID",  # type: ignore
                action="OPEN_LONG",
                signal_price=50000.0,
                confirmed_ts="2026-08-30T12:00:00Z",
            )

        with pytest.raises(ValueError, match="signal_price"):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=-10.0,
                confirmed_ts="2026-08-30T12:00:00Z",
            )

        with pytest.raises(ValueError, match="signal_price"):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=True,  # type: ignore
                confirmed_ts="2026-08-30T12:00:00Z",
            )

        with pytest.raises(ValueError, match="score"):
            DecisionCandidate(
                symbol="BTC/USDT",
                candidate_type=CandidateType.ENTRY_LONG,
                action="OPEN_LONG",
                signal_price=50000.0,
                confirmed_ts="2026-08-30T12:00:00Z",
                score="invalid",  # type: ignore
            )


class TestDecisionRecord:
    """Test validations and serialization for DecisionRecord."""

    def test_valid_record_creation_and_round_trip(self):
        risk_res = PositionSizingResult(
            decision=RiskDecision.ALLOW,
            amount=0.1,
            margin=500.0,
            side="LONG",
            stop_levels=None,
            risk_amount=50.0,
            risk_pct=0.01,
            reasons=(),
        )


        rec = DecisionRecord(
            decision_id="dec_001",
            timestamp="2026-08-30T12:00:00Z",
            symbol="BTC/USDT",
            action="OPEN_LONG",
            candidate_type=CandidateType.ENTRY_LONG,
            outcome=DecisionOutcome.EXECUTED,
            reasons=("ALLOW",),
            trade_id=1,
            position_id=1,
            risk_result=risk_res,
            metadata={"scan_rank": 1},
        )
        assert rec.decision_id == "dec_001"
        assert rec.outcome is DecisionOutcome.EXECUTED
        assert rec.trade_id == 1

        d = rec.to_dict()
        assert d["decision_id"] == "dec_001"
        assert d["outcome"] == "EXECUTED"
        assert d["risk_result"]["decision"] == "ALLOW"

        restored = DecisionRecord.from_dict(d)
        assert restored == rec

    def test_record_validation_errors(self):
        with pytest.raises(ValueError, match="decision_id"):
            DecisionRecord(
                decision_id="",
                timestamp="2026-08-30T12:00:00Z",
                symbol="BTC/USDT",
                action="OPEN_LONG",
                candidate_type=CandidateType.ENTRY_LONG,
                outcome=DecisionOutcome.EXECUTED,
            )

        with pytest.raises(ValueError, match="outcome"):
            DecisionRecord(
                decision_id="dec_001",
                timestamp="2026-08-30T12:00:00Z",
                symbol="BTC/USDT",
                action="OPEN_LONG",
                candidate_type=CandidateType.ENTRY_LONG,
                outcome="INVALID",  # type: ignore
            )
