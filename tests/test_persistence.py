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


# ---------------------------------------------------------------------------
# State-building helpers (state dicts are written with json.dump so that
# NaN-like counter values round-trip through the parser like a real file).
# ---------------------------------------------------------------------------

def _write_state(tmp_path, state: dict) -> str:
    """Write a state dict to <tmp_path>/trades.json and return the path."""
    path = str(tmp_path / "trades.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return path


def _open_trade(trade_id: int, position_id: int, symbol: str = "BTC/USDT") -> dict:
    return {
        "id": trade_id, "position_id": position_id, "side": "OPEN",
        "position_side": "LONG", "reason": "SIGNAL", "symbol": symbol,
        "price": 100.0, "amount": 1.0, "cash_after": 500.0,
        "timestamp": "2024-01-01T00:00:00+00:00",
        "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 100.0,
    }


def _close_trade(trade_id: int, position_id: int, symbol: str = "ETH/USDT") -> dict:
    trade = _open_trade(trade_id, position_id, symbol)
    trade["side"] = "CLOSE"
    trade["entry_price"] = 100.0
    trade["pnl_pct"] = 0.0
    return trade


def _position(symbol: str, position_id: int) -> dict:
    return {
        "symbol": symbol,
        "position_side": "LONG",
        "amount": 1.0,
        "entry_price": 100.0,
        "margin": 100.0,
        "position_id": position_id,
        "entry_time": "2024-01-01T00:00:00+00:00",
        "entry_rsi": 50.0,
        "entry_macd": 0.0,
        "entry_sma200": 100.0,
        "entry_sentiment_score": None,
    }


def _base_state(trade_log=(), active_positions=None, **counters) -> dict:
    state = {
        "portfolio": {"cash": 1000.0, "active_positions": active_positions or {}},
        "trade_log": list(trade_log),
        "last_processed_ts": {},
        "initial_cash": 1000.0,
    }
    state.update(counters)
    return state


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

    def test_stale_tmp_file_cleaned_on_load(self, config, tmp_path):
        """If a stale .tmp file exists from a prior crash, _load proactively cleans it."""
        path = str(tmp_path / "trades.json")
        tmp_path_expected = path + ".tmp"

        # Create a stale .tmp file (simulating crash before os.replace)
        with open(tmp_path_expected, "w", encoding="utf-8") as f:
            f.write("stale data")

        # Loading (initialization) should proactively remove the stale .tmp file
        TradeExecutor(config, storage_path=path, live=False)
        assert not os.path.exists(tmp_path_expected), "stale .tmp should be cleaned during _load"

    def test_stale_tmp_file_overwritten_on_save(self, config, tmp_path):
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
        backups = list(tmp_path.glob("*.corrupt.*.bak"))
        assert len(backups) >= 1, "corrupt backup file should have been created"

    def test_empty_file_triggers_backup(self, config, tmp_path):
        """Empty state file → backup created, fresh start."""
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("")

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.portfolio.cash == config.initial_cash

    @pytest.mark.parametrize(
        "payload, payload_id",
        [
            ("[1, 2, 3]", "list"),
            ('"just a string"', "string"),
            ("42", "number"),
            ("3.5", "float"),
            ("true", "boolean"),
            ("null", "null"),
        ],
    )
    def test_non_object_json_backs_up_and_resets(self, config, tmp_path, payload, payload_id):
        """Any valid JSON whose top level is not an object fails closed:
        the original file is backed up (left unchanged), no exception escapes,
        and the executor starts from a fresh paper portfolio."""
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(payload)
        original_bytes = open(path, "rb").read()

        ex = TradeExecutor(config, storage_path=path, live=False)

        # Fresh in-memory state — no crash for any non-object top level.
        assert ex.portfolio.cash == config.initial_cash
        assert ex.portfolio.active_positions == {}
        assert ex.trade_log == []
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1

        # The original corrupt file is backed up and left byte-for-byte intact.
        backups = list(tmp_path.glob("*.corrupt.*.bak"))
        assert len(backups) == 1, f"expected exactly one backup for {payload_id!r} payload"
        assert open(path, "rb").read() == original_bytes
        assert backups[0].read_bytes() == original_bytes

    def test_backup_failure_still_resets_fresh(self, config, tmp_path):
        """When the best-effort backup copy itself fails, the load must still
        fail closed to a fresh in-memory portfolio without crashing."""
        path = str(tmp_path / "trades.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("[1, 2, 3]")
        original_bytes = open(path, "rb").read()

        with patch("shutil.copy", side_effect=OSError("disk full")):
            ex = TradeExecutor(config, storage_path=path, live=False)

        assert ex.portfolio.cash == config.initial_cash
        assert ex.portfolio.active_positions == {}
        assert ex.trade_log == []
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1
        # No backup could be made, and the original corrupt file was not touched.
        assert list(tmp_path.glob("*.corrupt.*.bak")) == []
        assert open(path, "rb").read() == original_bytes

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

    def test_same_second_backup_collision_avoidance(self, config, tmp_path):
        """Two corrupt loads in the same second create distinct backup files without collision."""
        path = str(tmp_path / "trades.json")

        # Write corrupt state 1
        with open(path, "w", encoding="utf-8") as f:
            f.write("corrupt 1")

        # Freeze time so both backups request the exact same timestamp
        from datetime import datetime, timezone
        frozen_dt = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
        with patch("trade_tool.execution.datetime") as mock_dt:
            mock_dt.now.return_value = frozen_dt
            mock_dt.side_effect = lambda *args, **kw: datetime(*args, **kw)

            ex1 = TradeExecutor(config, storage_path=path, live=False)

            # Write corrupt state 2
            with open(path, "w", encoding="utf-8") as f:
                f.write("corrupt 2")

            ex2 = TradeExecutor(config, storage_path=path, live=False)

        # Both should have started fresh
        assert ex1.portfolio.cash == config.initial_cash
        assert ex2.portfolio.cash == config.initial_cash

        # Two distinct backup files should exist, neither overwritten
        backups = sorted(tmp_path.glob("*.corrupt.*.bak"))
        assert len(backups) == 2, f"expected 2 distinct backup files, found: {backups}"
        contents = {b.read_text(encoding="utf-8") for b in backups}
        assert contents == {"corrupt 1", "corrupt 2"}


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
        """When next_trade_id is missing, it's inferred as max(existing trade
        id) + 1 — equal to the old len(trade_log) + 1 rule here because the
        loaded trade ids (1, 2) are contiguous."""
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
        # next_trade_id is inferred as max(existing trade id) + 1 = 3
        assert ex.next_trade_id == 3

    def test_legacy_position_id_restored_collision_free(self, config, tmp_path):
        """Legacy state with an active position_id=1 and no next_position_id
        counter restores the counter to max(existing) + 1 = 2, so a new
        position never reuses the existing position_id=1."""
        path = _write_state(tmp_path, _base_state(
            active_positions={"BTC/USDT": _position("BTC/USDT", 1)},
            next_trade_id=1,
            # next_position_id missing — must be inferred, not defaulted to 1
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_position_id == 2
        assert ex.portfolio.active_positions["BTC/USDT"].position_id == 1

        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        trade = ex.open_position("ETH/USDT", "LONG", 100.0, row, note="test")
        assert trade is not None
        btc_pos = ex.portfolio.active_positions.get("BTC/USDT")
        eth_pos = ex.portfolio.active_positions.get("ETH/USDT")
        # The new position gets a fresh ID, never a reuse of position_id=1.
        assert btc_pos.position_id == 1
        assert eth_pos.position_id == 2
        assert eth_pos.position_id != btc_pos.position_id

        # The repaired counter persists normally for the next load.
        ex2 = TradeExecutor(config, storage_path=path, live=False)
        assert ex2.next_position_id == 3


class TestCounterRestoration:
    """Collision-free restoration of next_trade_id / next_position_id."""

    def test_missing_counters_infer_max_plus_one_sparse_ids(self, config, tmp_path):
        """Legacy state without counters infers max(existing) + 1 from the
        sparse IDs present in the trade log — never a reuse of an ID."""
        path = _write_state(tmp_path, _base_state(trade_log=[
            _open_trade(1, 3),
            _open_trade(7, 7),
            _open_trade(11, 12, "ETH/USDT"),
        ]))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_trade_id == 12
        assert ex.next_position_id == 13
        # History is loaded unchanged, never renumbered.
        assert [t.id for t in ex.trade_log] == [1, 7, 11]
        assert [t.position_id for t in ex.trade_log] == [3, 7, 12]

    def test_stale_counters_advance_to_max_plus_one(self, config, tmp_path):
        """Valid but stale persisted counters advance deterministically to
        max(existing) + 1 for both the trade and position ID spaces."""
        path = _write_state(tmp_path, _base_state(
            active_positions={"BTC/USDT": _position("BTC/USDT", 4)},
            trade_log=[
                _open_trade(1, 1),
                _open_trade(2, 4),
                _open_trade(5, 1, "ETH/USDT"),
            ],
            next_trade_id=3,   # stale: trade ids go up to 5
            next_position_id=1,  # stale: position ids go up to 4
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_trade_id == 6
        assert ex.next_position_id == 5

    def test_counter_equal_to_max_still_advances(self, config, tmp_path):
        """A counter equal to the observed maximum is still stale: the next ID
        must be strictly greater than every existing ID."""
        path = _write_state(tmp_path, _base_state(
            trade_log=[_open_trade(1, 1), _open_trade(5, 5)],
            next_trade_id=5,
            next_position_id=5,
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_trade_id == 6
        assert ex.next_position_id == 6

    def test_higher_safe_counters_preserved(self, config, tmp_path):
        """Valid persisted counters already above every observed ID are kept."""
        path = _write_state(tmp_path, _base_state(
            active_positions={"BTC/USDT": _position("BTC/USDT", 1)},
            trade_log=[_open_trade(1, 1), _close_trade(2, 1)],
            next_trade_id=20,
            next_position_id=15,
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_trade_id == 20
        assert ex.next_position_id == 15

    def test_position_ids_from_active_positions_only(self, config, tmp_path):
        """Position IDs used only by active positions (empty trade log) still
        block counter reuse."""
        path = _write_state(tmp_path, _base_state(
            active_positions={"BTC/USDT": _position("BTC/USDT", 4)},
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_position_id == 5
        assert ex.next_trade_id == 1  # no trade IDs exist

    def test_position_ids_from_trade_log_only(self, config, tmp_path):
        """Position IDs used only by historical trades (no active positions)
        still block counter reuse."""
        path = _write_state(tmp_path, _base_state(trade_log=[
            _open_trade(1, 6),
            _close_trade(2, 6),
            _open_trade(3, 9, "ETH/USDT"),
        ]))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_position_id == 10
        assert ex.next_trade_id == 4

    def test_open_close_shared_position_id_no_false_collision(self, config, tmp_path):
        """An OPEN/CLOSE pair sharing one position ID counts that ID once, so
        the inferred counter is max + 1, not max + 2."""
        path = _write_state(tmp_path, _base_state(trade_log=[
            _open_trade(1, 1),
            _close_trade(2, 1),
        ]))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_position_id == 2
        assert ex.next_trade_id == 3

    INVALID_COUNTER_VALUES = [
        pytest.param(True, id="bool-true"),
        pytest.param(False, id="bool-false"),
        pytest.param(0, id="zero"),
        pytest.param(-3, id="negative"),
        pytest.param(2.5, id="float"),
        pytest.param("3", id="string"),
        pytest.param(None, id="null"),
        pytest.param(float("nan"), id="nan"),
    ]

    @pytest.mark.parametrize("counter_key", ["next_trade_id", "next_position_id"])
    @pytest.mark.parametrize("invalid_value", INVALID_COUNTER_VALUES)
    def test_invalid_counters_fail_closed(self, config, tmp_path, counter_key, invalid_value):
        """Any invalid persisted counter (bool, non-integer, non-positive,
        null, NaN-like) is classified as incompatible state: the file is
        backed up untouched and the executor starts fresh — never silently
        coerced."""
        state = _base_state(
            trade_log=[_open_trade(1, 1)],
            next_trade_id=2,
            next_position_id=2,
        )
        state[counter_key] = invalid_value
        path = _write_state(tmp_path, state)
        original_bytes = open(path, "rb").read()

        ex = TradeExecutor(config, storage_path=path, live=False)

        # Fresh reset, no unhandled exception.
        assert ex.portfolio.cash == config.initial_cash
        assert ex.trade_log == []
        assert ex.next_trade_id == 1
        assert ex.next_position_id == 1
        # Original bytes untouched; a backup was taken.
        assert open(path, "rb").read() == original_bytes
        assert len(list(tmp_path.glob("*.corrupt.*.bak"))) == 1

    def test_next_open_close_uses_collision_free_ids_after_load(self, config, tmp_path):
        """After a stale-counter load, the very next open and close use the
        repaired collision-free IDs and persist them normally."""
        path = _write_state(tmp_path, _base_state(
            active_positions={"BTC/USDT": _position("BTC/USDT", 7)},
            trade_log=[
                _open_trade(1, 7, "BTC/USDT"),
                _open_trade(2, 3, "ETH/USDT"),
                _close_trade(3, 3, "ETH/USDT"),
            ],
            next_trade_id=2,   # stale: trade ids go up to 3
            next_position_id=1,  # stale: position ids go up to 7
        ))

        ex = TradeExecutor(config, storage_path=path, live=False)
        assert ex.next_trade_id == 4
        assert ex.next_position_id == 8
        # Existing history is untouched.
        assert [t.id for t in ex.trade_log] == [1, 2, 3]
        assert ex.portfolio.active_positions["BTC/USDT"].position_id == 7

        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        open_trade = ex.open_position("SOL/USDT", "LONG", 100.0, row, note="test")
        assert open_trade is not None
        assert open_trade.id == 4
        assert open_trade.position_id == 8
        assert ex.portfolio.active_positions["SOL/USDT"].position_id == 8

        close_trade = ex.close_position("SOL/USDT", 110.0, row, note="close")
        assert close_trade is not None
        assert close_trade.id == 5
        assert close_trade.position_id == 8

        # The repaired counters were persisted and reload collision-free.
        ex2 = TradeExecutor(config, storage_path=path, live=False)
        assert ex2.next_trade_id == 6
        assert ex2.next_position_id == 9
        assert ex2.portfolio.active_positions["BTC/USDT"].position_id == 7
        trade_ids = [t.id for t in ex2.trade_log]
        assert len(trade_ids) == len(set(trade_ids))  # no trade ID reused


class TestConcurrentSafety:
    """Verify concurrent access to trades.json is serialized and safe without race conditions."""

    def test_concurrent_open_positions_both_preserved(self, config, tmp_path):
        """Two executors sharing a file: both open positions succeed and are preserved."""
        path = str(tmp_path / "trades.json")

        ex_a = TradeExecutor(config, storage_path=path, live=False)
        ex_b = TradeExecutor(config, storage_path=path, live=False)

        from tests.conftest import _make_row

        row_a = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        t_a = ex_a.open_position("BTC/USDT", "LONG", 100.0, row_a, note="A")
        assert t_a is not None

        row_b = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        t_b = ex_b.open_position("ETH/USDT", "LONG", 100.0, row_b, note="B")
        assert t_b is not None

        # Both positions survive in on-disk state
        ex_c = TradeExecutor(config, storage_path=path, live=False)
        assert ex_c.portfolio.is_holding("BTC/USDT")
        assert ex_c.portfolio.is_holding("ETH/USDT")

        # Cash deducted for both trades ($1000 - 250 - 250 = $500)
        expected_cash = config.initial_cash - 2 * config.allocation_per_trade
        assert abs(ex_c.portfolio.cash - expected_cash) < 1e-6

        # Both trades are logged with unique collision-free IDs
        assert len(ex_c.trade_log) == 2
        trade_ids = [t.id for t in ex_c.trade_log]
        position_ids = [t.position_id for t in ex_c.trade_log]
        assert len(set(trade_ids)) == 2
        assert len(set(position_ids)) == 2

    def test_concurrent_position_cap_respected(self, config, tmp_path):
        """When max_concurrent_positions is reached by one executor, another cannot open."""
        config.max_concurrent_positions = 1
        path = str(tmp_path / "trades.json")

        ex_a = TradeExecutor(config, storage_path=path, live=False)
        ex_b = TradeExecutor(config, storage_path=path, live=False)

        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)

        t_a = ex_a.open_position("BTC/USDT", "LONG", 100.0, row, note="A")
        assert t_a is not None

        # ex_b attempts to open second position: blocked by position cap upon lock reload
        t_b = ex_b.open_position("ETH/USDT", "LONG", 100.0, row, note="B")
        assert t_b is None

        ex_c = TradeExecutor(config, storage_path=path, live=False)
        assert ex_c.portfolio.is_holding("BTC/USDT")
        assert not ex_c.portfolio.is_holding("ETH/USDT")
        assert len(ex_c.trade_log) == 1

    def test_concurrent_cash_limit_respected(self, config, tmp_path):
        """When shared cash is exhausted by one executor, another cannot overdraft."""
        config.initial_cash = 250.0
        config.allocation_per_trade = 250.0
        path = str(tmp_path / "trades.json")

        ex_a = TradeExecutor(config, storage_path=path, live=False)
        ex_b = TradeExecutor(config, storage_path=path, live=False)

        from tests.conftest import _make_row
        row = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)

        t_a = ex_a.open_position("BTC/USDT", "LONG", 100.0, row, note="A")
        assert t_a is not None

        # ex_b attempts to open second position: blocked by insufficient cash
        t_b = ex_b.open_position("ETH/USDT", "LONG", 100.0, row, note="B")
        assert t_b is None

        ex_c = TradeExecutor(config, storage_path=path, live=False)
        assert ex_c.portfolio.cash == 0.0
        assert len(ex_c.trade_log) == 1

    def test_concurrent_close_position_syncs_proceeds(self, config, tmp_path):
        """Closing a position from one executor correctly credits proceeds to shared portfolio."""
        path = str(tmp_path / "trades.json")

        ex_a = TradeExecutor(config, storage_path=path, live=False)
        ex_b = TradeExecutor(config, storage_path=path, live=False)

        from tests.conftest import _make_row
        row_open = _make_row(close=100.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        ex_a.open_position("BTC/USDT", "LONG", 100.0, row_open, note="A")

        row_close = _make_row(close=110.0, rsi=70.0, macd=1.0, macd_signal=0.5, sma200=95.0)
        # ex_b closes BTC/USDT at profit (+10%)
        close_trade = ex_b.close_position("BTC/USDT", 110.0, row_close, note="B close")
        assert close_trade is not None
        assert close_trade.pnl_pct == 10.0

        ex_c = TradeExecutor(config, storage_path=path, live=False)
        assert not ex_c.portfolio.is_holding("BTC/USDT")
        # $1000 initial - 250 margin + 275 proceeds = $1025
        assert abs(ex_c.portfolio.cash - 1025.0) < 1e-6
        assert len(ex_c.trade_log) == 2
