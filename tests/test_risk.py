"""Trade Tool — Comprehensive Unit tests for Deterministic Risk Engine (Phase 2D)."""

import math
import pytest

from trade_tool.models import Portfolio, PositionRecord, TradeRecord
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import (
    OpenPositionRiskInput,
    PortfolioRiskState,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
    StopLevels,
)
from trade_tool.risk.portfolio import (
    evaluate_portfolio_risk_state,
    validate_new_position_risk,
)
from trade_tool.risk.sizing import (
    calculate_atr_stop_levels,
    calculate_risk_budget_sizing,
)


class TestRiskConfigValidation:
    """Strict fail-closed construction validation for RiskConfig."""

    def test_default_valid_config(self):
        cfg = RiskConfig()
        assert cfg.max_risk_per_trade_pct == 1.0
        assert cfg.atr_stop_multiplier == 2.0
        assert cfg.take_profit_risk_multiplier == 2.0
        assert cfg.min_stop_distance_pct == 0.5
        assert cfg.max_stop_distance_pct == 10.0
        assert cfg.min_risk_reward_ratio == 1.5
        assert cfg.max_daily_loss_pct == 3.0
        assert cfg.max_portfolio_risk_pct == 6.0
        assert cfg.max_gross_exposure_pct == 100.0
        assert cfg.max_directional_exposure_pct == 75.0

    @pytest.mark.parametrize(
        "field, bad_val",
        [
            ("max_risk_per_trade_pct", 0.0),
            ("max_risk_per_trade_pct", -1.0),
            ("max_risk_per_trade_pct", float("nan")),
            ("max_risk_per_trade_pct", float("inf")),
            ("max_risk_per_trade_pct", True),
            ("atr_stop_multiplier", 0.0),
            ("atr_stop_multiplier", -2.0),
            ("atr_stop_multiplier", float("nan")),
            ("take_profit_risk_multiplier", 0.0),
            ("min_stop_distance_pct", 0.0),
            ("max_stop_distance_pct", 0.0),
            ("min_risk_reward_ratio", 0.0),
            ("max_allocation_per_trade", 0.0),
            ("max_allocation_per_trade", -50.0),
            ("max_allocation_per_trade", float("nan")),
            ("max_daily_loss_pct", 0.0),
            ("max_daily_loss_pct", -3.0),
            ("max_portfolio_risk_pct", 0.0),
            ("max_gross_exposure_pct", 0.0),
            ("max_directional_exposure_pct", 0.0),
        ],
    )
    def test_invalid_config_fields_raise_value_error(self, field, bad_val):
        with pytest.raises(ValueError):
            RiskConfig(**{field: bad_val})

    def test_inverted_stop_bounds_raise_value_error(self):
        with pytest.raises(ValueError, match="cannot be less than min_stop_distance_pct"):
            RiskConfig(min_stop_distance_pct=5.0, max_stop_distance_pct=2.0)


class TestCalculateAtrStopLevels:
    """Unit tests for ATR-based direction-aware stop-loss and take-profit calculation."""

    def test_long_setup_stop_and_take_profit(self):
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

    @pytest.mark.parametrize("invalid_price", [0.0, -10.0, float("nan"), float("inf"), True])
    def test_invalid_entry_price_raises_value_error(self, invalid_price):
        with pytest.raises(ValueError, match="entry_price must be a positive finite number"):
            calculate_atr_stop_levels(
                side="LONG",
                entry_price=invalid_price,
                atr=2.0,
            )

    @pytest.mark.parametrize("invalid_atr", [0.0, -2.0, float("nan"), float("inf"), True])
    def test_invalid_atr_raises_value_error(self, invalid_atr):
        with pytest.raises(ValueError, match="atr must be a positive finite number"):
            calculate_atr_stop_levels(
                side="LONG",
                entry_price=100.0,
                atr=invalid_atr,
            )


class TestCalculateRiskBudgetSizing:
    """Unit tests for portfolio equity risk budget and cash-constrained position sizing."""

    def test_standard_allow_sizing_using_portfolio_equity(self):
        """Risk budget is calculated from portfolio equity, while margin is funded from available cash."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            take_profit_risk_multiplier=2.0,
        )
        # Portfolio equity = 10,000 USDT. Available cash = 5,000 USDT.
        # 1% risk budget of equity = 100 USDT.
        # Entry = 100.0, ATR = 2.5 -> stop_distance = 5.0 (5%).
        # Target amount = 100 / 5.0 = 20 units.
        # Required margin = 20 * 100 = 2000 USDT <= 5000 USDT available cash.
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.5,
            portfolio_equity=10000.0,
            available_cash=5000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.ALLOW
        assert res.side == "LONG"
        assert res.amount == 20.0
        assert res.margin == 2000.0
        assert res.risk_amount == 100.0
        assert res.risk_pct == 1.0
        assert res.reasons == (RiskReason.OK.value,)
        assert res.stop_levels is not None
        assert res.stop_levels.stop_loss_price == 95.0
        assert res.stop_levels.take_profit_price == 110.0

    def test_reduce_sizing_when_required_margin_exceeds_available_cash(self):
        """When 1% risk size requires margin exceeding available cash, scale down (REDUCE)."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            min_stop_distance_pct=0.5,
        )
        # Portfolio equity = 10,000 USDT -> 1% risk budget = 100 USDT.
        # Available cash = 1,000 USDT.
        # Entry = 100.0, ATR = 0.25 -> stop_distance = 0.50 (clamped 0.5%).
        # Target amount for full risk = 100 / 0.50 = 200 units -> requires 20,000 USDT margin!
        # Cash ceiling = 1,000 USDT.
        # Adjusted amount = 1,000 / 100 = 10 units.
        # Adjusted margin = 1,000 USDT.
        # Adjusted risk = 10 * 0.50 = 5.0 USDT (0.05% of 10k equity).
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=0.25,
            portfolio_equity=10000.0,
            available_cash=1000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.REDUCE
        assert res.side == "LONG"
        assert res.amount == 10.0
        assert res.margin == 1000.0
        assert res.risk_amount == 5.0
        assert res.risk_pct == 0.05
        assert res.reasons == (RiskReason.REDUCED_BY_AVAILABLE_CASH.value,)

    def test_reduce_sizing_with_explicit_max_allocation_cap(self):
        """When an explicit allocation cap is configured and exceeded, scale down (REDUCE)."""
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            max_allocation_per_trade=500.0,
        )
        # Equity = 10,000 USDT. Available cash = 5,000 USDT.
        # 1% risk = 100 USDT. Entry = 100.0, stop_distance = 5.0.
        # Target amount = 20 units -> 2000 USDT margin > 500 USDT cap.
        # Adjusted amount = 500 / 100 = 5 units. Margin = 500 USDT.
        # Adjusted risk = 5 * 5.0 = 25 USDT (0.25% of 10k equity).
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.5,
            portfolio_equity=10000.0,
            available_cash=5000.0,
            config=cfg,
        )

        assert res.decision is RiskDecision.REDUCE
        assert res.side == "LONG"
        assert res.amount == 5.0
        assert res.margin == 500.0
        assert res.risk_amount == 25.0
        assert res.risk_pct == 0.25
        assert res.reasons == (RiskReason.REDUCED_BY_MAX_ALLOCATION.value,)

    @pytest.mark.parametrize("bad_cash", [0.0, -100.0, float("nan"), float("inf"), True])
    def test_block_on_insufficient_or_invalid_cash(self, bad_cash):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            portfolio_equity=10000.0,
            available_cash=bad_cash,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_INSUFFICIENT_CASH.value,)

    @pytest.mark.parametrize("bad_equity", [0.0, -100.0, float("nan"), float("inf"), True])
    def test_block_on_invalid_equity(self, bad_equity):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            portfolio_equity=bad_equity,
            available_cash=1000.0,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_INSUFFICIENT_CASH.value,)

    @pytest.mark.parametrize("bad_price", [0.0, -100.0, float("nan"), float("inf"), True])
    def test_block_on_invalid_price(self, bad_price):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=bad_price,
            atr=2.0,
            portfolio_equity=10000.0,
            available_cash=1000.0,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_INVALID_PRICE.value,)

    @pytest.mark.parametrize("bad_atr", [0.0, -2.0, float("nan"), float("inf"), True])
    def test_block_on_invalid_atr(self, bad_atr):
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=bad_atr,
            portfolio_equity=10000.0,
            available_cash=1000.0,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_INVALID_ATR.value,)

    def test_block_on_low_risk_reward_ratio(self):
        cfg = RiskConfig(
            take_profit_risk_multiplier=1.0,
            min_risk_reward_ratio=1.5,
        )
        res = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=2.0,
            portfolio_equity=10000.0,
            available_cash=5000.0,
            config=cfg,
        )
        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_RR_TOO_LOW.value,)


class TestPortfolioRiskEvaluation:
    """Unit tests for evaluate_portfolio_risk_state."""

    def test_total_equity_matches_portfolio_total_value_accounting(self):
        """total_equity in PortfolioRiskState exactly matches Portfolio.total_value accounting."""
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
        # BTC down to 10k (-80%), ETH up to 10k (severe adverse short move -> loss exceeds margin, 0-floored)
        prices = {"BTC/USDT": 10000.0, "ETH/USDT": 10000.0}

        risk_inputs = {
            "BTC/USDT": OpenPositionRiskInput("BTC/USDT", "LONG", 45000.0),
            "ETH/USDT": OpenPositionRiskInput("ETH/USDT", "SHORT", 3300.0),
        }

        expected_accounting_total = port.total_value(prices)
        state = evaluate_portfolio_risk_state(
            port,
            current_prices=prices,
            open_positions_risk=risk_inputs,
            starting_day_equity=10000.0,
        )

        assert state.total_equity == expected_accounting_total

    def test_incomplete_valuation_when_prices_missing_or_invalid(self):
        """Missing or non-finite current price marks set valuation_complete=False."""
        pos = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 1,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        port = Portfolio(cash=5000.0, active_positions={"BTC/USDT": pos})

        # No prices provided
        state1 = evaluate_portfolio_risk_state(port, current_prices={})
        assert not state1.valuation_complete
        assert state1.missing_price_symbols == ("BTC/USDT",)

        # Invalid non-positive price provided
        state2 = evaluate_portfolio_risk_state(port, current_prices={"BTC/USDT": -100.0})
        assert not state2.valuation_complete
        assert state2.missing_price_symbols == ("BTC/USDT",)

    def test_daily_loss_contract_and_overnight_consistency(self):
        """Daily loss is computed from start-of-day equity delta, not entry-to-current PnL."""
        # 4-day-old position with -1000 total loss from entry, but no change today
        pos = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 1,
            "entry_time": "2026-08-26T00:00:00Z",
        })
        port = Portfolio(cash=5000.0, active_positions={"BTC/USDT": pos})
        prices = {"BTC/USDT": 40000.0}  # Margin value is 4000 USDT (unrealized PnL from entry = -1000)
        # Total equity = 5000 cash + 4000 position = 9000 USDT
        # Starting equity today was also 9000 USDT (no change today)
        risk_inputs = {"BTC/USDT": OpenPositionRiskInput("BTC/USDT", "LONG", 38000.0)}

        state = evaluate_portfolio_risk_state(
            port,
            current_prices=prices,
            open_positions_risk=risk_inputs,
            starting_day_equity=9000.0,
        )

        assert state.daily_loss_available is True
        assert state.daily_pnl == 0.0
        assert state.daily_loss_pct == 0.0
        assert state.current_unrealized_pnl == -1000.0

    def test_daily_loss_with_net_external_cashflows(self):
        """External cashflows adjust daily PnL calculation accurately."""
        port = Portfolio(cash=10000.0, active_positions={})
        # Started day with 10,000 USDT, deposited 2,000 USDT today -> equity is 10,000 USDT (means 2,000 loss).
        state = evaluate_portfolio_risk_state(
            port,
            starting_day_equity=10000.0,
            net_external_cashflow_today=2000.0,
        )
        assert state.daily_pnl == -2000.0
        assert state.daily_loss_pct == 20.0

    def test_start_of_day_baseline_unavailable(self):
        """When starting_day_equity is None or <=0, daily_loss_available is False."""
        port = Portfolio(cash=10000.0, active_positions={})
        state = evaluate_portfolio_risk_state(port, starting_day_equity=None)
        assert state.daily_loss_available is False
        assert state.daily_pnl is None
        assert state.daily_loss_pct == 0.0

    def test_exact_open_risk_and_trailing_stop_in_profit(self):
        """Exact open risk is computed from stop loss, and is zero when stop is in profit."""
        pos1 = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 1,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        pos2 = PositionRecord.from_dict({
            "symbol": "ETH/USDT",
            "position_side": "LONG",
            "amount": 1.0,
            "entry_price": 3000.0,
            "margin": 3000.0,
            "position_id": 2,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        port = Portfolio(
            cash=2000.0,
            active_positions={"BTC/USDT": pos1, "ETH/USDT": pos2},
        )
        prices = {"BTC/USDT": 55000.0, "ETH/USDT": 3200.0}

        # BTC stop is at 48,000 (initial risk = 0.1 * (50k - 48k) = 200 USDT)
        # ETH trailing stop is at 3100 (in profit! risk from entry = max(0, 3000 - 3100) = 0 USDT)
        risk_inputs = {
            "BTC/USDT": OpenPositionRiskInput("BTC/USDT", "LONG", 48000.0),
            "ETH/USDT": OpenPositionRiskInput("ETH/USDT", "LONG", 3100.0),
        }

        state = evaluate_portfolio_risk_state(
            port,
            current_prices=prices,
            open_positions_risk=risk_inputs,
            starting_day_equity=10000.0,
        )

        assert state.open_risk_complete is True
        assert state.open_risk_amount == 200.0  # 200 + 0

    def test_missing_open_position_risk_metadata_marked_incomplete(self):
        """Missing stop loss for any active position sets open_risk_complete=False."""
        pos = PositionRecord.from_dict({
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.1,
            "entry_price": 50000.0,
            "margin": 5000.0,
            "position_id": 1,
            "entry_time": "2026-08-30T00:00:00Z",
        })
        port = Portfolio(cash=5000.0, active_positions={"BTC/USDT": pos})
        state = evaluate_portfolio_risk_state(port, current_prices={"BTC/USDT": 50000.0}, open_positions_risk={})

        assert state.open_risk_complete is False
        assert "BTC/USDT" in state.missing_risk_symbols


class TestValidateNewPositionRisk:
    """Unit tests for portfolio-level risk constraint validation and multi-cap scaling."""

    def _make_candidate_sizing(
        self,
        decision=RiskDecision.ALLOW,
        side="LONG",
        amount=10.0,
        margin=1000.0,
        entry_price=100.0,
        stop_distance=5.0,
        risk_amount=50.0,
        risk_pct=0.5,
    ) -> PositionSizingResult:
        stop_loss_price = entry_price - stop_distance if side == "LONG" else entry_price + stop_distance
        take_profit_price = entry_price + stop_distance * 2 if side == "LONG" else entry_price - stop_distance * 2
        levels = StopLevels(
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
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
            side=side,
            stop_levels=levels,
            risk_amount=risk_amount,
            risk_pct=risk_pct,
            reasons=(RiskReason.OK.value,),
        )

    def _make_clean_portfolio_state(
        self,
        portfolio_cash=5000.0,
        total_equity=10000.0,
        open_margin=5000.0,
        open_risk_amount=200.0,
        open_risk_pct=2.0,
        long_exposure=2500.0,
        short_exposure=2500.0,
        daily_loss_pct=0.0,
    ) -> PortfolioRiskState:
        return PortfolioRiskState(
            portfolio_cash=portfolio_cash,
            total_equity=total_equity,
            open_margin=open_margin,
            open_risk_amount=open_risk_amount,
            open_risk_pct=open_risk_pct,
            open_risk_complete=True,
            missing_risk_symbols=(),
            valuation_complete=True,
            missing_price_symbols=(),
            daily_loss_available=True,
            daily_pnl=0.0,
            daily_loss_pct=daily_loss_pct,
            daily_realized_pnl=0.0,
            current_unrealized_pnl=0.0,
            long_exposure=long_exposure,
            short_exposure=short_exposure,
            gross_exposure=long_exposure + short_exposure,
            net_exposure=abs(long_exposure - short_exposure),
            active_position_count=2,
        )

    def test_side_mismatch_blocks_entry(self):
        state = self._make_clean_portfolio_state()
        cand = self._make_candidate_sizing(side="LONG")
        res = validate_new_position_risk(cand, "ETH/USDT", state, side="SHORT")
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_SIDE_MISMATCH.value,)

    def test_incomplete_valuation_blocks_entry(self):
        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=200.0,
            open_risk_pct=2.0,
            open_risk_complete=True,
            missing_risk_symbols=(),
            valuation_complete=False,  # Incomplete!
            missing_price_symbols=("BTC/USDT",),
            daily_loss_available=True,
            daily_pnl=0.0,
            daily_loss_pct=0.0,
            daily_realized_pnl=0.0,
            current_unrealized_pnl=0.0,
            long_exposure=2500.0,
            short_exposure=2500.0,
            gross_exposure=5000.0,
            net_exposure=0.0,
            active_position_count=1,
        )
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "ETH/USDT", state)
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_PORTFOLIO_VALUATION_INCOMPLETE.value,)

    def test_unavailable_daily_baseline_blocks_entry(self):
        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=200.0,
            open_risk_pct=2.0,
            open_risk_complete=True,
            missing_risk_symbols=(),
            valuation_complete=True,
            missing_price_symbols=(),
            daily_loss_available=False,  # No baseline!
            daily_pnl=None,
            daily_loss_pct=0.0,
            daily_realized_pnl=0.0,
            current_unrealized_pnl=0.0,
            long_exposure=2500.0,
            short_exposure=2500.0,
            gross_exposure=5000.0,
            net_exposure=0.0,
            active_position_count=1,
        )
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "ETH/USDT", state)
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_DAILY_BASELINE_UNAVAILABLE.value,)

    def test_daily_loss_limit_kill_switch_blocks_entry(self):
        cfg = RiskConfig(max_daily_loss_pct=3.0)
        state = self._make_clean_portfolio_state(daily_loss_pct=3.5)
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "ETH/USDT", state, cfg)
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,)

    def test_missing_open_position_risk_blocks_entry(self):
        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=0.0,
            open_risk_pct=0.0,
            open_risk_complete=False,  # Missing open stop data!
            missing_risk_symbols=("BTC/USDT",),
            valuation_complete=True,
            missing_price_symbols=(),
            daily_loss_available=True,
            daily_pnl=0.0,
            daily_loss_pct=0.0,
            daily_realized_pnl=0.0,
            current_unrealized_pnl=0.0,
            long_exposure=2500.0,
            short_exposure=2500.0,
            gross_exposure=5000.0,
            net_exposure=0.0,
            active_position_count=1,
        )
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "ETH/USDT", state)
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_MISSING_OPEN_POSITION_RISK_DATA.value,)

    def test_gross_exposure_cap_and_hedge_policy(self):
        """Counter-directional positions reduce net exposure but cannot bypass the gross exposure cap."""
        cfg = RiskConfig(max_gross_exposure_pct=100.0, max_directional_exposure_pct=75.0)
        # Case 1: 7,000 LONG exposure out of 10,000 equity (70% gross). Adding 2,000 SHORT hedge is ALLOWED.
        state1 = self._make_clean_portfolio_state(
            portfolio_cash=3000.0,
            total_equity=10000.0,
            open_margin=7000.0,
            long_exposure=7000.0,
            short_exposure=0.0,
        )
        cand_short = self._make_candidate_sizing(side="SHORT", margin=2000.0, amount=20.0)
        res1 = validate_new_position_risk(cand_short, "ETH/USDT", state1, cfg)
        assert res1.decision is RiskDecision.ALLOW

        # Case 2: Already at 10,000 gross exposure (100%). Adding even a SHORT hedge is BLOCKED by gross cap.
        state2 = self._make_clean_portfolio_state(
            portfolio_cash=0.0,
            total_equity=10000.0,
            open_margin=10000.0,
            long_exposure=10000.0,
            short_exposure=0.0,
        )
        res2 = validate_new_position_risk(cand_short, "ETH/USDT", state2, cfg)
        assert res2.decision is RiskDecision.BLOCK
        assert res2.reasons == (RiskReason.BLOCK_GROSS_EXPOSURE_EXCEEDED.value,)

    def test_multi_constraint_most_restrictive_binding_cap(self):
        """When gross cap and open risk cap both bind, the most restrictive cap wins and all fields are consistent."""
        cfg = RiskConfig(max_gross_exposure_pct=100.0, max_portfolio_risk_pct=6.0)
        # Total equity = 10,000 USDT.
        # Current gross = 9,000 USDT -> Remaining gross capacity = 1,000 USDT margin (10 units @ 100).
        # Current open risk = 580 USDT -> Remaining risk capacity = 20 USDT (4 units @ stop distance 5.0).
        # Risk cap (4 units / 400 margin) is MORE restrictive than gross cap (10 units / 1000 margin).
        state = self._make_clean_portfolio_state(
            portfolio_cash=1000.0,
            total_equity=10000.0,
            open_margin=9000.0,
            open_risk_amount=580.0,
            open_risk_pct=5.8,
            long_exposure=4500.0,
            short_exposure=4500.0,
        )
        cand = self._make_candidate_sizing(
            margin=2000.0, amount=20.0, entry_price=100.0, stop_distance=5.0, risk_amount=100.0
        )
        res = validate_new_position_risk(cand, "SOL/USDT", state, cfg)

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 4.0        # 20 USDT remaining risk / 5.0 stop distance
        assert res.margin == 400.0      # 4 * 100
        assert res.risk_amount == 20.0  # 4 * 5.0
        assert res.risk_pct == 0.2      # 20 / 10000
        assert res.reasons == (RiskReason.REDUCED_BY_PORTFOLIO_RISK_CAP.value,)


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
            side="LONG",
            stop_levels=None,
            risk_amount=100.0,
            risk_pct=1.0,
            reasons=(RiskReason.OK.value,),
        )
        d = res.to_dict()
        assert d["decision"] == "ALLOW"
        assert d["amount"] == 10.0
        assert d["margin"] == 1000.0
        assert d["side"] == "LONG"
        assert d["stop_levels"] is None
        assert d["reasons"] == ["OK"]

    def test_open_position_risk_input_serialization(self):
        r = OpenPositionRiskInput("BTC/USDT", "LONG", 48000.0)
        d = r.to_dict()
        assert d["symbol"] == "BTC/USDT"
        assert d["side"] == "LONG"
        assert d["stop_loss_price"] == 48000.0

    def test_portfolio_risk_state_serialization(self):
        state = PortfolioRiskState(
            portfolio_cash=5000.0,
            total_equity=10000.0,
            open_margin=5000.0,
            open_risk_amount=200.0,
            open_risk_pct=2.0,
            open_risk_complete=True,
            missing_risk_symbols=(),
            valuation_complete=True,
            missing_price_symbols=(),
            daily_loss_available=True,
            daily_pnl=0.0,
            daily_loss_pct=0.0,
            daily_realized_pnl=0.0,
            current_unrealized_pnl=0.0,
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
        assert d["open_risk_complete"] is True
        assert d["valuation_complete"] is True
