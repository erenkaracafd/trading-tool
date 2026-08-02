"""Characterization tests for Portfolio, PositionRecord, and TradeRecord."""

from __future__ import annotations

import pytest

from app import Portfolio, PositionRecord, TradeRecord


class TestPositionRecord:
    """Characterize PositionRecord construction and legacy migration."""

    def test_from_dict_modern(self):
        """Modern dict with all fields loads correctly."""
        d = {
            "symbol": "BTC/USDT",
            "position_side": "LONG",
            "amount": 0.005,
            "entry_price": 50000.0,
            "margin": 250.0,
            "position_id": 5,
            "entry_time": "2024-06-15T12:00:00+00:00",
            "entry_rsi": 28.5,
            "entry_macd": 15.2,
            "entry_sma200": 48000.0,
            "entry_sentiment_score": 0.35,
        }
        pos = PositionRecord.from_dict(d)
        assert pos.symbol == "BTC/USDT"
        assert pos.position_side == "LONG"
        assert pos.amount == 0.005
        assert pos.entry_price == 50000.0
        assert pos.margin == 250.0
        assert pos.position_id == 5
        assert pos.entry_sentiment_score == 0.35

    def test_from_dict_legacy_no_position_side(self):
        """Legacy dict without position_side defaults to LONG."""
        d = {
            "symbol": "ETH/USDT",
            "amount": 0.1,
            "entry_price": 3000.0,
            "position_id": 1,
            "entry_time": "2024-01-01T00:00:00+00:00",
            "entry_rsi": 32.0,
            "entry_macd": 0.8,
            "entry_sma200": 2800.0,
        }
        pos = PositionRecord.from_dict(d)
        assert pos.position_side == "LONG"

    def test_from_dict_legacy_no_margin_reconstructed(self):
        """Legacy dict without margin reconstructs it as amount * entry_price."""
        d = {
            "symbol": "ETH/USDT",
            "amount": 0.1,
            "entry_price": 3000.0,
            "position_id": 1,
            "entry_time": "2024-01-01T00:00:00+00:00",
            "entry_rsi": 32.0,
            "entry_macd": 0.8,
            "entry_sma200": 2800.0,
        }
        pos = PositionRecord.from_dict(d)
        assert pos.margin == pytest.approx(300.0)  # 0.1 * 3000

    def test_from_dict_legacy_no_sentiment(self):
        """Legacy dict without sentiment_score leaves it None."""
        d = {
            "symbol": "ETH/USDT",
            "amount": 0.1,
            "entry_price": 3000.0,
            "position_id": 1,
            "entry_time": "2024-01-01T00:00:00+00:00",
            "entry_rsi": 32.0,
            "entry_macd": 0.8,
            "entry_sma200": 2800.0,
        }
        pos = PositionRecord.from_dict(d)
        assert pos.entry_sentiment_score is None

    def test_to_dict_roundtrip(self):
        """to_dict → from_dict is a round-trip for modern records."""
        pos = PositionRecord(
            symbol="SOL/USDT",
            position_side="SHORT",
            amount=2.0,
            entry_price=150.0,
            margin=250.0,
            position_id=7,
            entry_time="2024-07-01T00:00:00+00:00",
            entry_rsi=72.0,
            entry_macd=-3.5,
            entry_sma200=160.0,
            entry_sentiment_score=-0.25,
        )
        reloaded = PositionRecord.from_dict(pos.to_dict())
        assert reloaded.symbol == pos.symbol
        assert reloaded.position_side == pos.position_side
        assert reloaded.amount == pos.amount
        assert reloaded.margin == pos.margin
        assert reloaded.entry_sentiment_score == pos.entry_sentiment_score


class TestTradeRecord:
    """Characterize TradeRecord construction and legacy migration."""

    def test_from_dict_modern(self):
        """Modern dict with all fields loads correctly."""
        d = {
            "id": 1,
            "position_id": 1,
            "side": "OPEN",
            "position_side": "LONG",
            "reason": "SIGNAL",
            "symbol": "BTC/USDT",
            "price": 50000.0,
            "amount": 0.005,
            "cash_after": 750.0,
            "timestamp": "2024-06-15T12:00:00+00:00",
            "rsi": 28.5,
            "macd": 15.2,
            "macd_signal": 10.1,
            "sma200": 48000.0,
            "entry_price": None,
            "pnl_pct": None,
            "sentiment_score": 0.35,
            "note": "test",
        }
        t = TradeRecord.from_dict(d)
        assert t.side == "OPEN"
        assert t.position_side == "LONG"
        assert t.reason == "SIGNAL"
        assert t.sentiment_score == 0.35

    def test_from_dict_legacy_buy_becomes_open(self):
        """Legacy 'BUY' side → 'OPEN'."""
        d = {
            "id": 1,
            "position_id": 1,
            "side": "BUY",
            "symbol": "ETH/USDT",
            "price": 3000.0,
            "amount": 0.1,
            "cash_after": 700.0,
            "timestamp": "2024-01-01T00:00:00+00:00",
            "rsi": 32.0,
            "macd": 0.8,
            "macd_signal": 0.5,
            "sma200": 2800.0,
        }
        t = TradeRecord.from_dict(d)
        assert t.side == "OPEN"

    def test_from_dict_legacy_sell_becomes_close(self):
        """Legacy 'SELL' side → 'CLOSE'."""
        d = {
            "id": 2,
            "position_id": 1,
            "side": "SELL",
            "symbol": "ETH/USDT",
            "price": 3300.0,
            "amount": 0.1,
            "cash_after": 1030.0,
            "timestamp": "2024-01-02T00:00:00+00:00",
            "rsi": 68.0,
            "macd": 1.2,
            "macd_signal": 1.0,
            "sma200": 2850.0,
            "entry_price": 3000.0,
            "pnl_pct": 10.0,
        }
        t = TradeRecord.from_dict(d)
        assert t.side == "CLOSE"

    def test_from_dict_legacy_no_position_side_defaults_long(self):
        """Missing position_side → 'LONG'."""
        d = {
            "id": 1,
            "position_id": 1,
            "side": "BUY",
            "symbol": "ETH/USDT",
            "price": 3000.0,
            "amount": 0.1,
            "cash_after": 700.0,
            "timestamp": "2024-01-01T00:00:00+00:00",
            "rsi": 32.0,
            "macd": 0.8,
            "macd_signal": 0.5,
            "sma200": 2800.0,
        }
        t = TradeRecord.from_dict(d)
        assert t.position_side == "LONG"

    def test_from_dict_legacy_no_sentiment_is_none(self):
        """Missing sentiment_score → None."""
        d = {
            "id": 1,
            "position_id": 1,
            "side": "BUY",
            "symbol": "ETH/USDT",
            "price": 3000.0,
            "amount": 0.1,
            "cash_after": 700.0,
            "timestamp": "2024-01-01T00:00:00+00:00",
            "rsi": 32.0,
            "macd": 0.8,
            "macd_signal": 0.5,
            "sma200": 2800.0,
        }
        t = TradeRecord.from_dict(d)
        assert t.sentiment_score is None

    def test_to_dict_roundtrip(self):
        """to_dict → from_dict round-trip."""
        t = TradeRecord(
            id=42,
            position_id=10,
            side="CLOSE",
            position_side="SHORT",
            reason="TAKE_PROFIT",
            symbol="SOL/USDT",
            price=180.0,
            amount=1.388,
            cash_after=1050.0,
            timestamp="2024-08-01T00:00:00+00:00",
            rsi=25.0,
            macd=-2.0,
            macd_signal=-1.5,
            sma200=170.0,
            entry_price=150.0,
            pnl_pct=20.0,
            sentiment_score=0.1,
            note="test close",
        )
        reloaded = TradeRecord.from_dict(t.to_dict())
        assert reloaded.id == t.id
        assert reloaded.side == t.side
        assert reloaded.position_side == t.position_side
        assert reloaded.pnl_pct == t.pnl_pct
        assert reloaded.sentiment_score == t.sentiment_score


class TestPortfolio:
    """Characterize Portfolio methods."""

    def test_empty_portfolio_total_equals_cash(self, config):
        """Total value of empty portfolio = cash."""
        p = Portfolio(cash=config.initial_cash)
        assert p.total_value({}) == config.initial_cash

    def test_is_holding_true_when_position_open(self, executor_with_long):
        """is_holding returns True when position exists."""
        assert executor_with_long.portfolio.is_holding("BTC/USDT") is True

    def test_is_holding_false_when_no_position(self, executor):
        """is_holding returns False when no position."""
        assert executor.portfolio.is_holding("BTC/USDT") is False

    def test_side_of_returns_long(self, executor_with_long):
        """side_of returns 'LONG' for a LONG position."""
        assert executor_with_long.portfolio.side_of("BTC/USDT") == "LONG"

    def test_side_of_returns_short(self, executor_with_short):
        """side_of returns 'SHORT' for a SHORT position."""
        assert executor_with_short.portfolio.side_of("BTC/USDT") == "SHORT"

    def test_side_of_returns_none_for_unknown(self, executor):
        """side_of returns None for symbol with no position."""
        assert executor.portfolio.side_of("BTC/USDT") is None

    def test_positions_market_value_long(self, executor_with_long):
        """LONG position market value reflects unrealized PnL."""
        pos = executor_with_long.portfolio.active_positions["BTC/USDT"]
        live = {"BTC/USDT": 55000.0}  # price went up 10%
        mv = executor_with_long.portfolio.positions_market_value(live)
        # margin=250, +10% PnL → 275
        assert mv == pytest.approx(275.0)

    def test_positions_market_value_short(self, executor_with_short):
        """SHORT position market value reflects unrealized PnL."""
        pos = executor_with_short.portfolio.active_positions["BTC/USDT"]
        live = {"BTC/USDT": 45000.0}  # price went down 10%
        mv = executor_with_short.portfolio.positions_market_value(live)
        # margin=250, +10% PnL → 275
        assert mv == pytest.approx(275.0)

    def test_market_value_floor_at_zero(self, executor_with_long):
        """Market value of a position floored at 0 (can't lose more than margin)."""
        live = {"BTC/USDT": 1.0}  # catastrophic -99.998% move
        mv = executor_with_long.portfolio.positions_market_value(live)
        assert mv >= 0.0

    def test_total_value_includes_cash_and_positions(self, executor_with_long):
        """total_value = cash + positions_market_value."""
        live = {"BTC/USDT": 50000.0}  # unchanged price
        tv = executor_with_long.portfolio.total_value(live)
        # cash=750 (1000-250), position MV=250 (unchanged)
        assert tv == pytest.approx(1000.0)
