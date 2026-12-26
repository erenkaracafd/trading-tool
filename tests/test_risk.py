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
        assert cfg.max_risk_per_trade_pct == 0.5
        assert cfg.atr_stop_multiplier == 2.0
        assert cfg.take_profit_risk_multiplier is None
        assert cfg.min_stop_distance_pct == 0.5
        assert cfg.max_stop_distance_pct == 8.0
        assert cfg.min_risk_reward_ratio == 1.5
        assert cfg.max_daily_loss_pct == 5.0
        assert cfg.max_portfolio_risk_pct == 6.0
        assert cfg.max_gross_exposure_pct == 150.0
        assert cfg.max_directional_exposure_pct == 150.0
        assert cfg.margin_leverage == 1.5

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

    def test_short_extreme_tp_flooring_recomputes_actual_rr_and_distance(self):
        """When SHORT take-profit hits 0.0, actual distance, percentage, and R:R are recomputed consistently."""
        # entry = 10.0, ATR = 2.0, multiplier = 2.0 -> stop_distance = 1.0 (clamped 10% max of 10 = 1.0).
        # take_profit_multiplier = 15.0 -> raw tp distance = 15.0 -> raw tp price = -5.0 -> floored to 0.0.
        levels = calculate_atr_stop_levels(
            side="SHORT",
            entry_price=10.0,
            atr=2.0,
            atr_multiplier=2.0,
            take_profit_multiplier=15.0,
            min_stop_pct=0.5,
            max_stop_pct=10.0,
        )
        assert levels.entry_price == 10.0
        assert levels.stop_loss_price == 11.0
        assert levels.stop_distance == 1.0
        assert levels.take_profit_price == 0.0
        assert levels.take_profit_distance == 10.0  # actual distance to 0.0
        assert levels.take_profit_pct == 100.0
        assert levels.risk_reward_ratio == 10.0  # 10.0 / 1.0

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
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            take_profit_risk_multiplier=2.0,
        )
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

    def test_reduce_sizing_when_required_margin_exceeds_available_cash(self):
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            min_stop_distance_pct=0.5,
        )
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
        cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,
            atr_stop_multiplier=2.0,
            max_allocation_per_trade=500.0,
        )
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


class TestOpenPositionRiskInputValidation:
    """Strict construction validation for OpenPositionRiskInput."""

    def test_valid_input(self):
        r = OpenPositionRiskInput("BTC/USDT", "LONG", 48000.0)
        assert r.symbol == "BTC/USDT"
        assert r.side == "LONG"
        assert r.stop_loss_price == 48000.0

    @pytest.mark.parametrize("bad_sym", ["", "   ", None, 123])
    def test_invalid_symbol_raises_value_error(self, bad_sym):
        with pytest.raises(ValueError):
            OpenPositionRiskInput(bad_sym, "LONG", 48000.0)

    @pytest.mark.parametrize("bad_side", ["BUY", "SELL", "long", "", None])
    def test_invalid_side_raises_value_error(self, bad_side):
        with pytest.raises(ValueError):
            OpenPositionRiskInput("BTC/USDT", bad_side, 48000.0)

    @pytest.mark.parametrize("bad_stop", [0.0, -100.0, float("nan"), float("inf"), True, "48000"])
    def test_invalid_stop_price_raises_value_error(self, bad_stop):
        with pytest.raises(ValueError):
            OpenPositionRiskInput("BTC/USDT", "LONG", bad_stop)


class TestExternalCashflowValidation:
    """Strict fail-closed input validation for net_external_cashflow_today."""

    @pytest.mark.parametrize("valid_flow", [0.0, 500.0, -250.0, 1000])
    def test_valid_external_cashflows_accepted(self, valid_flow):
        port = Portfolio(cash=10000.0, active_positions={})
        state = evaluate_portfolio_risk_state(
            port,
            starting_day_equity=10000.0,
            net_external_cashflow_today=valid_flow,
        )
        assert state.daily_pnl == -float(valid_flow)

    @pytest.mark.parametrize("bad_flow", [float("nan"), float("inf"), float("-inf"), True, "100", None])
    def test_invalid_external_cashflows_raise_value_error(self, bad_flow):
        port = Portfolio(cash=10000.0, active_positions={})
        with pytest.raises(ValueError, match="net_external_cashflow_today must be a finite number"):
            evaluate_portfolio_risk_state(
                port,
                starting_day_equity=10000.0,
                net_external_cashflow_today=bad_flow,
            )


class TestPortfolioRiskEvaluation:
    """Unit tests for evaluate_portfolio_risk_state and metadata identity verification."""

    def test_total_equity_matches_portfolio_total_value_accounting(self):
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

    def test_metadata_side_mismatch_fails_closed_and_does_not_zero_risk(self):
        """When risk metadata side contradicts position side, mark incomplete and do not evaluate zero risk."""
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
        # Metadata erroneously marked SHORT with stop 55,000 (which would evaluate to 0 in wrong formula)
        risk_input = {"BTC/USDT": OpenPositionRiskInput("BTC/USDT", "SHORT", 55000.0)}

        state = evaluate_portfolio_risk_state(
            port,
            current_prices={"BTC/USDT": 50000.0},
            open_positions_risk=risk_input,
            starting_day_equity=10000.0,
        )

        assert state.open_risk_complete is False
        assert "BTC/USDT" in state.missing_risk_symbols

    def test_metadata_dict_key_symbol_mismatch_raises_value_error(self):
        """Dict key differing from OpenPositionRiskInput.symbol is rejected."""
        port = Portfolio(cash=5000.0, active_positions={})
        bad_dict = {"BTC/USDT": OpenPositionRiskInput("ETH/USDT", "SHORT", 3000.0)}
        with pytest.raises(ValueError, match="does not match risk input symbol"):
            evaluate_portfolio_risk_state(port, open_positions_risk=bad_dict)

    def test_metadata_duplicate_list_symbols_raises_value_error(self):
        """Duplicate risk inputs for the same symbol in a list/tuple are rejected."""
        port = Portfolio(cash=5000.0, active_positions={})
        dup_list = [
            OpenPositionRiskInput("BTC/USDT", "LONG", 48000.0),
            OpenPositionRiskInput("BTC/USDT", "LONG", 45000.0),
        ]
        with pytest.raises(ValueError, match="Duplicate risk input"):
            evaluate_portfolio_risk_state(port, open_positions_risk=dup_list)

    def test_empty_portfolio_contract(self):
        """Empty portfolio is fully complete without price or stop requirements."""
        port = Portfolio(cash=10000.0, active_positions={})
        state = evaluate_portfolio_risk_state(port, starting_day_equity=10000.0)

        assert state.active_position_count == 0
        assert state.valuation_complete is True
        assert state.open_risk_complete is True
        assert state.open_risk_amount == 0.0
        assert state.open_risk_pct == 0.0
        assert state.gross_exposure == 0.0
        assert state.net_exposure == 0.0


class TestValidateNewPositionRisk:
    """Unit tests for portfolio-level risk constraint validation, cash revalidation, and multi-cap scaling."""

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

    def test_current_available_cash_revalidation_reduces_stale_candidate(self):
        """Validator re-checks current portfolio cash and reduces margin if sizing exceeded current cash."""
        # Candidate was sized when cash was 5,000 USDT (wants 1,000 USDT margin).
        # Current portfolio state now only has 400 USDT free cash.
        state = self._make_clean_portfolio_state(portfolio_cash=400.0)
        cand = self._make_candidate_sizing(margin=1000.0, amount=10.0, entry_price=100.0, stop_distance=5.0)
        res = validate_new_position_risk(cand, "SOL/USDT", state)

        assert res.decision is RiskDecision.REDUCE
        assert res.margin == 400.0
        assert res.amount == 4.0   # 400 / 100
        assert res.risk_amount == 20.0  # 4 * 5.0
        assert res.risk_pct == 0.2  # 20 / 10000
        assert res.reasons == (RiskReason.REDUCED_BY_AVAILABLE_CASH.value,)

    def test_zero_available_cash_blocks_entry(self):
        state = self._make_clean_portfolio_state(portfolio_cash=0.0)
        cand = self._make_candidate_sizing(margin=1000.0)
        res = validate_new_position_risk(cand, "SOL/USDT", state)

        assert res.decision is RiskDecision.BLOCK
        assert res.margin == 0.0
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_INSUFFICIENT_CASH.value,)

    def test_invalid_portfolio_state_numbers_raise_or_block(self):
        """Invalid numeric values (NaN / bool) in PortfolioRiskState raise ValueError at construction."""
        with pytest.raises(ValueError, match="total_equity must be a non-negative finite number"):
            PortfolioRiskState(
                portfolio_cash=5000.0,
                total_equity=float("nan"),  # NaN!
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
                long_exposure=2500.0,
                short_exposure=2500.0,
                gross_exposure=5000.0,
                net_exposure=0.0,
                active_position_count=2,
            )

        # Non-positive total equity state blocks validation
        bad_equity_state = self._make_clean_portfolio_state(total_equity=0.0)
        cand = self._make_candidate_sizing()
        res = validate_new_position_risk(cand, "SOL/USDT", bad_equity_state)
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_INVALID_PORTFOLIO_RISK_STATE.value,)

    def test_cash_reduction_followed_by_tighter_open_risk_cap(self):
        """When cash reduces candidate to 600 margin, but open risk budget allows only 400 margin, risk cap binds."""
        cfg = RiskConfig(max_portfolio_risk_pct=6.0)
        # Equity = 10,000 USDT. Max risk = 600 USDT. Open risk = 580 USDT -> remaining risk capacity = 20 USDT.
        # Cash = 600 USDT (allows 6 units @ 100 = 30 USDT risk).
        # Risk cap allows 4 units (4 * 5.0 = 20 USDT risk / 400 margin) -> tighter than cash cap!
        state = self._make_clean_portfolio_state(
            portfolio_cash=600.0,
            total_equity=10000.0,
            open_risk_amount=580.0,
            open_risk_pct=5.8,
        )
        cand = self._make_candidate_sizing(
            margin=1000.0, amount=10.0, entry_price=100.0, stop_distance=5.0, risk_amount=50.0
        )
        res = validate_new_position_risk(cand, "SOL/USDT", state, cfg)

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 4.0
        assert res.margin == 400.0
        assert res.risk_amount == 20.0
        assert res.risk_pct == 0.2
        assert res.reasons == (RiskReason.REDUCED_BY_PORTFOLIO_RISK_CAP.value,)

    def test_side_mismatch_blocks_entry(self):
        state = self._make_clean_portfolio_state()
        cand = self._make_candidate_sizing(side="LONG")
        res = validate_new_position_risk(cand, "ETH/USDT", state, side="SHORT")
        assert res.decision is RiskDecision.BLOCK
        assert res.reasons == (RiskReason.BLOCK_SIDE_MISMATCH.value,)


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
        assert d["active_position_count"] == 2
        assert d["open_risk_complete"] is True
        assert d["valuation_complete"] is True


class TestPrecisionAndLotSizing:
    """Unit tests for multi-asset lot sizing, step size quantization, and min notional rules (Phase 2D3)."""

    def test_infer_asset_class(self):
        from trade_tool.risk.models import AssetClass
        from trade_tool.risk.precision import infer_asset_class

        assert infer_asset_class("BTC/USDT") is AssetClass.CRYPTO
        assert infer_asset_class("ETH/BTC") is AssetClass.CRYPTO
        assert infer_asset_class("AAPL") is AssetClass.EQUITY
        assert infer_asset_class("MSFT") is AssetClass.EQUITY

        with pytest.raises(ValueError):
            infer_asset_class("")

    def test_quantize_amount_down(self):
        from trade_tool.risk.precision import quantize_amount_down

        assert quantize_amount_down(12.85, 1.0) == 12.0
        assert quantize_amount_down(0.95, 1.0) == 0.0
        assert quantize_amount_down(0.123456, 0.001) == 0.123
        assert quantize_amount_down(0.123999, 0.001) == 0.123
        assert quantize_amount_down(0.0005, 0.001) == 0.0

        with pytest.raises(ValueError):
            quantize_amount_down(10.0, 0.0)

        with pytest.raises(ValueError):
            quantize_amount_down(10.0, -1.0)

    def _make_candidate(self, amount=12.5, margin=1875.0, entry_price=150.0, stop_distance=6.0, side="LONG"):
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
            decision=RiskDecision.ALLOW,
            amount=amount,
            margin=margin,
            side=side,
            stop_levels=levels,
            risk_amount=amount * stop_distance,
            risk_pct=(amount * stop_distance / 10000.0) * 100,
            reasons=(RiskReason.OK.value,),
        )

    def test_equity_integer_lot_sizing_reduces_fractional_shares(self):
        """Equity position of 12.5 shares @ $150 is floored to 12 whole shares."""
        from trade_tool.risk.precision import apply_asset_precision_and_limits

        cand = self._make_candidate(amount=12.5, entry_price=150.0, stop_distance=6.0)
        res = apply_asset_precision_and_limits(cand, "AAPL", portfolio_equity=10000.0)

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 12.0
        assert res.margin == 1800.0  # 12 * 150
        assert res.risk_amount == 72.0  # 12 * 6.0
        assert res.risk_pct == 0.72  # 72 / 10000 * 100
        assert res.reasons == (RiskReason.REDUCED_BY_STEP_SIZE_ROUNDING.value,)

    def test_equity_integer_lot_floored_to_zero_blocks_entry(self):
        """Equity position of 0.8 shares is floored to 0 shares -> BLOCK_LOT_SIZE_ZERO."""
        from trade_tool.risk.precision import apply_asset_precision_and_limits

        cand = self._make_candidate(amount=0.8, entry_price=150.0)
        res = apply_asset_precision_and_limits(cand, "AAPL", portfolio_equity=10000.0)

        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_LOT_SIZE_ZERO.value,)

    def test_crypto_step_size_quantization(self):
        """Crypto candidate with fractional step size is rounded down cleanly."""
        from trade_tool.risk.precision import apply_asset_precision_and_limits

        cand = self._make_candidate(amount=0.123456, entry_price=50000.0, stop_distance=2000.0)
        # default crypto step size = 0.0001 -> amount becomes 0.1234
        res = apply_asset_precision_and_limits(cand, "BTC/USDT", portfolio_equity=10000.0)

        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 0.1234
        assert res.margin == 6170.0  # 0.1234 * 50000
        assert math.isclose(res.risk_amount, 246.8, rel_tol=1e-9)  # 0.1234 * 2000
        assert res.reasons == (RiskReason.REDUCED_BY_STEP_SIZE_ROUNDING.value,)

    def test_crypto_min_notional_filter_blocks_sub_threshold_trade(self):
        """Crypto trade value below 10 USDT min notional -> BLOCK_MIN_NOTIONAL."""
        from trade_tool.risk.precision import apply_asset_precision_and_limits

        # 0.0001 BTC @ 50000 price = 5.0 USDT margin < 10.0 USDT min notional
        cand = self._make_candidate(amount=0.0001, entry_price=50000.0, stop_distance=2000.0)
        res = apply_asset_precision_and_limits(cand, "BTC/USDT", portfolio_equity=10000.0)

        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.margin == 0.0
        assert res.reasons == (RiskReason.BLOCK_MIN_NOTIONAL.value,)


class TestRiskEngine:
    """Unit tests for the integrated RiskEngine orchestrator (Phase 2D4)."""

    def test_evaluate_entry_standard_allow(self):
        from trade_tool.risk.engine import RiskEngine

        engine = RiskEngine()
        port = Portfolio(cash=10000.0, active_positions={})
        res = engine.evaluate_entry(
            symbol="BTC/USDT",
            side="LONG",
            entry_price=50000.0,
            atr=1000.0,
            portfolio=port,
            starting_day_equity=10000.0,
        )

        assert res.decision is RiskDecision.ALLOW
        assert res.side == "LONG"
        assert res.stop_levels is not None
        assert res.stop_levels.stop_loss_price == 48000.0
        assert res.stop_levels.take_profit_price is None  # Phase 1: no fixed take-profit
        assert res.amount > 0
        assert res.margin > 0
        assert res.risk_pct <= 1.0

    def test_evaluate_entry_equity_integer_shares_quantization(self):
        from trade_tool.risk.engine import RiskEngine

        engine = RiskEngine(RiskConfig(max_risk_per_trade_pct=1.0))
        port = Portfolio(cash=10000.0, active_positions={})
        res = engine.evaluate_entry(
            symbol="AAPL",
            side="LONG",
            entry_price=150.0,
            atr=3.0,
            portfolio=port,
            starting_day_equity=10000.0,
        )

        # 1% risk on 10,000 = 100 risk. Stop dist = 6.0 (2*ATR) -> amount = 16.666 -> floored to 16.0
        assert res.decision is RiskDecision.REDUCE
        assert res.amount == 16.0
        assert res.margin == 2400.0
        assert res.risk_amount == 96.0  # 16 * 6.0
        assert res.risk_pct == 0.96

    def test_evaluate_entry_blocks_when_daily_loss_limit_exceeded(self):
        from trade_tool.risk.engine import RiskEngine

        engine = RiskEngine(RiskConfig(max_daily_loss_pct=3.0))
        # Start day at 10,000, realized loss today 400 (4% > 3%) -> kill switch
        port = Portfolio(cash=9600.0, active_positions={})
        res = engine.evaluate_entry(
            symbol="BTC/USDT",
            side="LONG",
            entry_price=50000.0,
            atr=1000.0,
            portfolio=port,
            starting_day_equity=10000.0,
            realized_pnl_today=-400.0,
        )

        assert res.decision is RiskDecision.BLOCK
        assert res.amount == 0.0
        assert res.reasons == (RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,)
