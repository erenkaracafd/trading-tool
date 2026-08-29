"""Trade Tool — Unit tests for Deterministic Risk Engine (Phase 2D1)."""

import math
import pytest

from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import (
    PositionSizingResult,
    RiskDecision,
    RiskReason,
    StopLevels,
)
from trade_tool.risk.sizing import (
    calculate_atr_stop_levels,
    calculate_risk_budget_sizing,
)


class TestCalculateAtrStopLevels:
    """Unit tests for ATR-based direction-aware stop-loss and take-profit calculation."""

    def test_long_setup_stop_and_take_profit(self):
        """Standard LONG stop-loss is placed below entry and take-profit above."""
        levels = calculate_atr_stop_levels(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            atr_multiplier=2.0,
            take_profit_multiplier=2.0,
        )
        assert levels.entry_price == 100.0
        assert levels.stop_distance == 4.0
        assert levels.stop_loss_price == 96.0
        assert levels.take_profit_price == 108.0
        assert levels.take_profit_distance == 8.0
        assert levels.risk_reward_ratio == 2.0
        assert levels.stop_distance_pct == 4.0
        assert levels.take_profit_pct == 8.0
        assert not levels.clamped_min
        assert not levels.clamped_max

    def test_short_setup_stop_and_take_profit(self):
        """Standard SHORT stop-loss is placed above entry and take-profit below."""
        levels = calculate_atr_stop_levels(
            side="SHORT",
            entry_price=100.0,
            atr=2.5,
            atr_multiplier=2.0,
            take_profit_multiplier=2.0,
        )
        assert levels.entry_price == 100.0
        assert levels.stop_distance == 5.0
        assert levels.stop_loss_price == 105.0
        assert levels.take_profit_price == 90.0
        assert levels.take_profit_distance == 10.0
        assert levels.risk_reward_ratio == 2.0
        assert levels.stop_distance_pct == 5.0
        assert levels.take_profit_pct == 10.0
        assert not levels.clamped_min
        assert not levels.clamped_max

    def test_min_stop_distance_clamping(self):
        """When raw ATR distance is below min_stop_pct (e.g. 0.5%), distance is clamped."""
        levels = calculate_atr_stop_levels(
            side="LONG",
            entry_price=1000.0,
            atr=1.0,
            atr_multiplier=2.0,  # raw = 2.0 (0.2%) < min 0.5% (5.0)
            min_stop_pct=0.5,
            max_stop_pct=10.0,
        )
        assert levels.stop_distance == 5.0  # exactly 0.5% of 1000
        assert levels.stop_loss_price == 995.0
        assert levels.clamped_min is True
        assert levels.clamped_max is False

    def test_max_stop_distance_clamping(self):
        """When raw ATR distance exceeds max_stop_pct (e.g. 10.0%), distance is clamped."""
        levels = calculate_atr_stop_levels(
            side="LONG",
            entry_price=100.0,
            atr=8.0,
            atr_multiplier=2.0,  # raw = 16.0 (16%) > max 10.0% (10.0)
            min_stop_pct=0.5,
            max_stop_pct=10.0,
        )
        assert levels.stop_distance == 10.0  # exactly 10.0% of 100
        assert levels.stop_loss_price == 90.0
        assert levels.clamped_min is False
        assert levels.clamped_max is True

    @pytest.mark.parametrize("invalid_side", ["BUY", "SELL", "", "invalid", None])
    def test_invalid_side_raises_value_error(self, invalid_side):
        with pytest.raises(ValueError, match="Unknown position side"):
            calculate_atr_stop_levels(
                side=invalid_side,
                entry_price=100.0,
                atr=2.0,
            )

    @pytest.mark.parametrize("invalid_price", [0.0, -10.0, float("nan"), float("inf")])
    def test_invalid_entry_price_raises_value_error(self, invalid_price):
        with pytest.raises(ValueError, match="entry_price must be positive"):
            calculate_atr_stop_levels(
                side="LONG",
                entry_price=invalid_price,
                atr=2.0,
            )

    @pytest.mark.parametrize("invalid_atr", [0.0, -2.0, float("nan"), float("inf")])
    def test_invalid_atr_raises_value_error(self, invalid_atr):
        with pytest.raises(ValueError, match="atr must be positive"):
            calculate_atr_stop_levels(
                side="LONG",
                entry_price=100.0,
                atr=invalid_atr,
            )

    def test_invalid_bounds_raises_value_error(self):
        with pytest.raises(ValueError, match="invalid stop pct bounds"):
            calculate_atr_stop_levels(
                side="LONG",
                entry_price=100.0,
                atr=2.0,
                min_stop_pct=10.0,
                max_stop_pct=5.0,  # min > max
            )


class TestCalculateRiskBudgetSizing:
    """Unit tests for portfolio risk budget position sizing."""

    def test_standard_allow_sizing(self):
        """Under normal cash and stop distance, sizing risks exactly max_risk_per_trade_pct."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            take_profit_risk_multiplier=2.0,
        )
        # Portfolio cash = 10,000 USDT. 1% risk budget = 100 USDT.
        # Entry = 100.0, ATR = 2.5 -> stop_distance = 5.0 (5%).
        # Amount = 100 / 5.0 = 20 units.
        # Required margin = 20 * 100 = 2000 USDT <= 10,000 USDT.
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.5,
            portfolio_cash=10000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.ALLOW
        assert res.amount == 20.0
        assert res.margin == 2000.0
        assert res.risk_amount == 100.0
        assert res.risk_pct == 1.0
        assert res.reasons == (RiskReason.OK.value,)
        assert res.stop_levels is not None
        assert res.stop_levels.stop_loss_price == 95.0
        assert res.stop_levels.take_profit_price == 110.0

    def test_reduce_sizing_when_required_margin_exceeds_cash(self):
        """When position size for 1% risk would exceed available cash, scale down (REDUCE)."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            min_stop_distance_pct=0.5,
        )
        # Cash = 1000 USDT. 1% risk budget = 10 USDT.
        # Entry = 100.0, ATR = 0.25 -> stop_distance = 0.50 (clamped min 0.5%).
        # Amount for full risk = 10 / 0.50 = 20 units.
        # Required margin = 20 * 100 = 2000 USDT > 1000 USDT cash!
        # Adjusted amount = 1000 / 100 = 10 units.
        # Adjusted margin = 1000 USDT.
        # Adjusted risk = 10 * 0.50 = 5 USDT (0.5% of cash).
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=0.25,
            portfolio_cash=1000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 10.0
        assert res.margin == 1000.0
        assert res.risk_amount == 5.0
        assert res.risk_pct == 0.5
        assert res.reasons == (RiskReason.REDUCED_BY_AVAILABLE_CASH.value,)

    def test_reduce_sizing_with_explicit_max_allocation_cap(self):
        """When an explicit allocation cap is configured and exceeded, scale down (REDUCE)."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            max_allocation_per_trade=500.0,
        )
        # Cash = 10,000 USDT. 1% risk = 100 USDT.
        # Entry = 100.0, ATR = 2.5 -> stop_distance = 5.0.
        # Amount for full risk = 20 units -> 2000 USDT margin > 500 USDT cap.
        # Adjusted amount = 500 / 100 = 5 units.
        # Adjusted margin = 500 USDT.
        # Adjusted risk = 5 * 5.0 = 25 USDT (0.25%).
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.5,
            portfolio_cash=10000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 5.0
        assert res.margin == 500.0
        assert res.risk_amount == 25.0
        assert res.risk_pct == 0.25
        assert res.reasons == (RiskReason.REDUCED_BY_MAX_ALLOCATION.value,)

    @pytest.mark.parametrize("bad_cash", [0.0, -100.0, float("nan")])
    def test_block_on_insufficient_or_invalid_cash(self, bad_cash):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            portfolio_cash=bad_cash,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_INSUFFICIENT_CASH.value,)

    @pytest.mark.parametrize("bad_price", [0.0, -100.0, float("nan")])
    def test_block_on_invalid_price(self, bad_price):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=bad_price,
            atr=2.0,
            portfolio_cash=1000.0,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_INVALID_PRICE.value,)

    @pytest.mark.parametrize("bad_atr", [0.0, -2.0, float("nan")])
    def test_block_on_invalid_atr(self, bad_atr):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=bad_atr,
            portfolio_cash=1000.0,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_INVALID_ATR.value,)

    def test_block_on_low_risk_reward_ratio(self):
        """When setup R:R is below required minimum, setup is blocked."""
        cfg = RiskConfig(
            take_profit_risk_multiplier=1.0,
            min_risk_reward_ratio=1.5,
        )
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            portfolio_cash=10000.0,
            config=cfg,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_RR_TOO_LOW.value,)


class TestRiskDomainModels:
    """Unit tests for serialization and immutability of risk value objects."""

    def test_stop_levels_serialization(self):
        levels = StopLevels(
            entry_price=100.0,
            stop_loss_price=96.0,
            take_profit_price=108.0,
            stop_distance=4.0,
            take_profit_distance=8.0,
            risk_reward_ratio=2.0,
            stop_distance_pct=4.0,
            take_profit_pct=8.0,
            clamped_min=False,
            clamped_max=False,
        )
        d = levels.to_dict()
        assert d["entry_price"] == 100.0
        assert d["stop_loss_price"] == 96.0
        assert d["take_profit_price"] == 108.0
        assert d["risk_reward_ratio"] == 2.0

    def test_position_sizing_result_serialization(self):
        res = PositionSizingResult(
            decision=RiskDecision.ALLOW,
            amount=10.0,
            margin=1000.0,
            stop_levels=None,
            risk_amount=100.0,
            risk_pct=1.0,
            reasons=(RiskReason.OK.value,),
        )
        d = res.to_dict()
        assert d["decision"] == "ALLOW"
        assert d["amount"] == 10.0
        assert d["margin"] == 1000.0
        assert d["stop_levels"] is None
        assert d["reasons"] == ["OK"]
