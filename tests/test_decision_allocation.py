"""Unit tests for Phase 2E2: Deterministic candidate ranking and multi-opportunity allocation."""

from datetime import datetime, timezone
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.decision.engine import DecisionEngine
from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
)
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.engine import RiskEngine
from trade_tool.risk.models import RiskReason


class TestDecisionAllocation:
    """Test deterministic multi-opportunity allocation and portfolio constraints."""

    def test_multi_opportunity_position_cap_competition(self):
        """When 1 position slot remains, higher-scored candidate is approved and lower-scored is skipped."""
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        portfolio = Portfolio(cash=5000.0)
        # Pre-seed 1 existing position (1 slot left out of 2)
        portfolio.active_positions["EXISTING/USDT"] = PositionRecord(
            symbol="EXISTING/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=100.0,
        )


        cand_high = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=95.0,
        )
        cand_low = DecisionCandidate(
            symbol="ETH/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=3000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )

        # Supply candidates in reverse score order to test sorting
        plan = DecisionEngine.plan_decisions([cand_low, cand_high], portfolio, cfg=cfg)

        assert plan.total_count == 2
        assert plan.approved_count == 1

        # BTC (score 95) is approved
        assert plan.decisions[0].symbol == "BTC/USDT"
        assert plan.decisions[0].approved is True
        assert plan.decisions[0].record.outcome is DecisionOutcome.APPROVED


        # ETH (score 80) is skipped due to position capacity
        assert plan.decisions[1].symbol == "ETH/USDT"
        assert plan.decisions[1].approved is False
        assert plan.decisions[1].record.outcome is DecisionOutcome.SKIPPED_CAPACITY
        assert "BLOCK_MAX_CONCURRENT_POSITIONS" in plan.decisions[1].record.reasons

    def test_multi_opportunity_cash_starvation(self):
        """When cash allows only one trade, higher-scored candidate takes allocation."""
        cfg = StrategyConfig(max_concurrent_positions=4, allocation_per_trade=1000.0)
        # Cash is 1500 (enough for 1 trade of 1000, not 2)
        portfolio = Portfolio(cash=1500.0)

        cand_high = DecisionCandidate(
            symbol="SOL/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=150.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=90.0,
        )
        cand_low = DecisionCandidate(
            symbol="AVAX/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=30.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=70.0,
        )

        plan = DecisionEngine.plan_decisions([cand_low, cand_high], portfolio, cfg=cfg)

        assert plan.approved_count == 1
        assert plan.decisions[0].symbol == "SOL/USDT"
        assert plan.decisions[0].approved is True

        assert plan.decisions[1].symbol == "AVAX/USDT"
        assert plan.decisions[1].approved is False
        assert plan.decisions[1].record.outcome is DecisionOutcome.BLOCKED_PORTFOLIO
        assert RiskReason.BLOCK_INSUFFICIENT_CASH.value in plan.decisions[1].record.reasons

    def test_exit_cash_recycling_in_same_cycle(self):
        """Exit signal releases margin and slot, allowing subsequent entry in same cycle."""
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        portfolio = Portfolio(cash=0.0)
        # Active position holding 1000 margin
        portfolio.active_positions["OLD/USDT"] = PositionRecord(
            symbol="OLD/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=100.0,
            stop_loss_price=90.0,
            take_profit_price=120.0,
        )


        exit_cand = DecisionCandidate(
            symbol="OLD/USDT",
            candidate_type=CandidateType.EXIT_SIGNAL,
            action="CLOSE_LONG",
            signal_price=105.0,  # +50 profit
            confirmed_ts="2026-08-30T12:00:00Z",
            score=9000.0,
        )
        new_entry = DecisionCandidate(
            symbol="NEW/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=200.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=85.0,
        )

        # Pass in reverse order
        plan = DecisionEngine.plan_decisions([new_entry, exit_cand], portfolio, cfg=cfg)

        assert plan.total_count == 2
        assert plan.approved_count == 2
        # Exit processed first
        assert plan.decisions[0].symbol == "OLD/USDT"
        assert plan.decisions[0].candidate.candidate_type is CandidateType.EXIT_SIGNAL
        assert plan.decisions[0].approved is True

        # New entry processed second and approved with recycled cash
        assert plan.decisions[1].symbol == "NEW/USDT"
        assert plan.decisions[1].approved is True
        assert plan.decisions[1].allocated_margin == 1000.0

    def test_dictionary_order_independence(self):
        """Permuting input candidate order produces the exact identical decision plan."""
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        portfolio = Portfolio(cash=5000.0)

        c1 = DecisionCandidate(
            symbol="AAA/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=10.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=50.0,
        )
        c2 = DecisionCandidate(
            symbol="BBB/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=20.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=90.0,
        )
        c3 = DecisionCandidate(
            symbol="CCC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=30.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=70.0,
        )

        now = datetime(2026, 8, 30, 12, 0, 0, tzinfo=timezone.utc)
        plan_order_1 = DecisionEngine.plan_decisions([c1, c2, c3], portfolio, cfg=cfg, now=now)
        plan_order_2 = DecisionEngine.plan_decisions([c3, c1, c2], portfolio, cfg=cfg, now=now)
        plan_order_3 = DecisionEngine.plan_decisions([c2, c3, c1], portfolio, cfg=cfg, now=now)

        symbols_1 = [d.symbol for d in plan_order_1.decisions]
        symbols_2 = [d.symbol for d in plan_order_2.decisions]
        symbols_3 = [d.symbol for d in plan_order_3.decisions]

        # In all cases: BBB (90) -> CCC (70) -> AAA (50)
        assert symbols_1 == ["BBB/USDT", "CCC/USDT", "AAA/USDT"]
        assert symbols_2 == ["BBB/USDT", "CCC/USDT", "AAA/USDT"]
        assert symbols_3 == ["BBB/USDT", "CCC/USDT", "AAA/USDT"]

        approved_1 = [d.symbol for d in plan_order_1.approved_decisions]
        approved_2 = [d.symbol for d in plan_order_2.approved_decisions]
        approved_3 = [d.symbol for d in plan_order_3.approved_decisions]

        assert approved_1 == ["BBB/USDT", "CCC/USDT"]
        assert approved_2 == ["BBB/USDT", "CCC/USDT"]
        assert approved_3 == ["BBB/USDT", "CCC/USDT"]

    def test_risk_engine_integration_and_portfolio_limits(self):
        """DecisionEngine properly uses RiskEngine sizing and updates working portfolio exposures."""
        risk_cfg = RiskConfig(
            max_portfolio_risk_pct=0.03,  # Max 3% portfolio risk
            max_risk_per_trade_pct=0.02,  # 2% risk per trade -> 1 trade takes 2%, 2nd would need 2% (4% > 3%)
        )

        risk_engine = RiskEngine(risk_cfg)
        portfolio = Portfolio(cash=5000.0)

        cand_high = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=50000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=95.0,
            market_data_fresh=True,
            metadata={"atr": 1000.0},
        )
        cand_low = DecisionCandidate(
            symbol="ETH/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=3000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=85.0,
            market_data_fresh=True,
            metadata={"atr": 60.0},
        )

        cand_terminal = DecisionCandidate(
            symbol="SOL/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=150.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=70.0,
            market_data_fresh=True,
            metadata={"atr": 0.0},  # Invalid ATR -> BLOCK_INVALID_ATR
        )


        plan = DecisionEngine.plan_decisions(
            [cand_low, cand_high, cand_terminal],
            portfolio,
            risk_engine=risk_engine,
            starting_day_equity=5000.0,
            current_prices={"BTC/USDT": 50000.0, "ETH/USDT": 3000.0, "SOL/USDT": 150.0},
        )

        assert plan.total_count == 3
        assert plan.approved_count == 2

        # BTC (score 95) is evaluated first and approved at full size
        assert plan.decisions[0].symbol == "BTC/USDT"
        assert plan.decisions[0].approved is True
        assert plan.decisions[0].sizing_result.decision.value == "ALLOW"
        assert plan.decisions[0].stop_loss_price is not None

        # ETH (score 85) is evaluated second and resized down (REDUCE) to fit remaining portfolio risk
        assert plan.decisions[1].symbol == "ETH/USDT"
        assert plan.decisions[1].approved is True
        assert plan.decisions[1].sizing_result.decision.value == "REDUCE"
        assert "REDUCED_BY_PORTFOLIO_RISK_CAP" in plan.decisions[1].sizing_result.reasons

        # SOL (score 70) has invalid ATR and is blocked
        assert plan.decisions[2].symbol == "SOL/USDT"
        assert plan.decisions[2].approved is False
        assert plan.decisions[2].record.outcome is DecisionOutcome.BLOCKED_RISK
        assert RiskReason.BLOCK_INVALID_ATR.value in plan.decisions[2].record.reasons

