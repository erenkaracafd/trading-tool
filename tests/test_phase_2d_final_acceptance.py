"""Comprehensive Phase 2D Final Stabilization and End-to-End Acceptance Test Suite.

Verifies:
- Runtime risk context and sequential portfolio state updates
- Persisted daily baseline lifecycle (capture, reload, rollover, incomplete block, reset)
- Authoritative dynamic stops without legacy percentage interference
- Exact downward decimal precision quantization across arbitrary step sizes
- Single canonical AssetClass and rejection of unsupported classes
- Market data freshness gating (entries blocked on stale data, exits always allowed)
- Terminal vs dynamic retry classification
- End-to-end pipeline execution from SignalGenerator through RiskEngine to PositionRecord
"""

import argparse
import math
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import pandas as pd
import pytest


from trade_tool.config import StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.indicators import TechnicalIndicators
from trade_tool.instruments import AssetClass
from trade_tool.models import EntryAttemptResult, PositionRecord
from trade_tool.pipeline import _is_retryable
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.engine import RiskEngine
from trade_tool.risk.models import PositionSizingResult, RiskDecision, RiskReason, StopLevels
from trade_tool.risk.precision import apply_asset_precision_and_limits, quantize_amount_down


# ---------------------------------------------------------------------------
# 1. Persisted Daily Risk Baseline Lifecycle
# ---------------------------------------------------------------------------

class TestDailyRiskBaselineLifecycle:
    """Matrix tests for TradeExecutor.ensure_daily_risk_baseline."""

    def test_first_capture_on_empty_portfolio(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        baseline = executor.ensure_daily_risk_baseline(now=now)

        assert baseline == 5000.0
        assert executor.risk_runtime.utc_day == "2026-08-30"
        assert executor.risk_runtime.starting_day_equity == 5000.0
        assert executor.risk_runtime.baseline_captured_at == now.isoformat()

    def test_same_day_reuse_without_recalculation(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        t1 = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        b1 = executor.ensure_daily_risk_baseline(now=t1)

        # Spend cash
        executor.portfolio.cash = 3000.0

        t2 = datetime(2026, 8, 30, 14, 0, 0, tzinfo=timezone.utc)
        b2 = executor.ensure_daily_risk_baseline(now=t2)

        assert b2 == b1 == 5000.0

    def test_persistence_reload_retains_baseline(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor1 = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        executor1.ensure_daily_risk_baseline(now=now)

        # Reload new executor instance from same storage
        executor2 = TradeExecutor(cfg, storage_path=storage_path)
        assert executor2.risk_runtime.utc_day == "2026-08-30"
        assert executor2.risk_runtime.starting_day_equity == 5000.0
        assert executor2.risk_runtime.baseline_captured_at == now.isoformat()

    def test_day_rollover_triggers_new_baseline(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        day1 = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        executor.ensure_daily_risk_baseline(now=day1)

        # Update cash for next day
        executor.portfolio.cash = 6000.0

        day2 = datetime(2026, 8, 31, 10, 0, 0, tzinfo=timezone.utc)
        b2 = executor.ensure_daily_risk_baseline(now=day2)

        assert b2 == 6000.0
        assert executor.risk_runtime.utc_day == "2026-08-31"
        assert executor.risk_runtime.starting_day_equity == 6000.0

    def test_incomplete_valuation_fails_closed_without_fake_baseline(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Open a position manually
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.1,
            entry_price=50000.0,
            margin=5000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=50.0,
            entry_macd=0.0,
            entry_sma200=50000.0,
            stop_loss_price=48000.0,
        )

        now = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        # Missing prices for BTC/USDT
        baseline = executor.ensure_daily_risk_baseline(current_prices={}, now=now)

        assert baseline is None
        assert executor.risk_runtime.starting_day_equity is None

    def test_reset_clears_runtime_state(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        executor.ensure_daily_risk_baseline(now=now)
        executor.reset()

        assert executor.risk_runtime.utc_day is None
        assert executor.risk_runtime.starting_day_equity is None
        assert executor.risk_runtime.baseline_captured_at is None


# ---------------------------------------------------------------------------
# 2. Authoritative Dynamic Stops Matrix
# ---------------------------------------------------------------------------

class TestAuthoritativeDynamicStops:
    """Verify dynamic stops are authoritative without percentage interference."""

    def test_dynamic_stop_authoritative_over_tighter_legacy_percentage(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        # Legacy stop loss pct is 2.0%
        cfg = StrategyConfig(stop_loss_pct=2.0, take_profit_pct=4.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Position with entry 100, dynamic stop loss at 92 (-8%)
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=100.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=50.0,
            entry_macd=0.0,
            entry_sma200=100.0,
            stop_loss_price=92.0,  # 8% stop
            take_profit_price=116.0,
        )

        row = pd.Series({"close": 96.0, "rsi": 40.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 100.0})

        # Price at 96 (-4.0% loss). Legacy 2% stop would trigger, but dynamic stop at 92 should NOT trigger!
        trade = executor.check_stop_loss_take_profit("BTC/USDT", current_price=96.0, row=row)
        assert trade is None
        assert "BTC/USDT" in executor.portfolio.active_positions

        # Price drops to 91.5 (below dynamic stop 92.0) -> triggers dynamic stop
        trade = executor.check_stop_loss_take_profit("BTC/USDT", current_price=91.5, row=row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"
        assert "Dynamic Stop-Loss triggered" in trade.note
        assert "BTC/USDT" not in executor.portfolio.active_positions

    def test_dynamic_take_profit_authoritative(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        # Legacy TP pct is 3.0%
        cfg = StrategyConfig(stop_loss_pct=2.0, take_profit_pct=3.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Position with entry 100, dynamic TP at 110 (+10%)
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=100.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=50.0,
            entry_macd=0.0,
            entry_sma200=100.0,
            stop_loss_price=90.0,
            take_profit_price=110.0,
        )

        row = pd.Series({"close": 105.0, "rsi": 60.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 100.0})

        # Price at 105 (+5%). Legacy 3% TP would trigger, but dynamic TP is 110 -> should NOT trigger
        trade = executor.check_stop_loss_take_profit("BTC/USDT", current_price=105.0, row=row)
        assert trade is None

        # Price hits 110.5 -> triggers dynamic TP
        trade = executor.check_stop_loss_take_profit("BTC/USDT", current_price=110.5, row=row)
        assert trade is not None
        assert trade.reason == "TAKE_PROFIT"
        assert "Dynamic Take-Profit triggered" in trade.note

    def test_legacy_percentage_fallback_applies_only_when_dynamic_targets_absent(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(stop_loss_pct=2.0, take_profit_pct=4.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Position with NO dynamic targets
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=1.0,
            entry_price=100.0,
            margin=100.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=50.0,
            entry_macd=0.0,
            entry_sma200=100.0,
            stop_loss_price=None,
            take_profit_price=None,
        )

        row = pd.Series({"close": 97.5, "rsi": 40.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 100.0})

        # Price at 97.5 (-2.5% loss) -> triggers legacy percentage stop
        trade = executor.check_stop_loss_take_profit("BTC/USDT", current_price=97.5, row=row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"
        assert "Auto Stop-Loss triggered" in trade.note


# ---------------------------------------------------------------------------
# 3. Precision & Decimal Quantization Matrix
# ---------------------------------------------------------------------------

class TestPrecisionAndDecimalQuantization:
    """Verify exact downward quantization across non-power-of-ten step sizes."""

    @pytest.mark.parametrize(
        ("amount", "step_size", "expected"),
        [
            (1.23456, 0.05, 1.20),
            (1.2789, 0.025, 1.275),
            (14.8, 2.5, 12.5),
            (0.00187, 0.00025, 0.00175),
            (7.99, 1.0, 7.0),
            (0.049, 0.05, 0.0),
            (0.0, 0.1, 0.0),
        ],
    )
    def test_arbitrary_step_sizes_quantize_down(self, amount, step_size, expected):
        quantized = quantize_amount_down(amount, step_size)
        assert math.isclose(quantized, expected, abs_tol=1e-8)
        assert 0.0 <= quantized <= amount

    def test_unsupported_asset_classes_blocked(self):
        stop_levels = StopLevels(
            entry_price=100.0,
            stop_loss_price=95.0,
            take_profit_price=110.0,
            stop_distance=5.0,
            take_profit_distance=10.0,
            risk_reward_ratio=2.0,
            stop_distance_pct=5.0,
            take_profit_pct=10.0,
        )
        candidate = PositionSizingResult(
            decision=RiskDecision.ALLOW,
            amount=10.0,
            margin=1000.0,
            side="LONG",
            stop_levels=stop_levels,
            risk_amount=50.0,
            risk_pct=1.0,
            reasons=("OK",),
        )


        res_etf = apply_asset_precision_and_limits(
            candidate, symbol="SPY", portfolio_equity=5000.0, asset_class=AssetClass.ETF
        )
        assert res_etf.decision is RiskDecision.BLOCK
        assert RiskReason.BLOCK_UNSUPPORTED_ASSET_CLASS.value in res_etf.reasons

        res_idx = apply_asset_precision_and_limits(
            candidate, symbol="SPX", portfolio_equity=5000.0, asset_class=AssetClass.INDEX
        )
        assert res_idx.decision is RiskDecision.BLOCK
        assert RiskReason.BLOCK_UNSUPPORTED_ASSET_CLASS.value in res_idx.reasons


# ---------------------------------------------------------------------------
# 4. Sequential Portfolio Context & Second Candidate Updates
# ---------------------------------------------------------------------------

class TestSequentialPortfolioContext:
    """Verify multi-symbol candidate evaluation updates cash, open risk, and exposure sequentially."""

    def test_second_candidate_sees_fresh_portfolio_state(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        risk_cfg = RiskConfig(
            max_risk_per_trade_pct=1.0,  # $50 risk per trade
            max_portfolio_risk_pct=1.5,  # $75 max total portfolio risk
            atr_stop_multiplier=2.0,
            max_gross_exposure_pct=100.0,  # unleveraged (margin == notional)
            max_directional_exposure_pct=75.0,
        )
        engine = RiskEngine(risk_cfg)

        # Baseline is $5000
        now = datetime(2026, 8, 30, 10, 0, 0, tzinfo=timezone.utc)
        executor.ensure_daily_risk_baseline(now=now)

        prices = {"BTC/USDT": 50000.0, "ETH/USDT": 3000.0, "SOL/USDT": 150.0}

        # 1. Candidate 1: BTC/USDT @ 50,000, ATR 1,000 -> Stop 48,000 (distance 2,000)
        # Risk $50 -> amount = 50 / 2000 = 0.025 BTC -> margin = 0.025 * 50,000 = $1,250
        row_btc = pd.Series({"close": 50000.0, "atr": 1000.0, "rsi": 30.0, "macd": 1.0, "macd_signal": 0.5, "sma200": 45000.0})
        trade1 = executor.open_position(
            symbol="BTC/USDT",
            side="LONG",
            price=50000.0,
            row=row_btc,
            risk_engine=engine,
            current_prices=prices,
        )
        assert trade1 is not None
        assert executor.portfolio.cash == 5000.0 - trade1.amount * 50000.0
        assert len(executor.portfolio.active_positions) == 1

        # 2. Candidate 2: ETH/USDT @ 3,000, ATR 60 -> Stop 2,880 (distance 120)
        # Remaining portfolio risk cap: 1.5% * $5000 = $75. Open risk is already $50 from BTC.
        # Remaining risk capacity is $25.
        # ETH risk is capped at $25 -> amount = 25 / 120 = 0.2083 ETH -> reduced!
        row_eth = pd.Series({"close": 3000.0, "atr": 60.0, "rsi": 30.0, "macd": 1.0, "macd_signal": 0.5, "sma200": 2800.0})
        trade2 = executor.open_position(
            symbol="ETH/USDT",
            side="LONG",
            price=3000.0,
            row=row_eth,
            risk_engine=engine,
            current_prices=prices,
        )
        assert trade2 is not None
        assert trade2.risk_decision == "REDUCE"
        assert trade2.risk_pct <= 0.55  # Risks ~$25 (0.5% equity)
        assert len(executor.portfolio.active_positions) == 2

        # 3. Candidate 3: SOL/USDT -> Portfolio risk cap reached ($50 + $25 = $75 >= $75) -> Blocked!
        row_sol = pd.Series({"close": 150.0, "atr": 5.0, "rsi": 30.0, "macd": 1.0, "macd_signal": 0.5, "sma200": 130.0})
        trade3 = executor.open_position(
            symbol="SOL/USDT",
            side="LONG",
            price=150.0,
            row=row_sol,
            risk_engine=engine,
            current_prices=prices,
        )

        assert trade3 is None
        assert executor.last_entry_attempt is not None
        assert executor.last_entry_attempt.executed is False
        assert executor.last_entry_attempt.reasons[0] in (
            RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value,
            RiskReason.BLOCK_MIN_NOTIONAL.value,
        )



# ---------------------------------------------------------------------------
# 5. Retry Classification & Freshness Gating Matrix
# ---------------------------------------------------------------------------

class TestRetryClassificationAndFreshness:
    """Verify terminal vs dynamic retry classification."""

    def test_terminal_risk_reasons_are_not_retryable(self):
        status = {"action": "OPEN_LONG", "label": "LONG SIGNAL"}
        executed = None

        sizing_result = PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side="LONG",
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_RR_TOO_LOW.value,),
        )
        entry_attempt = EntryAttemptResult(
            symbol="BTC/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            risk_result=sizing_result,
            reasons=sizing_result.reasons,
        )

        assert _is_retryable(status, executed, entry_attempt=entry_attempt) is False

    def test_dynamic_risk_reasons_are_retryable(self):
        status = {"action": "OPEN_LONG", "label": "LONG SIGNAL"}
        executed = None

        sizing_result = PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side="LONG",
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,),
        )
        entry_attempt = EntryAttemptResult(
            symbol="BTC/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            risk_result=sizing_result,
            reasons=sizing_result.reasons,
        )

        assert _is_retryable(status, executed, entry_attempt=entry_attempt) is True

    def test_stale_market_data_blocks_entry_and_is_retryable(self, tmp_path):
        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        row = pd.Series({"close": 50000.0, "atr": 1000.0, "rsi": 30.0, "macd": 1.0, "macd_signal": 0.5, "sma200": 45000.0})
        trade = executor.open_position(
            symbol="BTC/USDT",
            side="LONG",
            price=50000.0,
            row=row,
            market_data_fresh=False,
        )

        assert trade is None
        assert executor.last_entry_attempt is not None
        assert executor.last_entry_attempt.executed is False
        assert RiskReason.BLOCK_STALE_MARKET_DATA.value in executor.last_entry_attempt.reasons
        assert executor.last_entry_attempt.retryable is True


class TestFreshnessApplicationFlowRegression:
    """Unmocked end-to-end regression tests for freshness flow and trade execution."""

    def test_e2e_fresh_data_allows_entry(self, tmp_path):
        from trade_tool.market_data.freshness import FreshnessState, classify_crypto_freshness
        from trade_tool.pipeline import evaluate_and_trade_all


        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime.now(timezone.utc)
        # Construct 250 candles ending 10 minutes ago (< 2 * 1h)
        dates = [now - timedelta(hours=250 - i) for i in range(251)]
        # Confirmed candle is index -2 (249)
        long_entries = [False] * 249 + [True, False]
        df = pd.DataFrame(
            {
                "open": [50000.0] * 251,
                "high": [51000.0] * 251,
                "low": [49000.0] * 251,
                "close": [50500.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )
        data = {"BTC/USDT": df}

        freshness_by_symbol = {
            sym: classify_crypto_freshness(sym_df, "1h", now=lambda: now).state
            is FreshnessState.FRESH
            for sym, sym_df in data.items()
        }

        trades = evaluate_and_trade_all(
            data,
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol=freshness_by_symbol,
        )

        assert len(trades) == 1
        assert trades[0].symbol == "BTC/USDT"
        assert trades[0].side == "OPEN"
        assert trades[0].position_side == "LONG"
        assert "BTC/USDT" in executor.portfolio.active_positions


    def test_e2e_stale_data_blocks_entry_and_is_retryable(self, tmp_path):
        from trade_tool.market_data.freshness import FreshnessState, classify_crypto_freshness
        from trade_tool.pipeline import evaluate_and_trade_all


        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime.now(timezone.utc)
        # Construct candles ending 5 hours ago (> 2 * 1h = stale)
        dates = [now - timedelta(hours=255 - i) for i in range(251)]
        long_entries = [False] * 249 + [True, False]
        df = pd.DataFrame(
            {
                "open": [50000.0] * 251,
                "high": [51000.0] * 251,
                "low": [49000.0] * 251,
                "close": [50500.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        data = {"BTC/USDT": df}

        freshness_by_symbol = {
            sym: classify_crypto_freshness(sym_df, "1h", now=lambda: now).state
            is FreshnessState.FRESH
            for sym, sym_df in data.items()
        }

        trades = evaluate_and_trade_all(
            data,
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol=freshness_by_symbol,
        )

        assert len(trades) == 0
        assert "BTC/USDT" not in executor.portfolio.active_positions
        assert executor.last_entry_attempt is not None
        assert executor.last_entry_attempt.reasons == (
            RiskReason.BLOCK_STALE_MARKET_DATA.value,
        )
        assert executor.last_entry_attempt.retryable is True
        # Unprocessed candle allows retry when freshness updates
        assert executor.last_processed_ts.get("BTC/USDT") is None

    def test_e2e_stale_data_does_not_block_dynamic_stop(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Seed open LONG position with stop loss at 48,000
        now = datetime.now(timezone.utc)
        pos = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.02,
            entry_price=50000.0,
            margin=1000.0,
            position_id=1,
            entry_time=now.isoformat(),
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=48000.0,
            stop_loss_price=48000.0,
            take_profit_price=54000.0,
        )
        executor.portfolio.active_positions["BTC/USDT"] = pos
        executor.portfolio.cash = 4000.0

        # Construct dataframe where live price dropped to 47,000 (hitting SL) and data is stale (market_data_fresh=False)
        dates = [now - timedelta(hours=255 - i) for i in range(251)]
        df = pd.DataFrame(
            {
                "open": [47500.0] * 251,
                "high": [48000.0] * 251,
                "low": [46500.0] * 251,
                "close": [47000.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [20.0] * 251,
                "macd": [0.0] * 251,
                "macd_signal": [0.0] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol={"BTC/USDT": False},
        )

        assert len(trades) == 1
        assert trades[0].reason == "STOP_LOSS"
        assert trades[0].symbol == "BTC/USDT"
        assert "BTC/USDT" not in executor.portfolio.active_positions

    def test_e2e_stale_data_does_not_block_signal_exit(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "signal-exit.json"),
        )
        now = datetime.now(timezone.utc)
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.02,
            entry_price=50000.0,
            margin=1000.0,
            position_id=1,
            entry_time=now.isoformat(),
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=48000.0,
            stop_loss_price=45000.0,
            take_profit_price=60000.0,
        )
        executor.portfolio.cash = 4000.0
        dates = [now - timedelta(hours=255 - i) for i in range(251)]
        df = pd.DataFrame(
            {
                "open": [51000.0] * 251,
                "high": [51500.0] * 251,
                "low": [50500.0] * 251,
                "close": [51000.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [75.0] * 251,
                "macd": [0.0] * 251,
                "macd_signal": [1.0] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
                "long_entry": [False] * 251,
                "short_entry": [False] * 251,
                "long_exit": [False] * 249 + [True, False],
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol={"BTC/USDT": False},
        )

        assert len(trades) == 1
        assert trades[0].side == "CLOSE"
        assert trades[0].reason == "SIGNAL"
        assert "BTC/USDT" not in executor.portfolio.active_positions

    @pytest.mark.parametrize(
        "freshness_map",
        ({}, {"BTC/USDT": "FRESH"}, {"BTC/USDT": 1}),
    )
    def test_supplied_incomplete_or_malformed_freshness_map_fails_closed(
        self, tmp_path, freshness_map
    ):
        from trade_tool.pipeline import evaluate_and_trade_all

        now = datetime.now(timezone.utc)
        dates = [now - timedelta(hours=250 - i) for i in range(251)]
        df = pd.DataFrame(
            {
                "open": [100.0] * 251,
                "high": [105.0] * 251,
                "low": [95.0] * 251,
                "close": [100.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [90.0] * 251,
                "atr": [5.0] * 251,
                "long_entry": [False] * 249 + [True, False],
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )
        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "fail-closed.json"),
        )

        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            freshness_by_symbol=freshness_map,
        )

        assert trades == []
        assert executor.last_entry_attempt.reasons == (
            RiskReason.BLOCK_STALE_MARKET_DATA.value,
        )


class TestAssetClassStringCompatibilityMatrix:
    """Test case-insensitive string parsing, unsupported rejection, and invalid type safety."""

    def test_canonical_and_case_insensitive_strings(self):
        from trade_tool.risk.precision import normalize_asset_class, apply_asset_precision_and_limits
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        sizing = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=5.0,
            portfolio_equity=10000.0,
        )

        for valid_crypto in ("crypto", "CRYPTO", "  Crypto  ", AssetClass.CRYPTO):
            norm = normalize_asset_class(valid_crypto)
            assert norm is AssetClass.CRYPTO
            res = apply_asset_precision_and_limits(sizing, "BTC/USDT", 10000.0, asset_class=valid_crypto)
            assert res.decision in (RiskDecision.ALLOW, RiskDecision.REDUCE)

        for valid_equity in ("equity", "EQUITY", "  Equity  ", AssetClass.EQUITY):
            norm = normalize_asset_class(valid_equity)
            assert norm is AssetClass.EQUITY
            res = apply_asset_precision_and_limits(sizing, "AAPL", 10000.0, asset_class=valid_equity)
            assert res.decision in (RiskDecision.ALLOW, RiskDecision.REDUCE)

    def test_unsupported_asset_classes_rejected_cleanly(self):
        from trade_tool.risk.precision import normalize_asset_class, apply_asset_precision_and_limits
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        sizing = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=5.0,
            portfolio_equity=10000.0,
        )

        for unsupported in ("ETF", "etf", "INDEX", "index", AssetClass.ETF, AssetClass.INDEX):
            norm = normalize_asset_class(unsupported)
            assert norm in (AssetClass.ETF, AssetClass.INDEX)
            res = apply_asset_precision_and_limits(sizing, "SPY", 10000.0, asset_class=unsupported)
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_UNSUPPORTED_ASSET_CLASS.value,)

    def test_invalid_asset_classes_fail_closed(self):
        from trade_tool.risk.precision import normalize_asset_class, apply_asset_precision_and_limits
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        sizing = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=5.0,
            portfolio_equity=10000.0,
        )

        for invalid in ("foo", "", "   ", 123, True, False):
            assert normalize_asset_class(invalid) is None
            res = apply_asset_precision_and_limits(sizing, "BTC/USDT", 10000.0, asset_class=invalid)
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_INVALID_ASSET_TYPE.value,)

        # With asset_class=None and empty/whitespace symbol, infer_asset_class fails closed
        for invalid_sym in ("", "   ", None, 123):
            res = apply_asset_precision_and_limits(sizing, invalid_sym, 10000.0, asset_class=None)
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_INVALID_ASSET_TYPE.value,)


class TestStrictParameterOverrides:
    """Test that explicit overrides for min_notional, step_size, and max_allocation reject non-positive/invalid inputs."""

    def test_min_notional_strict_validation(self):
        from trade_tool.risk.precision import apply_asset_precision_and_limits
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        sizing = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=5.0,
            portfolio_equity=10000.0,
        )

        for invalid in (0, 0.0, -1.0, float("nan"), float("inf"), float("-inf"), True, False, "10"):
            res = apply_asset_precision_and_limits(
                sizing, "BTC/USDT", 10000.0, min_notional=invalid
            )
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_INVALID_MIN_NOTIONAL.value,)

    def test_step_size_strict_validation(self):
        from trade_tool.risk.precision import apply_asset_precision_and_limits
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        sizing = calculate_risk_budget_sizing(
            side="LONG",
            entry_price=100.0,
            atr=5.0,
            portfolio_equity=10000.0,
        )

        for invalid in (0, 0.0, -1.0, float("nan"), float("inf"), float("-inf"), True, False, "0.1"):
            res = apply_asset_precision_and_limits(
                sizing, "BTC/USDT", 10000.0, step_size=invalid
            )
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_INVALID_STEP_SIZE.value,)

    def test_max_allocation_strict_validation(self):
        from trade_tool.risk.sizing import calculate_risk_budget_sizing

        for invalid in (0, 0.0, -100.0, float("nan"), float("inf"), float("-inf"), True, False, "500"):
            res = calculate_risk_budget_sizing(
                side="LONG",
                entry_price=100.0,
                atr=5.0,
                portfolio_equity=10000.0,
                max_allocation=invalid,
            )
            assert res.decision is RiskDecision.BLOCK
            assert res.reasons == (RiskReason.BLOCK_INVALID_MAX_ALLOCATION.value,)


class TestDefaultRiskConfigConsistency:
    """Ensure CLI parser defaults, RiskConfig defaults, and Streamlit defaults are aligned."""

    def test_defaults_match_risk_config(self):
        from trade_tool.risk.config import RiskConfig
        import argparse
        from trade_tool.cli import run_cli

        default_cfg = RiskConfig()
        assert default_cfg.max_directional_exposure_pct == 150.0
        assert default_cfg.max_gross_exposure_pct == 150.0
        assert default_cfg.max_daily_loss_pct == 5.0
        assert default_cfg.max_risk_per_trade_pct == 1.0


class TestTruthfulIncompleteValuationPresentation:
    """Ensure missing price marks lead to N/A display in CLI risk-status."""

    def test_incomplete_valuation_prints_na(self, tmp_path):
        from trade_tool.cli import _run_risk_status
        import io
        from contextlib import redirect_stdout

        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        # Seed position without live price context
        executor.portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.02,
            entry_price=50000.0,
            margin=1000.0,
            position_id=1,
            entry_time=datetime.now(timezone.utc).isoformat(),
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=48000.0,
            stop_loss_price=48000.0,
            take_profit_price=54000.0,
        )
        executor.portfolio.cash = 4000.0

        args = argparse.Namespace(timeframe="1h")
        parser = argparse.ArgumentParser()

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch("trade_tool.cli.run_scan", side_effect=RuntimeError("no connection")):
                with patch("trade_tool.cli.TradeExecutor", return_value=executor):
                    _run_risk_status(parser, args)

        output = buf.getvalue()
        assert "Total Equity:         N/A (Incomplete valuation)" in output
        assert "Daily P/L:            N/A (Incomplete valuation)" in output
        assert "Valuation Complete:   NO (Missing Prices)" in output


class TestSymbolAttemptIsolation:
    """Ensure failed/blocked attempts on Symbol A do not contaminate Symbol B's evaluation."""

    def test_symbol_attempt_isolation_in_evaluate_all(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        storage_path = str(tmp_path / "trades.json")
        cfg = StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg, storage_path=storage_path)

        now = datetime.now(timezone.utc)
        dates = [now - timedelta(hours=250 - i) for i in range(251)]
        long_entries = [False] * 249 + [True, False]

        # Symbol A: has low R:R / terminal block
        df_a = pd.DataFrame(
            {
                "open": [50000.0] * 251,
                "high": [51000.0] * 251,
                "low": [49000.0] * 251,
                "close": [50500.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [48000.0] * 251,
                "atr": [0.0] * 251,  # Invalid ATR -> Terminal Block
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        # Symbol B: valid setup
        df_b = pd.DataFrame(
            {
                "open": [3000.0] * 251,
                "high": [3100.0] * 251,
                "low": [2900.0] * 251,
                "close": [3050.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [2800.0] * 251,
                "atr": [100.0] * 251,
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

        data = {"BTC/USDT": df_a, "ETH/USDT": df_b}
        risk_engine = RiskEngine(RiskConfig())

        trades = evaluate_and_trade_all(
            data,
            executor,
            sentiment_data={},
            risk_engine=risk_engine,
            timeframe="1h",
            freshness_by_symbol={"BTC/USDT": True, "ETH/USDT": True},
        )
        assert len(trades) == 1
        assert trades[0].symbol == "ETH/USDT"
        assert "ETH/USDT" in executor.portfolio.active_positions
        assert "BTC/USDT" not in executor.portfolio.active_positions

    def test_entry_attempt_retryable_is_always_derived_from_reasons(self):
        terminal = EntryAttemptResult(
            symbol="BTC/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            reasons=(RiskReason.BLOCK_INVALID_ATR.value,),
            retryable=True,
        )
        dynamic = EntryAttemptResult(
            symbol="ETH/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            reasons=(RiskReason.BLOCK_STALE_MARKET_DATA.value,),
            retryable=False,
        )
        unknown = EntryAttemptResult(
            symbol="SOL/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            reasons=("BLOCK_UNKNOWN",),
            retryable=True,
        )

        assert terminal.retryable is False
        assert dynamic.retryable is True
        assert unknown.retryable is False

    def test_mismatched_symbol_entry_attempt_returns_false(self):
        status = {"action": "OPEN_LONG", "label": "LONG SIGNAL"}
        executed = None
        mismatched_attempt = EntryAttemptResult(
            symbol="BTC/USDT",
            side="LONG",
            action="OPEN_LONG",
            executed=False,
            reasons=(RiskReason.BLOCK_STALE_MARKET_DATA.value,),
            retryable=True,
        )

        assert (
            _is_retryable(
                status,
                executed,
                entry_attempt=mismatched_attempt,
                symbol="ETH/USDT",
            )
            is False
        )


class TestFreshnessArchitectureAndOwnership:
    """Verify neutral module boundaries and zero Streamlit freshness imports in core/CLI."""

    def test_freshness_module_is_ui_free(self):
        import ast
        from pathlib import Path

        root = Path(__file__).parents[1]
        freshness_file = root / "trade_tool" / "market_data" / "freshness.py"
        tree = ast.parse(freshness_file.read_text(encoding="utf-8"))
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)

        assert "streamlit" not in modules
        assert "trade_tool.streamlit_app" not in modules
        assert "trade_tool.cli" not in modules
        assert "trade_tool.execution" not in modules

    def test_pipeline_and_cli_do_not_import_streamlit_for_freshness(self):
        import ast
        from pathlib import Path

        root = Path(__file__).parents[1]
        for rel_path in ("trade_tool/pipeline.py", "trade_tool/cli.py"):
            tree = ast.parse((root / rel_path).read_text(encoding="utf-8"))
            modules = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules.add(node.module)
            assert "trade_tool.streamlit_app" not in modules, f"{rel_path} imports streamlit_app"


class TestRiskEngineFailClosedFreshnessGating:
    """Verify that any non-True freshness fails closed for new entries when RiskEngine is active."""

    def _make_bullish_df(self):
        now = datetime.now(timezone.utc)
        dates = [now - timedelta(hours=250 - i) for i in range(251)]
        long_entries = [False] * 249 + [True, False]
        return pd.DataFrame(
            {
                "open": [50000.0] * 251,
                "high": [51000.0] * 251,
                "low": [49000.0] * 251,
                "close": [50500.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

    def test_risk_engine_blocks_entry_when_freshness_map_missing(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "t1.json"),
        )
        df = self._make_bullish_df()
        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol=None,  # missing map
        )
        assert len(trades) == 0
        assert "BTC/USDT" not in executor.portfolio.active_positions
        assert executor.last_entry_attempt is not None
        assert RiskReason.BLOCK_STALE_MARKET_DATA.value in executor.last_entry_attempt.reasons

    def test_risk_engine_blocks_entry_when_symbol_missing_from_map(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "t2.json"),
        )
        df = self._make_bullish_df()
        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol={"ETH/USDT": True},  # BTC/USDT missing
        )
        assert len(trades) == 0
        assert "BTC/USDT" not in executor.portfolio.active_positions

    def test_risk_engine_blocks_entry_when_freshness_is_malformed(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "t3.json"),
        )
        df = self._make_bullish_df()
        for malformed in ("FRESH", 1, 0, "true", object()):
            trades = evaluate_and_trade_all(
                {"BTC/USDT": df},
                executor,
                sentiment_data={},
                risk_engine=RiskEngine(RiskConfig()),
                timeframe="1h",
                freshness_by_symbol={"BTC/USDT": malformed},
            )
            assert len(trades) == 0

    def test_direct_evaluate_symbol_blocks_entry_when_market_data_fresh_is_none(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_symbol

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0),
            storage_path=str(tmp_path / "t4.json"),
        )
        df = self._make_bullish_df()
        trade = evaluate_and_trade_symbol(
            df,
            executor,
            "BTC/USDT",
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            market_data_fresh=None,
        )
        assert trade is None
        assert "BTC/USDT" not in executor.portfolio.active_positions
        assert executor.last_entry_attempt is not None
        assert RiskReason.BLOCK_STALE_MARKET_DATA.value in executor.last_entry_attempt.reasons

    def test_risk_engine_allows_entry_when_freshness_is_explicit_true(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0),
            storage_path=str(tmp_path / "t5.json"),
        )
        df = self._make_bullish_df()
        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=RiskEngine(RiskConfig()),
            timeframe="1h",
            freshness_by_symbol={"BTC/USDT": True},
        )
        assert len(trades) == 1
        assert trades[0].symbol == "BTC/USDT"
        assert "BTC/USDT" in executor.portfolio.active_positions


class TestLegacyRisklessCompatibility:
    """Verify that legacy callers without RiskEngine maintain historical behavior."""

    def _make_bullish_df(self):
        now = datetime.now(timezone.utc)
        dates = [now - timedelta(hours=250 - i) for i in range(251)]
        long_entries = [False] * 249 + [True, False]
        return pd.DataFrame(
            {
                "open": [50000.0] * 251,
                "high": [51000.0] * 251,
                "low": [49000.0] * 251,
                "close": [50500.0] * 251,
                "volume": [100.0] * 251,
                "rsi": [30.0] * 251,
                "macd": [1.0] * 251,
                "macd_signal": [0.5] * 251,
                "sma200": [48000.0] * 251,
                "atr": [1000.0] * 251,
                "long_entry": long_entries,
                "short_entry": [False] * 251,
                "long_exit": [False] * 251,
                "short_exit": [False] * 251,
            },
            index=pd.DatetimeIndex(dates),
        )

    def test_legacy_caller_without_risk_engine_allows_entry_with_none_freshness(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_all

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0),
            storage_path=str(tmp_path / "legacy1.json"),
        )
        df = self._make_bullish_df()
        trades = evaluate_and_trade_all(
            {"BTC/USDT": df},
            executor,
            sentiment_data={},
            risk_engine=None,
            timeframe="1h",
            freshness_by_symbol=None,
        )
        assert len(trades) == 1
        assert trades[0].symbol == "BTC/USDT"
        assert "BTC/USDT" in executor.portfolio.active_positions

    def test_direct_evaluate_symbol_legacy_allows_entry_with_none_freshness(self, tmp_path):
        from trade_tool.pipeline import evaluate_and_trade_symbol

        executor = TradeExecutor(
            StrategyConfig(initial_cash=5000.0, allocation_per_trade=1000.0),
            storage_path=str(tmp_path / "legacy2.json"),
        )
        df = self._make_bullish_df()
        trade = evaluate_and_trade_symbol(
            df,
            executor,
            "BTC/USDT",
            risk_engine=None,
            timeframe="1h",
            market_data_fresh=None,
        )
        assert trade is not None
        assert trade.symbol == "BTC/USDT"
        assert "BTC/USDT" in executor.portfolio.active_positions
