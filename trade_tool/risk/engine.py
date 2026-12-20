"""Trade Tool — Deterministic Risk Engine orchestrator (Phase 2D4)."""

from __future__ import annotations

from typing import Optional, Union

from trade_tool.models import Portfolio
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import (
    AssetClass,
    OpenPositionRiskInput,
    PortfolioRiskState,
    PositionSizingResult,
)
from trade_tool.risk.portfolio import (
    evaluate_portfolio_risk_state,
    validate_new_position_risk,
)
from trade_tool.risk.precision import (
    apply_asset_precision_and_limits,
    infer_asset_class,
    normalize_asset_class,
)
from trade_tool.risk.sizing import calculate_risk_budget_sizing


class RiskEngine:
    """Deterministic, provider-independent risk engine orchestrator.

    Integrates:
    1. Risk-budget position sizing based on portfolio equity and ATR volatility
    2. Portfolio-level constraints (daily loss kill switch, open risk cap, gross exposure, directional balance)
    3. Multi-asset precision rules (integer share lots for equity, step-size quantization & min-notional for crypto)
    """

    def __init__(self, config: Optional[RiskConfig] = None):
        self.config = config or RiskConfig()

    def margin_leverage_for(
        self,
        symbol: str,
        asset_class: Optional[Union[AssetClass, str]] = None,
    ) -> float:
        """Margin leverage for a new position in ``symbol``.

        Crypto positions use isolated margin at ``config.margin_leverage``;
        every other (or unresolvable) asset class is cash-funded at 1.0.
        """
        if asset_class is not None:
            ac = normalize_asset_class(asset_class)
        else:
            try:
                ac = infer_asset_class(symbol)
            except ValueError:
                ac = None
        return self.config.margin_leverage if ac is AssetClass.CRYPTO else 1.0

    def evaluate_entry(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        atr: float,
        portfolio: Portfolio,
        current_prices: Optional[dict[str, float]] = None,
        open_positions_risk: Optional[Union[dict[str, OpenPositionRiskInput], list[OpenPositionRiskInput], tuple[OpenPositionRiskInput, ...]]] = None,
        starting_day_equity: Optional[float] = None,
        net_external_cashflow_today: float = 0.0,
        step_size: Optional[float] = None,
        min_notional: Optional[float] = None,
        max_allocation: Optional[float] = None,
        asset_class: Optional[Union[AssetClass, str]] = None,
        realized_pnl_today: Optional[float] = None,
    ) -> PositionSizingResult:
        """Evaluate a candidate trade entry through all deterministic risk gates.

        ``realized_pnl_today`` (USDT, positions closed today) drives the daily
        realized-loss kill switch; None counts as no realized PnL.
        """
        # 1. Evaluate mark-to-market portfolio risk state
        portfolio_state = evaluate_portfolio_risk_state(
            portfolio=portfolio,
            current_prices=current_prices,
            open_positions_risk=open_positions_risk,
            starting_day_equity=starting_day_equity,
            net_external_cashflow_today=net_external_cashflow_today,
            realized_pnl_today=realized_pnl_today,
        )

        leverage = self.margin_leverage_for(symbol, asset_class)

        # 2. Compute initial ATR volatility-adjusted position size from portfolio equity
        cand_sizing = calculate_risk_budget_sizing(
            side=side,
            entry_price=entry_price,
            atr=atr,
            portfolio_equity=portfolio_state.total_equity,
            available_cash=portfolio_state.portfolio_cash,
            config=self.config,
            max_allocation=max_allocation,
            leverage=leverage,
        )

        # 3. Validate against portfolio risk constraints and current cash limits
        portfolio_validated = validate_new_position_risk(
            candidate_sizing=cand_sizing,
            symbol=symbol,
            portfolio_state=portfolio_state,
            config=self.config,
            side=side,
            leverage=leverage,
        )

        # 4. Apply multi-asset precision, integer shares, and minimum notional exchange filters
        final_sizing = apply_asset_precision_and_limits(
            candidate_sizing=portfolio_validated,
            symbol=symbol,
            portfolio_equity=portfolio_state.total_equity,
            asset_class=asset_class,
            step_size=step_size,
            min_notional=min_notional,
            config=self.config,
            leverage=leverage,
        )

        return final_sizing

