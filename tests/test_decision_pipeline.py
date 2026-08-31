"""Unit and integration tests for Phase 2E3: Decision pipeline runtime integration."""

from datetime import datetime, timedelta, timezone
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.pipeline import evaluate_and_trade_all


def _make_ohlcv_df(
    *,
    live_close: float = 100.0,
    confirmed_close: float = 100.0,
    long_entry: bool = False,
    short_entry: bool = False,
    long_exit: bool = False,
    short_exit: bool = False,
) -> pd.DataFrame:
    now = datetime.now(timezone.utc)
    dates = [now - timedelta(hours=250 - i) for i in range(251)]
    le = [False] * 249 + [long_entry, False]
    se = [False] * 249 + [short_entry, False]
    lx = [False] * 249 + [long_exit, False]
    sx = [False] * 249 + [short_exit, False]
    closes = [100.0] * 249 + [confirmed_close, live_close]

    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [100.0] * 251,
            "rsi": [30.0] * 251,
            "macd": [1.0] * 251,
            "macd_signal": [0.5] * 251,
            "sma200": [90.0] * 251,
            "atr": [5.0] * 251,
            "long_entry": le,
            "short_entry": se,
            "long_exit": lx,
            "short_exit": sx,
        },
        index=pd.DatetimeIndex(dates),
    )


class TestDecisionPipelineIntegration:
    """Test runtime pipeline integration with DecisionEngine."""

    def test_pipeline_multi_symbol_score_ranking_order(self, tmp_path):
        """Pipeline executes entries strictly in score-descending order regardless of dict key order."""
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=2, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=5000.0)

        df_btc = _make_ohlcv_df(long_entry=True)
        df_eth = _make_ohlcv_df(long_entry=True)
        df_sol = _make_ohlcv_df(long_entry=True)

        # Dictionary in non-score order
        data = {
            "SOL/USDT": df_sol,
            "ETH/USDT": df_eth,
            "BTC/USDT": df_btc,
        }
        scanner_scores = {
            "BTC/USDT": 95.0,
            "ETH/USDT": 85.0,
            "SOL/USDT": 60.0,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            scanner_scores=scanner_scores,
            freshness_by_symbol={"BTC/USDT": True, "ETH/USDT": True, "SOL/USDT": True},
        )

        # Max 2 positions -> BTC (95) and ETH (85) executed
        assert len(executed) == 2
        assert executed[0].symbol == "BTC/USDT"
        assert executed[1].symbol == "ETH/USDT"

        # SOL was skipped for capacity and its confirmed candle remains retryable (not in last_processed_ts)
        assert "SOL/USDT" not in executor.last_processed_ts
        assert "BTC/USDT" in executor.last_processed_ts
        assert "ETH/USDT" in executor.last_processed_ts

    def test_pipeline_exit_first_cash_recycling(self, tmp_path):
        """Pipeline closes position first, recycling cash and slot for a new entry in same run."""
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=1000.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))
        executor.portfolio = Portfolio(cash=0.0)

        # Pre-seed active position on OLD/USDT
        executor.portfolio.active_positions["OLD/USDT"] = PositionRecord(
            symbol="OLD/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
        )

        df_old = _make_ohlcv_df(long_exit=True, live_close=100.0, confirmed_close=100.0)
        df_new = _make_ohlcv_df(long_entry=True, live_close=50.0, confirmed_close=50.0)


        # Pass in reverse order: NEW first, OLD second
        data = {
            "NEW/USDT": df_new,
            "OLD/USDT": df_old,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            freshness_by_symbol={"NEW/USDT": True, "OLD/USDT": True},
        )

        assert len(executed) == 2
        # Exit was executed first
        assert executed[0].symbol == "OLD/USDT"
        assert executed[0].side == "CLOSE"
        assert executed[0].reason == "SIGNAL"

        # Entry was executed second with recycled cash/slot
        assert executed[1].symbol == "NEW/USDT"
        assert executed[1].side == "OPEN"
        assert "NEW/USDT" in executor.portfolio.active_positions
        assert "OLD/USDT" not in executor.portfolio.active_positions

    def test_pipeline_dynamic_stop_recycling(self, tmp_path):
        """Pipeline triggers dynamic SL first and uses released cash for new entry."""
        trades_file = tmp_path / "trades.json"
        cfg = StrategyConfig(max_concurrent_positions=1, allocation_per_trade=800.0)
        executor = TradeExecutor(cfg=cfg, storage_path=str(trades_file))

        executor.portfolio = Portfolio(cash=0.0)

        # Pre-seed active position with stop loss
        executor.portfolio.active_positions["STOP_SYM/USDT"] = PositionRecord(
            symbol="STOP_SYM/USDT",
            position_side="LONG",
            amount=10.0,
            entry_price=100.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=90.0,
            stop_loss_price=95.0,
            take_profit_price=120.0,
        )

        # Live price drops to 90 (triggers SL)
        df_stop = _make_ohlcv_df(live_close=90.0, confirmed_close=98.0)
        df_next = _make_ohlcv_df(long_entry=True, live_close=25.0, confirmed_close=25.0)

        data = {
            "NEXT_SYM/USDT": df_next,
            "STOP_SYM/USDT": df_stop,
        }

        executed = evaluate_and_trade_all(
            data,
            executor,
            freshness_by_symbol={"NEXT_SYM/USDT": True, "STOP_SYM/USDT": True},
        )

        assert len(executed) == 2
        assert executed[0].symbol == "STOP_SYM/USDT"
        assert executed[0].reason == "STOP_LOSS"
        assert executed[1].symbol == "NEXT_SYM/USDT"
        assert executed[1].side == "OPEN"
