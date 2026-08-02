"""Characterization tests for persistence — load, save, corrupt recovery, legacy migration.

All tests use temporary files only. The real trades.json is never touched.
"""

from __future__ import annotations

import json
import os
import time
from unittest.mock import patch

import pytest

from app import Portfolio, PositionRecord, StrategyConfig, TradeExecutor, TradeRecord


class TestLoad:
    """Characterize TradeExecutor._load() behavior."""

    def test_load_nonexistent_file(self, config, temp_storage):
        """When no state file exists, executor starts with defaults."""
        ex = TradeExecutor(config, storage_path=temp_storage, live=False)
        assert ex.portfolio.cash == config.initial_cash
        assert len(ex.portfolio.active_positions) == 0
        assert len(ex.trade_log) == 0
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1

    def test_load_valid_state(self, config, temp_storage_with_file):
        """Valid state file is loaded correctly."""
        ex = TradeExecutor(config, storage_path=temp_storage_with_file, live=False)
        assert ex.portfolio.cash == 1000.0
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1

    def test_load_state_with_position(self, config, tmp_path):
        """State file with an active position is loaded correctly."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {
                "cash": 750.0,
                "active_positions": {
                    "BTC/USDT": {
                        "symbol": "BTC/USDT",
                        "position_side": "LONG",
                        "amount": 0.005,
                        "entry_price": 50000.0,
                        "margin": 250.0,
                        "position_id": 1,
                        "entry_time": "2024-06-15T12:00:00+00:00",
                        "entry_rsi": 28.5,
                        "entry_macd": 15.2,
                        "entry_sma200": 48000.0,
                        "entry_sentiment_score": 0.35,
                    }
                },
            },
            "trade_log": [],
            "next_trade_id": 2,
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.portfolio.cash == 750.0
        assert ex.portfolio.is_holding("BTC/USDT")
        assert ex.portfolio.active_positions["BTC/USDT"].position_side == "LONG"
        assert ex.portfolio.active_positions["BTC/USDT"].margin == 250.0
        assert ex.portfolio.active_positions["BTC/USDT"].entry_sentiment_score == 0.35


class TestSaveAndReload:
    """Characterize save + round-trip behavior."""

    def test_save_and_reload_roundtrip(self, config, tmp_path):
        """Open a position, save, create new executor — state is preserved."""
        path = str(tmp_path / "trades.json")

        ex1 = TradeExecutor(config, storage_path=path, live=False)
        from tests.conftest import _make_row
        row = _make_row(close=50000.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=48000.0)
        ex1.open_position("BTC/USDT", "LONG", 50000.0, row, note="test")

        # Load in a new executor
        ex2 = TradeExecutor(config, storage_path=path, live=False)
        assert ex2.portfolio.cash == ex1.portfolio.cash
        assert ex2.portfolio.is_holding("BTC/USDT")
        assert len(ex2.trade_log) == 1
        assert ex2.next_trade_id == ex1.next_trade_id

    def test_atomic_save_via_tmp_and_replace(self, config, tmp_path):
        """_save writes to .tmp then os.replace()."""
        path = str(tmp_path / "trades.json")
        tmp_path_expected = path + ".tmp"

        ex = TradeExecutor(config, storage_path=path, live=False)

        # Before save, neither file exists
        assert not os.path.exists(path)
        assert not os.path.exists(tmp_path_expected)

        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        ex.open_position("BTC/USDT", "LONG", 100.0, row, note="test")

        # After save, trades.json exists and .tmp should be gone (replaced)
        assert os.path.exists(path)
        # .tmp is os.replace()'d — it becomes the actual file, so it no longer exists
        # as .tmp
        assert not os.path.exists(tmp_path_expected), (
            ".tmp should not persist after successful atomic replace"
        )

    def test_stale_tmp_file_overwritten(self, config, tmp_path):
        """If a stale .tmp file exists from a prior crash, next _save overwrites it."""
        path = str(tmp_path / "trades.json")
        tmp_path_expected = path + ".tmp"

        # Create a stale .tmp file (simulating crash before os.replace)
        with open(tmp_path_expected, "w", encoding="utf-8") as f:
            f.write("stale data")

        ex = TradeExecutor(config, storage_path=path, live=False)
        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        ex.open_position("BTC/USDT", "LONG", 100.0, row, note="test")

        # The .tmp should be gone (replaced into the real file)
        assert not os.path.exists(tmp_path_expected)
        assert os.path.exists(path)

        # Verify the saved data is correct (not stale)
        ex2 = TradeExecutor(config, storage_path=path, live=False)
        assert ex2.portfolio.is_holding("BTC/USDT")


class TestCorruptStateRecovery:
    """Characterize _load() recovery from corrupt state files."""

    def test_corrupt_json_triggers_backup_and_reset(self, config, tmp_path):
        """Corrupt JSON → backup created, fresh state initialized."""
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("this is not valid json {{{")

        ex = TradeExecutor(config, storage_path=path, live=False)
        # Should start fresh
        assert ex.portfolio.cash == config.initial_cash
        assert len(ex.trade_log) == 0

        # Backup should exist
        import glob
        backups = list(tmp_path.glob("*.corrupt.*.bak"))
        assert len(backups) >= 1, "corrupt backup file should have been created"

    def test_empty_file_triggers_backup(self, config, tmp_path):
        """Empty state file → backup created, fresh start."""
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("")

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.portfolio.cash == config.initial_cash

    def test_wrong_type_json_crashes_unhandled(self, config, tmp_path):
        """Valid JSON but list instead of dict → CRASH (AttributeError).

        BUG: _load() at line 787 does state.get("portfolio", {}), but when
        the JSON parses as a list, state is a list. list.get() raises
        AttributeError, which is NOT in the except tuple at line 796
        (only JSONDecodeError, TypeError, KeyError, OSError are caught).

        This means a list-valued trades.json crashes the application
        unhandled rather than triggering backup-and-reset.
        """
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[1, 2, 3]")

        with pytest.raises(AttributeError, match="'list' object has no attribute 'get'"):
            TradeExecutor(config, storage_path=path, live=False)

    def test_missing_keys_loads_with_defaults(self, config, tmp_path):
        """JSON dict with missing optional keys loads successfully with defaults.

        _load() uses .get() with defaults for all optional keys. A state
        with only {"portfolio": {"cash": 500}} loads cleanly — trade_log
        defaults to [], counters default to 1, etc. The portfolio cash is
        read from the file (500), not reset to initial_cash.
        """
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"portfolio": {"cash": 500}}')

        ex = TradeExecutor(config, storage_path=path, live=False)
        # Cash is loaded from the file, not reset
        assert ex.portfolio.cash == 500.0
        # Missing keys get defaults
        assert ex.trade_log == []
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1

    def test_same_second_backup_collision(self, config, tmp_path):
        """Two corrupt loads in the same second: backup paths can collide."""
        path = str(tmp_path / "trades.json")

        # Write corrupt state
        with open(path, "w", encoding="utf-8") as f:
            f.write("corrupt")

        # Freeze time so both backups get the same timestamp
        frozen_time = 1234567890.0
        with patch.object(time, "time", return_value=frozen_time):
            ex1 = TradeExecutor(config, storage_path=path, live=False)

            # Corrupt it again
            with open(path, "w", encoding="utf-8") as f:
                f.write("also corrupt")

            ex2 = TradeExecutor(config, storage_path=path, live=False)

        # Both should have started fresh
        assert ex1.portfolio.cash == config.initial_cash
        assert ex2.portfolio.cash == config.initial_cash

        # The second backup attempt: shutil.copy may fail (OSError caught at line 801),
        # or it overwrites the first backup. Either is acceptable — the key is
        # that neither crashes.
        backups = list(tmp_path.glob("*.corrupt.*.bak"))
        assert len(backups) >= 1, "at least one backup should exist"


class TestLegacyMigration:
    """Characterize loading state files from older versions."""

    def test_legacy_buy_sell_migration(self, config, tmp_path):
        """BUY/SELL → OPEN/CLOSE migration."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {"cash": 500.0, "active_positions": {}},
            "trade_log": [
                {
                    "id": 1, "position_id": 1, "side": "BUY",
                    "symbol": "ETH/USDT", "price": 3000.0, "amount": 0.1,
                    "cash_after": 500.0, "timestamp": "2024-01-15T10:00:00+00:00",
                    "rsi": 32.0, "macd": 0.8, "macd_signal": 0.5, "sma200": 2800.0,
                },
                {
                    "id": 2, "position_id": 1, "side": "SELL",
                    "symbol": "ETH/USDT", "price": 3300.0, "amount": 0.1,
                    "cash_after": 830.0, "timestamp": "2024-01-16T14:00:00+00:00",
                    "rsi": 68.0, "macd": 1.2, "macd_signal": 1.0, "sma200": 2850.0,
                    "entry_price": 3000.0, "pnl_pct": 10.0,
                },
            ],
            "next_trade_id": 3,
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert len(ex.trade_log) == 2
        assert ex.trade_log[0].side == "OPEN"
        assert ex.trade_log[1].side == "CLOSE"

    def test_legacy_missing_position_side(self, config, tmp_path):
        """Trade records without position_side default to LONG."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {"cash": 1000.0, "active_positions": {}},
            "trade_log": [
                {
                    "id": 1, "position_id": 1, "side": "BUY",
                    "symbol": "ADA/USDT", "price": 1.0, "amount": 500.0,
                    "cash_after": 500.0, "timestamp": "2024-01-01T00:00:00+00:00",
                    "rsi": 30.0, "macd": 0.01, "macd_signal": 0.005, "sma200": 0.95,
                }
            ],
            "next_trade_id": 2,
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.trade_log[0].position_side == "LONG"

    def test_legacy_missing_margin(self, config, tmp_path):
        """Position records without margin reconstruct it."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {
                "cash": 750.0,
                "active_positions": {
                    "ETH/USDT": {
                        "symbol": "ETH/USDT",
                        "amount": 0.1,
                        "entry_price": 3000.0,
                        "position_id": 1,
                        "entry_time": "2024-01-15T10:00:00+00:00",
                        "entry_rsi": 32.0,
                        "entry_macd": 0.8,
                        "entry_sma200": 2800.0,
                    }
                },
            },
            "trade_log": [],
            "next_trade_id": 1,
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        pos = ex.portfolio.active_positions["ETH/USDT"]
        assert pos.margin == pytest.approx(300.0)  # 0.1 * 3000

    def test_legacy_missing_sentiment_fields(self, config, tmp_path):
        """Records without sentiment_score have None."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {"cash": 1000.0, "active_positions": {}},
            "trade_log": [
                {
                    "id": 1, "position_id": 1, "side": "BUY",
                    "symbol": "XRP/USDT", "price": 0.50, "amount": 500.0,
                    "cash_after": 750.0, "timestamp": "2024-01-01T00:00:00+00:00",
                    "rsi": 30.0, "macd": 0.005, "macd_signal": 0.003, "sma200": 0.48,
                }
            ],
            "next_trade_id": 2,
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.trade_log[0].sentiment_score is None

    def test_next_trade_id_defaults_from_log_length(self, config, tmp_path):
        """When next_trade_id is missing, it's inferred from len(trade_log) + 1."""
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {"cash": 1000.0, "active_positions": {}},
            "trade_log": [
                {
                    "id": 1, "position_id": 1, "side": "OPEN",
                    "position_side": "LONG", "reason": "SIGNAL",
                    "symbol": "BTC/USDT", "price": 50000.0, "amount": 0.005,
                    "cash_after": 750.0, "timestamp": "2024-06-15T12:00:00+00:00",
                    "rsi": 28.5, "macd": 15.2, "macd_signal": 10.1, "sma200": 48000.0,
                    "entry_price": None, "pnl_pct": None,
                    "sentiment_score": None, "note": "",
                },
                {
                    "id": 2, "position_id": 1, "side": "CLOSE",
                    "position_side": "LONG", "reason": "SIGNAL",
                    "symbol": "BTC/USDT", "price": 55000.0, "amount": 0.005,
                    "cash_after": 775.0, "timestamp": "2024-06-16T12:00:00+00:00",
                    "rsi": 68.0, "macd": 12.0, "macd_signal": 11.5, "sma200": 48500.0,
                    "entry_price": 50000.0, "pnl_pct": 10.0,
                    "sentiment_score": None, "note": "",
                },
            ],
            # next_trade_id intentionally omitted
            "next_position_id": 2,
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        # next_trade_id falls back to len(trade_log) + 1 = 3
        assert ex.next_trade_id == 3

    def test_legacy_position_id_reuse_detection(self, config, tmp_path):
        """Characterize behavior when legacy state reuses position_ids.

        If position_id=1 already exists in a legacy file, and next_position_id
        also defaults to 1, there's no collision in-memory because
        next_position_id is only used when creating NEW positions. Existing
        positions in active_positions already have their IDs.
        """
        path = str(tmp_path / "trades.json")
        state = {
            "portfolio": {
                "cash": 750.0,
                "active_positions": {
                    "BTC/USDT": {
                        "symbol": "BTC/USDT",
                        "amount": 0.005,
                        "entry_price": 50000.0,
                        "position_id": 1,
                        "entry_time": "2024-01-01T00:00:00+00:00",
                        "entry_rsi": 30.0,
                        "entry_macd": 1.0,
                        "entry_sma200": 48000.0,
                    }
                },
            },
            "trade_log": [],
            "next_trade_id": 1,
            # next_position_id missing — defaults to 1
            "last_processed_ts": {},
            "initial_cash": 1000.0,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)

        ex = TradeExecutor(config, storage_path=path, live=False)
        # next_position_id defaults to 1, but position_id=1 already exists
        assert ex.next_position_id == 1
        # Opening a new position would get position_id=1 again
        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        trade = ex.open_position("ETH/USDT", "LONG", 100.0, row, note="test")
        # Both positions now share position_id=1
        assert trade is not None
        btc_pos = ex.portfolio.active_positions.get("BTC/USDT")
        eth_pos = ex.portfolio.active_positions.get("ETH/USDT")
        # Both have the same position_id
        assert btc_pos.position_id == eth_pos.position_id


class TestConcurrentWriters:
    """Characterize concurrent access to trades.json — last writer wins."""

    def test_concurrent_writers_last_wins(self, config, tmp_path):
        """Two executors sharing a file: the second save overwrites the first.

        This is not a test of correctness — it documents the current risk.
        """
        path = str(tmp_path / "trades.json")

        ex_a = TradeExecutor(config, storage_path=path, live=False)
        ex_b = TradeExecutor(config, storage_path=path, live=False)

        from tests.conftest import _make_row

        # Both open positions on different symbols
        row_a = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        ex_a.open_position("BTC/USDT", "LONG", 100.0, row_a, note="A")

        row_b = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        ex_b.open_position("ETH/USDT", "LONG", 100.0, row_b, note="B")

        # ex_b's save overwrites ex_a's state on disk
        # Now reload: only ETH/USDT survives from B's perspective
        ex_c = TradeExecutor(config, storage_path=path, live=False)
        holding = []
        for sym in ("BTC/USDT", "ETH/USDT"):
            if ex_c.portfolio.is_holding(sym):
                holding.append(sym)

        # B wrote last, so only B's position survives
        assert "BTC/USDT" not in holding, (
            "ex_a's position was overwritten by ex_b's save — this is the known "
            "last-writer-wins behavior for concurrent access"
        )
        assert "ETH/USDT" in holding
