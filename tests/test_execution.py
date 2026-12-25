"""Characterization tests for TradeExecutor — paper-trading execution.

Tests LONG and SHORT open/close, SL/TP, cash accounting, position limits,
and trade-record field population.
"""

from __future__ import annotations

import numpy as np
import pytest

from app import TradeExecutor, TradeRecord
from tests.conftest import _make_row


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _open_long(executor, price=100.0, symbol="BTC/USDT"):
    """Open a LONG position and return the trade record."""
    row = _make_row(close=price, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
    return executor.open_position(symbol, "LONG", price, row, note="test")


def _open_short(executor, price=100.0, symbol="BTC/USDT"):
    """Open a SHORT position and return the trade record."""
    row = _make_row(close=price, rsi=75.0, macd=-1.0, macd_signal=-0.5, sma200=105.0)
    return executor.open_position(symbol, "SHORT", price, row, note="test")


# ---------------------------------------------------------------------------
# LONG PnL
# ---------------------------------------------------------------------------

class TestLongPnL:
    def test_long_profitable_close(self, executor):
        """LONG: entry 100, close 110 → PnL +10%."""
        _open_long(executor, price=100.0)
        row = _make_row(close=110.0)
        trade = executor.close_position("BTC/USDT", 110.0, row)
        assert trade is not None
        assert trade.pnl_pct == pytest.approx(10.0)

    def test_long_losing_close(self, executor):
        """LONG: entry 100, close 90 → PnL -10%."""
        _open_long(executor, price=100.0)
        row = _make_row(close=90.0)
        trade = executor.close_position("BTC/USDT", 90.0, row)
        assert trade is not None
        assert trade.pnl_pct == pytest.approx(-10.0)

    def test_long_pnl_formula_exact(self, executor):
        """Verify PnL = (exit - entry) / entry * 100 for LONG."""
        _open_long(executor, price=200.0)
        row = _make_row(close=215.0)
        trade = executor.close_position("BTC/USDT", 215.0, row)
        expected = ((215.0 - 200.0) / 200.0) * 100.0
        assert trade.pnl_pct == pytest.approx(expected)


# ---------------------------------------------------------------------------
# SHORT PnL
# ---------------------------------------------------------------------------

class TestShortPnL:
    def test_short_profitable_close(self, executor):
        """SHORT: entry 100, close 90 → PnL +10%."""
        _open_short(executor, price=100.0)
        row = _make_row(close=90.0)
        trade = executor.close_position("BTC/USDT", 90.0, row)
        assert trade is not None
        assert trade.pnl_pct == pytest.approx(10.0)

    def test_short_losing_close(self, executor):
        """SHORT: entry 100, close 110 → PnL -10%."""
        _open_short(executor, price=100.0)
        row = _make_row(close=110.0)
        trade = executor.close_position("BTC/USDT", 110.0, row)
        assert trade is not None
        assert trade.pnl_pct == pytest.approx(-10.0)

    def test_short_pnl_formula_exact(self, executor):
        """Verify PnL = (entry - exit) / entry * 100 for SHORT."""
        _open_short(executor, price=200.0)
        row = _make_row(close=180.0)
        trade = executor.close_position("BTC/USDT", 180.0, row)
        expected = ((200.0 - 180.0) / 200.0) * 100.0
        assert trade.pnl_pct == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Stop-Loss & Take-Profit
# ---------------------------------------------------------------------------

class TestStopLoss:
    def test_stop_loss_triggers_long(self, executor):
        """LONG: price drops ≥ stop_loss_pct → STOP_LOSS."""
        _open_long(executor, price=100.0)
        # 2% drop → price 97.9 triggers SL (≤ 98.0)
        row = _make_row(close=97.9, rsi=50.0)
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 97.9, row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"
        assert trade.pnl_pct == pytest.approx(((97.9 - 100.0) / 100.0) * 100.0)

    def test_stop_loss_triggers_short(self, executor):
        """SHORT: price rises ≥ stop_loss_pct → STOP_LOSS."""
        _open_short(executor, price=100.0)
        # 2% rise → price 102.1 triggers SL (≥ 102.0)
        row = _make_row(close=102.1)
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 102.1, row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"

    def test_stop_loss_not_triggered_within_threshold_long(self, executor):
        """LONG: price drop < stop_loss_pct → no SL."""
        _open_long(executor, price=100.0)
        row = _make_row(close=98.5)  # -1.5%, within 2%
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 98.5, row)
        assert trade is None

    def test_stop_loss_exactly_at_threshold(self, executor):
        """LONG: price exactly at -2% → SL triggers (≤ comparison)."""
        _open_long(executor, price=100.0)
        row = _make_row(close=98.0)  # exactly -2%
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 98.0, row)
        assert trade is not None
        assert trade.reason == "STOP_LOSS"


class TestTakeProfit:
    def test_take_profit_triggers_long(self, executor):
        """LONG: price rises ≥ take_profit_pct → TAKE_PROFIT."""
        _open_long(executor, price=100.0)
        row = _make_row(close=105.1, rsi=50.0)
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 105.1, row)
        assert trade is not None
        assert trade.reason == "TAKE_PROFIT"

    def test_take_profit_triggers_short(self, executor):
        """SHORT: price drops ≥ take_profit_pct → TAKE_PROFIT."""
        _open_short(executor, price=100.0)
        row = _make_row(close=94.9)
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 94.9, row)
        assert trade is not None
        assert trade.reason == "TAKE_PROFIT"

    def test_take_profit_not_triggered_within_threshold_long(self, executor):
        """LONG: price rise < take_profit_pct → no TP."""
        _open_long(executor, price=100.0)
        row = _make_row(close=104.0)  # +4%, within 5%
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 104.0, row)
        assert trade is None

    def test_take_profit_exactly_at_threshold(self, executor):
        """LONG: price exactly at +5% → TP triggers (≥ comparison)."""
        _open_long(executor, price=100.0)
        row = _make_row(close=105.0)  # exactly +5%
        trade = executor.check_stop_loss_take_profit("BTC/USDT", 105.0, row)
        assert trade is not None
        assert trade.reason == "TAKE_PROFIT"


# ---------------------------------------------------------------------------
# Cash accounting
# ---------------------------------------------------------------------------

class TestCashAccounting:
    def test_open_deducts_cash(self, executor):
        """Opening a position reduces cash by allocation_per_trade."""
        initial_cash = executor.portfolio.cash
        _open_long(executor, price=100.0)
        assert executor.portfolio.cash == initial_cash - executor.cfg.allocation_per_trade

    def test_close_returns_margin_plus_pnl(self, executor):
        """Closing a profitable LONG returns margin + profit to cash."""
        _open_long(executor, price=100.0)
        cash_before_close = executor.portfolio.cash
        row = _make_row(close=110.0)
        executor.close_position("BTC/USDT", 110.0, row)
        # margin=250, +10% PnL → 275 returned
        assert executor.portfolio.cash == pytest.approx(cash_before_close + 275.0)

    def test_pnl_floor_at_zero_equity(self, executor):
        """A position cannot lose more than its margin (proceeds floored at 0)."""
        _open_long(executor, price=100.0)
        cash_before = executor.portfolio.cash
        row = _make_row(close=1e-6)  # near-zero price, >100% loss
        executor.close_position("BTC/USDT", 1e-6, row)
        # Cash should not decrease below what was there (margin was already deducted)
        assert executor.portfolio.cash >= cash_before


# ---------------------------------------------------------------------------
# Position limits
# ---------------------------------------------------------------------------

class TestPositionLimits:
    def test_one_position_per_symbol(self, executor):
        """Cannot open a second position on the same symbol (either direction)."""
        _open_long(executor, price=100.0, symbol="BTC/USDT")
        row = _make_row(close=100.0, rsi=75.0, macd=-1.0, macd_signal=-0.5, sma200=105.0)
        result = executor.open_position("BTC/USDT", "SHORT", 100.0, row)
        assert result is None

    def test_max_concurrent_positions(self, executor_full_positions):
        """Cannot exceed max_concurrent_positions (4)."""
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        result = executor_full_positions.open_position("ADA/USDT", "LONG", 100.0, row)
        assert result is None

    def test_insufficient_cash_blocks_entry(self, executor):
        """Cannot open position when cash < allocation_per_trade."""
        executor.portfolio.cash = 10.0  # not enough for 250 allocation
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        result = executor.open_position("BTC/USDT", "LONG", 100.0, row)
        assert result is None

    def test_zero_price_blocks_entry(self, executor):
        """price <= 0 blocks entry."""
        row = _make_row(close=0.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        result = executor.open_position("BTC/USDT", "LONG", 0.0, row)
        assert result is None

    def test_negative_price_blocks_entry(self, executor):
        """Negative price blocks entry."""
        row = _make_row(close=-50.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        result = executor.open_position("BTC/USDT", "LONG", -50.0, row)
        assert result is None


# ---------------------------------------------------------------------------
# Invalid inputs
# ---------------------------------------------------------------------------

class TestInvalidInputs:
    def test_open_invalid_side_raises(self, executor):
        """An invalid side raises ValueError."""
        row = _make_row(close=100.0)
        with pytest.raises(ValueError, match="Unknown position side"):
            executor.open_position("BTC/USDT", "NEUTRAL", 100.0, row)

    def test_close_nonexistent_position_returns_none(self, executor):
        """Closing a symbol with no open position returns None."""
        row = _make_row(close=100.0)
        result = executor.close_position("BTC/USDT", 100.0, row)
        assert result is None

    def test_close_zero_price_returns_none(self, executor_with_long):
        """Close at price <= 0 returns None."""
        row = _make_row(close=0.0)
        result = executor_with_long.close_position("BTC/USDT", 0.0, row)
        assert result is None


# ---------------------------------------------------------------------------
# Trade record population
# ---------------------------------------------------------------------------

class TestTradeRecordPopulation:
    def test_open_trade_has_correct_fields(self, executor):
        """OPEN TradeRecord has all expected fields populated."""
        trade = _open_long(executor, price=50000.0)
        assert trade.side == "OPEN"
        assert trade.position_side == "LONG"
        assert trade.reason == "SIGNAL"
        assert trade.symbol == "BTC/USDT"
        assert trade.price == 50000.0
        assert trade.amount > 0
        assert trade.cash_after is not None
        assert trade.timestamp is not None
        assert trade.rsi is not None
        assert trade.macd is not None
        assert trade.macd_signal is not None
        assert trade.sma200 is not None
        # OPEN trades have no entry_price or pnl_pct
        assert trade.entry_price is None
        assert trade.pnl_pct is None

    def test_close_trade_has_correct_fields(self, executor):
        """CLOSE TradeRecord has entry_price and pnl_pct populated."""
        _open_long(executor, price=100.0)
        row = _make_row(close=110.0)
        trade = executor.close_position("BTC/USDT", 110.0, row)
        assert trade.side == "CLOSE"
        assert trade.entry_price == 100.0
        assert trade.pnl_pct is not None

    def test_trade_ids_increment(self, executor):
        """Each trade gets a unique, incrementing ID."""
        t1 = _open_long(executor, price=100.0, symbol="BTC/USDT")
        t2 = _open_long(executor, price=100.0, symbol="ETH/USDT")
        assert t2.id == t1.id + 1

    def test_position_ids_increment(self, executor):
        """Each position gets a unique, incrementing position_id."""
        _open_long(executor, price=100.0, symbol="BTC/USDT")
        pos1_id = executor.portfolio.active_positions["BTC/USDT"].position_id
        _open_long(executor, price=100.0, symbol="ETH/USDT")
        pos2_id = executor.portfolio.active_positions["ETH/USDT"].position_id
        assert pos2_id == pos1_id + 1

    def test_state_saved_after_open(self, executor, temp_storage):
        """After opening a position, the state file is updated."""
        import os
        _open_long(executor, price=100.0)
        assert os.path.exists(temp_storage)

    def test_state_saved_after_close(self, executor, temp_storage):
        """After closing a position, the state file is updated."""
        import os
        _open_long(executor, price=100.0)
        row = _make_row(close=110.0)
        executor.close_position("BTC/USDT", 110.0, row)
        assert os.path.exists(temp_storage)


class TestRiskEngineExecutionIntegration:
    """Unit tests for TradeExecutor integration with RiskEngine (Phase 2D4)."""

    def test_open_position_with_risk_engine_sets_dynamic_sl_tp(self, executor):
        from trade_tool.risk.config import RiskConfig
        from trade_tool.risk.engine import RiskEngine

        # Fixed take-profit is opt-in since Phase 1 (default None)
        engine = RiskEngine(RiskConfig(take_profit_risk_multiplier=2.0))
        row = _make_row(close=50000.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=48000.0, atr=1000.0)
        trade = executor.open_position(
            symbol="BTC/USDT",
            side="LONG",
            price=50000.0,
            row=row,
            risk_engine=engine,
            starting_day_equity=executor.portfolio.cash,
        )

        assert trade is not None
        assert trade.stop_loss_price == 48000.0
        assert trade.take_profit_price == 54000.0
        assert trade.risk_decision == "ALLOW"
        assert trade.risk_pct is not None

        pos = executor.portfolio.active_positions["BTC/USDT"]
        assert pos.stop_loss_price == 48000.0
        assert pos.take_profit_price == 54000.0
        assert pos.risk_decision == "ALLOW"

    def test_check_dynamic_stop_loss_triggers_on_price(self, executor):
        from trade_tool.risk.engine import RiskEngine

        engine = RiskEngine()
        row = _make_row(close=50000.0, atr=1000.0)
        executor.open_position("BTC/USDT", "LONG", 50000.0, row, risk_engine=engine, starting_day_equity=executor.portfolio.cash)

        # SL was set at 48,000. Price drops to 47,500
        poll_row = _make_row(close=47500.0)
        close_trade = executor.check_stop_loss_take_profit("BTC/USDT", 47500.0, poll_row)

        assert close_trade is not None
        assert close_trade.reason == "STOP_LOSS"
        assert "Dynamic Stop-Loss" in close_trade.note
        assert "BTC/USDT" not in executor.portfolio.active_positions

    def test_open_position_blocked_by_risk_engine_returns_none(self, executor):
        from trade_tool.risk.config import RiskConfig
        from trade_tool.risk.engine import RiskEngine

        from trade_tool.risk.models import RiskReason

        # RiskConfig allowing max 3% realized daily loss
        engine = RiskEngine(RiskConfig(max_daily_loss_pct=3.0))
        # Realize a 50 USDT loss today: 250 margin, entry 100, exit 80 (-20%) -> 5% of 1,000
        _open_long(executor, price=100.0, symbol="ETH/USDT")
        executor.close_position("ETH/USDT", 80.0, _make_row(close=80.0))
        row = _make_row(close=50000.0, atr=1000.0)
        trade = executor.open_position(
            symbol="BTC/USDT",
            side="LONG",
            price=50000.0,
            row=row,
            risk_engine=engine,
            starting_day_equity=1000.0,
        )

        assert trade is None
        assert "BTC/USDT" not in executor.portfolio.active_positions
        assert executor.last_entry_attempt.reasons == (RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,)
