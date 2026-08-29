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

    def test_portfolio_risk_state_serialization(self):
        from trade_tool.risk.models import PortfolioRiskState

        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=200.0,
            open_risk_pct=2.0,
            daily_realized_pnl=-50.0,
            daily_unrealized_pnl=50.0,
            daily_total_pnl=0.0,
            daily_loss_pct=0.0,
            long_exposure=3000.0,
            short_exposure=2000.0,
            gross_exposure=5000.0,
            net_exposure=1000.0,
            active_position_count=2,
        )
        d = state.to_dict()
        assert d["portfolio_cash"] == 5000.0
        assert d["total_equity"] == 10000.0
        assert d["gross_exposure"] == 5000.0
        assert d["net_exposure"] == 1000.0
        assert d["active_position_count"] == 2


class TestPortfolioRiskEvaluation:
    """Unit tests for evaluate_portfolio_risk_state."""

    def test_empty_portfolio_evaluation(self):
        from trade_tool.models import Portfolio
        from trade_tool.risk.portfolio import evaluate_portfolio_risk_state

        port = Portfolio(cash=10000.0, active_positions={})
        state = evaluate_portfolio_risk_state(port)

        assert state.portfolio_cash == 10000.0
        assert state.total_equity == 10000.0
        assert state.open_margin == 0.0
        assert state.open_risk_amount == 0.0
        assert state.daily_total_pnl == 0.0
        assert state.daily_loss_pct == 0.0
        assert state.gross_exposure == 0.0
        assert state.net_exposure == 0.0
        assert state.active_position_count == 0

    def test_active_positions_and_unrealized_pnl(self):
        from trade_tool.models import Portfolio, PositionRecord
        from trade_tool.risk.portfolio import evaluate_portfolio_risk_state

        pos_long = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 1,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        pos_short = PositionRecord.from_dict({
            "symbol": "ETH/USDT",
            "position_side": "SHORT",
            "amount": 1.0,
            "entry_price": 3000.0,
            "margin": 3000.0,
            "position_id": 2,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        port = Portfolio(
            cash=2000.0,
            active_positions={"BTC/USDT": pos_long, "ETH/USDT": pos_short},
        )
        # BTC up 2000 (0.1 * 2000 = +200), ETH down 100 (1.0 * (3000 - 2900) = +100)
        prices = {"BTC/USDT": 52000.0, "ETH/USDT": 2900.0}
        state = evaluate_portfolio_risk_state(port, current_prices=prices)

        assert state.portfolio_cash == 2000.0
        assert state.open_margin == 8000.0
        assert state.daily_unrealized_pnl == 300.0
        assert state.total_equity == 10300.0  # 2000 cash + 8000 margin + 300 pnl
        assert state.long_exposure == 5000.0
        assert state.short_exposure == 3000.0
        assert state.gross_exposure == 8000.0
        assert state.net_exposure == 2000.0
        assert state.daily_loss_pct == 0.0  # In profit

    def test_daily_loss_percentage_calculation(self):
        from trade_tool.models import Portfolio, PositionRecord, TradeRecord
        from trade_tool.risk.portfolio import evaluate_portfolio_risk_state

        # Closed trade with 200 loss today
        closed_trade = TradeRecord.from_dict({
            "id": 1,
            "position_id": 1,
            "side": "CLOSE",
            "position_side": "LONG",
            "reason": "STOP_LOSS",
            "symbol": "SOL/USDT",
            "amount": 10.0,
            "price": 90.0,
            "entry_price": 100.0,
            "pnl_pct": -10.0,  # 10 * 100 = 1000 margin, -10% = -100 (or pnl=-200)
        })
        closed_trade.pnl = -200.0  # Explicit realized pnl

        # Open position with 100 unrealized loss
        pos = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 2,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        port = Portfolio(cash=4800.0, active_positions={"BTC/USDT": pos})
        # BTC at 49000 -> 0.1 * (49000 - 50000) = -100 unrealized
        prices = {"BTC/USDT": 49000.0}

        # Starting equity was 10,000 USDT. Total daily loss = 200 (realized) + 100 (unrealized) = 300 USDT (3.0%).
        state = evaluate_portfolio_risk_state(
            port,
            current_prices=prices,
            closed_trades_today=[closed_trade],
            starting_day_equity=10000.0,
        )

        assert state.daily_realized_pnl == -200.0
        assert state.daily_unrealized_pnl == -100.0
        assert state.daily_total_pnl == -300.0
        assert state.daily_loss_pct == 3.0
        assert state.total_equity == 9700.0  # 4800 cash + 5000 margin - 100 pnl


class TestValidateNewPositionRisk:
    """Unit tests for portfolio-level risk constraint validation."""

    def _make_candidate_sizing(
        self,
        decision=RiskDecision.ALLOW,
        amount=10.0,
        margin=1000.0,
        entry_price=100.0,
        stop_distance=5.0,
        risk_amount=50.0,
        risk_pct=0.5,
    ) -> PositionSizingResult:
        from trade_tool.risk.models import StopLevels

        levels = StopLevels(
            entry_price=entry_price,
            stop_loss_price=entry_price - stop_distance,
            take_profit_price=entry_price + stop_distance * 2,
            stop_distance=stop_distance,
            take_profit_distance=stop_distance * 2,
            risk_reward_ratio=2.0,
            stop_distance_pct=(stop_distance / entry_price) * 100,
            take_profit_pct=(stop_distance * 2 / entry_price) * 100,
        )
        return PositionSizingResult(
            decision=decision,
            amount=amount,
            margin=margin,
            stop_levels=levels,
            risk_amount=risk_amount,
            risk_pct=risk_pct,
            reasons=(RiskReason.OK.value,),
        )

    def test_daily_loss_limit_kill_switch_blocks_entry(self):
        from trade_tool.risk.models import PortfolioRiskState
        from trade_tool.risk.portfolio import validate_new_position_risk

        cfg = RiskConfig(max_daily_loss_pct=3.0)
        # Portfolio currently has 3.5% daily loss
        state = PortfolioRiskState(
            portfolio_cash=9000.0,
            total_equity=9650.0,
            open_margin=1000.0,
            open_risk_amount=20.0,
            open_risk_pct=0.2,
            daily_realized_pnl=-350.0,
            daily_unrealized_pnl=0.0,
            daily_total_pnl=-350.0,
            daily_loss_pct=3.5,
            long_exposure=1000.0,
            short_exposure=0.0,
            gross_exposure=1000.0,
            net_exposure=1000.0,
            active_position_count=1,
        )
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "ETH/USDT", "LONG", state, cfg)

        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,)

    def test_gross_exposure_cap_reduces_position_size(self):
        from trade_tool.risk.models import PortfolioRiskState
        from trade_tool.risk.portfolio import validate_new_position_risk

        cfg = RiskConfig(max_gross_exposure_pct=100.0)
        # Total equity = 10,000. Gross exposure = 9,500. Remaining gross = 500.
        state = PortfolioRiskState(
            portfolio_cash=500.0,
            total_equity=10000.0,
            open_margin=9500.0,
            open_risk_amount=190.0,
            open_risk_pct=1.9,
            daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            daily_total_pnl=0.0,
            daily_loss_pct=0.0,
            long_exposure=5000.0,
            short_exposure=4500.0,
            gross_exposure=9500.0,
            net_exposure=500.0,
            active_position_count=3,
        )
        # Candidate wants 1,000 USDT margin (10 units @ 100 price, 50 risk)
        cand = self._make_candidate_sizing(margin=1000.0, amount=10.0, risk_amount=50.0)
        res = validate_new_position_risk(cand, "SOL/USDT", "LONG", state, cfg)

        assert res.decision is RiskDecision.REDUCE
        assert res.margin == 500.0  # Scaled to available gross capacity
        assert res.amount == 5.0   # 500 / 100
        assert res.risk_amount == 25.0  # 5 * 5.0
        assert res.reasons == (RiskReason.REDUCED_BY_EXPOSURE_CAP.value,)

    def test_portfolio_open_risk_cap_reduces_position_size(self):
        from trade_tool.risk.models import PortfolioRiskState
        from trade_tool.risk.portfolio import validate_new_position_risk

        cfg = RiskConfig(max_portfolio_risk_pct=6.0)
        # Total equity = 10,000 USDT. Max risk = 600 USDT. Current risk = 550 USDT. Remaining risk = 50 USDT.
        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=550.0,
            open_risk_pct=5.5,
            daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            daily_total_pnl=0.0,
            daily_loss_pct=0.0,
            long_exposure=2500.0,
            short_exposure=2500.0,
            gross_exposure=5000.0,
            net_exposure=0.0,
            active_position_count=2,
        )
        # Candidate wants 100 USDT risk (amount 20 units @ 100 price, 2000 margin)
        cand = self._make_candidate_sizing(
            margin=2000.0, amount=20.0, stop_distance=5.0, risk_amount=100.0
        )
        res = validate_new_position_risk(cand, "SOL/USDT", "LONG", state, cfg)

        assert res.decision is RiskDecision.REDUCE
        assert res.risk_amount == 50.0  # Scaled to remaining 50 USDT risk capacity
        assert res.amount == 10.0      # 50 / 5.0
        assert res.margin == 1000.0    # 10 * 100
        assert res.reasons == (RiskReason.REDUCED_BY_PORTFOLIO_RISK_CAP.value,)

    def test_directional_exposure_imbalance_blocks_entry(self):
        from trade_tool.risk.models import PortfolioRiskState
        from trade_tool.risk.portfolio import validate_new_position_risk

        cfg = RiskConfig(max_directional_exposure_pct=75.0)
        # Total equity = 10,000. Long = 7,000, Short = 0.
        state = PortfolioRiskState(
            portfolio_cash=3000.0,
            total_equity=10000.0,
            open_margin=7000.0,
            open_risk_amount=140.0,
            open_risk_pct=1.4,
            daily_realized_pnl=0.0,
            daily_unrealized_pnl=0.0,
            daily_total_pnl=0.0,
            daily_loss_pct=0.0,
            long_exposure=7000.0,
            short_exposure=0.0,
            gross_exposure=7000.0,
            net_exposure=7000.0,
            active_position_count=2,
        )
        # Adding another 1,000 LONG would push net Long to 8,000 (80% > 75% max directional)
        cand = self._make_candidate_sizing(margin=1000.0, amount=10.0)
        res = validate_new_position_risk(cand, "SOL/USDT", "LONG", state, cfg)

        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED.value,)

        # But opening a SHORT position (hedging/balancing exposure) is permitted
        res_short = validate_new_position_risk(cand, "SOL/USDT", "SHORT", state, cfg)
        assert res_short.decision is RiskDecision.ALLOW
