"""Tests for Phase 2A7B — canonical-ID watchlist persistence (WatchlistStore).

Offline filesystem tests only; every store path lives under ``tmp_path``.
No network, no providers, no UI, no trading state.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from trade_tool.watchlists import (
    DEFAULT_WATCHLIST_PATH,
    MAX_ENTRIES,
    SCHEMA_VERSION,
    WatchlistCorruptDataError,
    WatchlistPersistenceError,
    WatchlistStore,
    WatchlistStoreError,
    WatchlistValidationError,
)

# ===================================================================
# Helpers
# ===================================================================

ID_A = "CRYPTO:BINANCE:SPOT:BTC-USDT"
ID_B = "CRYPTO:BINANCE:SPOT:ETH-USDT"
ID_C = "EQUITY:XIST:THYAO"

MODULE_DIR = Path(__file__).resolve().parent.parent
MODULE_SOURCE = (MODULE_DIR / "trade_tool" / "watchlists.py").read_text(
    encoding="utf-8"
)


def _store(tmp_path, name="watchlist.json"):
    return WatchlistStore(str(tmp_path / name))


def _watchlist_path(tmp_path, name="watchlist.json"):
    return tmp_path / name


def _write(tmp_path, text, name="watchlist.json"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


_MISSING = object()


def _json_payload(version=SCHEMA_VERSION, ids=_MISSING):
    return json.dumps(
        {"version": version, "canonical_ids": [] if ids is _MISSING else ids},
        indent=2,
    )


def _dir_names(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir())


# ===================================================================
# Missing file behavior
# ===================================================================


class TestMissingFile:
    def test_load_missing_file_returns_empty_tuple_without_creation(self, tmp_path):
        store = _store(tmp_path)
        assert store.load() == ()
        assert not _watchlist_path(tmp_path).exists()
        assert _dir_names(tmp_path) == []

    def test_default_construction_and_load_create_no_files(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        assert store._path == DEFAULT_WATCHLIST_PATH
        assert not _watchlist_path(tmp_path).exists()
        assert store.load() == ()
        assert _dir_names(tmp_path) == []

    def test_import_creates_no_files(self, tmp_path):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(MODULE_DIR) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-c", "import trade_tool.watchlists"],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        assert _dir_names(tmp_path) == []

    def test_remove_from_missing_file_rejected_without_creation(self, tmp_path):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.remove(ID_A)
        assert not _watchlist_path(tmp_path).exists()
        assert _dir_names(tmp_path) == []


# ===================================================================
# Filesystem read failures
# ===================================================================


class TestLoadPersistenceErrors:
    def test_read_failure_is_persistence_error_not_corrupt(self, tmp_path,
                                                           monkeypatch):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        before = _watchlist_path(tmp_path).read_bytes()

        def boom(*args, **kwargs):
            raise OSError("simulated read failure")

        monkeypatch.setattr("builtins.open", boom)
        with pytest.raises(WatchlistPersistenceError):
            store.load()
        assert _watchlist_path(tmp_path).read_bytes() == before


# ===================================================================
# Round trip and schema
# ===================================================================


class TestRoundTrip:
    def test_save_load_round_trip_preserves_order(self, tmp_path):
        store = _store(tmp_path)
        snapshot = store.save([ID_A, ID_C, ID_B])
        assert snapshot == (ID_A, ID_C, ID_B)
        assert _watchlist_path(tmp_path).exists()
        assert store.load() == (ID_A, ID_C, ID_B)

    def test_persists_across_store_instances(self, tmp_path):
        _store(tmp_path).save([ID_A, ID_C, ID_B])
        assert _store(tmp_path).load() == (ID_A, ID_C, ID_B)

    def test_save_is_deterministic_and_byte_exact(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A, ID_C])
        first = _watchlist_path(tmp_path).read_bytes()
        store.save([ID_A, ID_C])
        assert _watchlist_path(tmp_path).read_bytes() == first
        expected = (
            "{\n"
            '  "version": 1,\n'
            '  "canonical_ids": [\n'
            f'    "{ID_A}",\n'
            f'    "{ID_C}"\n'
            "  ]\n"
            "}"
        )
        assert first.decode("utf-8") == expected

    def test_exact_schema_keys_and_version(self, tmp_path):
        _store(tmp_path).save([ID_A])
        payload = json.loads(_watchlist_path(tmp_path).read_text(encoding="utf-8"))
        assert list(payload.keys()) == ["version", "canonical_ids"]
        assert payload["version"] == SCHEMA_VERSION == 1
        assert payload["canonical_ids"] == [ID_A]
        assert all(isinstance(entry, str) for entry in payload["canonical_ids"])

    def test_empty_save_writes_valid_schema(self, tmp_path):
        store = _store(tmp_path)
        assert store.save([]) == ()
        assert _watchlist_path(tmp_path).exists()
        expected = '{\n  "version": 1,\n  "canonical_ids": []\n}'
        assert _watchlist_path(tmp_path).read_text(encoding="utf-8") == expected
        assert store.load() == ()

    def test_save_returns_tuple_snapshot(self, tmp_path):
        snapshot = _store(tmp_path).save([ID_A, ID_B])
        assert type(snapshot) is tuple
        assert snapshot == (ID_A, ID_B)


# ===================================================================
# Invalid save payloads
# ===================================================================


class TestRejectInvalidSave:
    @pytest.mark.parametrize("bad", ["", "   ", "\t", "\n  "],
                             ids=["empty", "spaces", "tab", "newline"])
    def test_save_rejects_blank_ids(self, tmp_path, bad):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save([ID_A, bad])
        assert not _watchlist_path(tmp_path).exists()

    @pytest.mark.parametrize("bad", [None, 42, 1.5, True, ["x"], {"id": 1}],
                             ids=["none", "int", "float", "bool", "list", "dict"])
    def test_save_rejects_non_string_entries(self, tmp_path, bad):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save([ID_A, bad])
        assert not _watchlist_path(tmp_path).exists()

    def test_save_rejects_bare_string_payload(self, tmp_path):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save(ID_A)  # type: ignore[arg-type]
        assert not _watchlist_path(tmp_path).exists()

    def test_save_rejects_non_iterable_payload(self, tmp_path):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save(None)  # type: ignore[arg-type]
        with pytest.raises(WatchlistValidationError):
            store.save(42)  # type: ignore[arg-type]
        assert not _watchlist_path(tmp_path).exists()

    def test_save_rejects_duplicates(self, tmp_path):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save([ID_A, ID_B, ID_A])
        assert not _watchlist_path(tmp_path).exists()

    def test_save_rejects_over_bound(self, tmp_path):
        ids = [f"CRYPTO:BINANCE:SPOT:TOKEN-{i:03d}" for i in range(MAX_ENTRIES + 1)]
        with pytest.raises(WatchlistValidationError):
            _store(tmp_path).save(ids)
        assert not _watchlist_path(tmp_path).exists()

    def test_save_accepts_exactly_bound(self, tmp_path):
        ids = [f"CRYPTO:BINANCE:SPOT:TOKEN-{i:03d}" for i in range(MAX_ENTRIES)]
        snapshot = _store(tmp_path).save(ids)
        assert len(snapshot) == MAX_ENTRIES
        assert _store(tmp_path).load() == tuple(ids)

    def test_failed_save_leaves_existing_file_unchanged(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        before = _watchlist_path(tmp_path).read_bytes()
        with pytest.raises(WatchlistValidationError):
            store.save([ID_A, ID_A])
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert store.load() == (ID_A, ID_B)


# ===================================================================
# Explicit ordered save input (list/tuple only)
# ===================================================================


class TestOrderedSaveInput:
    def test_list_and_tuple_inputs_serialize_identically(self, tmp_path):
        list_store = _store(tmp_path, "list.json")
        tuple_store = _store(tmp_path, "tuple.json")
        list_store.save([ID_A, ID_C, ID_B])
        tuple_store.save((ID_A, ID_C, ID_B))
        assert list_store.load() == (ID_A, ID_C, ID_B)
        assert tuple_store.load() == (ID_A, ID_C, ID_B)
        assert (_watchlist_path(tmp_path, "list.json").read_bytes()
                == _watchlist_path(tmp_path, "tuple.json").read_bytes())

    def test_tuple_input_preserves_order(self, tmp_path):
        store = _store(tmp_path)
        snapshot = store.save((ID_C, ID_B, ID_A))
        assert snapshot == (ID_C, ID_B, ID_A)
        assert store.load() == (ID_C, ID_B, ID_A)

    @pytest.mark.parametrize(
        "bad",
        [
            {ID_A, ID_B},
            frozenset({ID_A, ID_B}),
            {"first": ID_A},
            (entry for entry in [ID_A]),
            ID_A,
        ],
        ids=["set", "frozenset", "dict", "generator", "bare-string"],
    )
    def test_save_rejects_unordered_or_lazy_inputs_before_write(self, tmp_path, bad):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.save(bad)  # type: ignore[arg-type]
        assert not _watchlist_path(tmp_path).exists()
        assert _dir_names(tmp_path) == []


# ===================================================================
# Corrupt persisted files fail closed (never overwritten)
# ===================================================================


class TestCorruptLoadFailClosed:
    @pytest.mark.parametrize(
        "raw",
        ["{", "not json at all", "[]", "[1, 2, 3]",
         '"canonical ids as a string"', "5", "null"],
        ids=["truncated", "text", "list-root", "int-list-root",
             "string-root", "number-root", "null-root"],
    )
    def test_malformed_or_wrong_root_rejected_without_overwrite(self, tmp_path, raw):
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before

    @pytest.mark.parametrize(
        "payload",
        [
            {"version": 1, "canonical_ids": [], "extra": True},
            {"version": 1, "canonical_ids": [], "provider_metadata": "x"},
            {"canonical_ids": []},
            {"version": 1},
            {"version": 1, "canonical_ids": [], "CANONICAL_IDS": []},
        ],
        ids=["unknown-key", "provider-metadata", "missing-version",
             "missing-ids", "duplicate-shaped-key"],
    )
    def test_unknown_or_missing_keys_rejected_without_overwrite(self, tmp_path, payload):
        raw = json.dumps(payload)
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before

    @pytest.mark.parametrize("version", [0, 2, 999, "1", 1.0, True, None],
                             ids=["zero", "two", "large", "string", "float",
                                  "bool", "null"])
    def test_unsupported_version_rejected_without_overwrite(self, tmp_path, version):
        raw = _json_payload(version=version)
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before

    @pytest.mark.parametrize("ids", [{}, "CRYPTO:BINANCE:SPOT:BTC-USDT", 5, None,
                                     {"x": 1}],
                             ids=["dict", "string", "number", "null", "object"])
    def test_canonical_ids_wrong_type_rejected_without_overwrite(self, tmp_path, ids):
        raw = _json_payload(ids=ids)
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before

    @pytest.mark.parametrize(
        "ids",
        [[""], ["   "], [None], [5], [ID_A, ID_A],
         [f"CRYPTO:BINANCE:SPOT:TOKEN-{i:03d}" for i in range(MAX_ENTRIES + 1)]],
        ids=["blank", "whitespace", "null-entry", "int-entry", "duplicate",
             "over-bound"],
    )
    def test_invalid_entries_rejected_without_overwrite(self, tmp_path, ids):
        raw = _json_payload(ids=ids)
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before

    def test_add_and_remove_fail_closed_on_corrupt_file(self, tmp_path):
        path = _write(tmp_path, "{{{")
        before = path.read_bytes()
        store = _store(tmp_path)
        with pytest.raises(WatchlistCorruptDataError):
            store.add(ID_A)
        with pytest.raises(WatchlistCorruptDataError):
            store.remove(ID_A)
        assert path.read_bytes() == before

    def test_invalid_utf8_rejected_without_touching_bytes(self, tmp_path):
        raw_bytes = (
            b'{\n'
            b'  "version": 1,\n'
            b'  "canonical_ids": ["CRYPTO:BINANCE:SPOT:BTC-\xff-USDT"]\n'
            b'}'
        )
        path = _watchlist_path(tmp_path)
        path.write_bytes(raw_bytes)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before
        assert _dir_names(tmp_path) == ["watchlist.json"]

    @pytest.mark.parametrize(
        "raw",
        [
            '{\n  "version": 1,\n  "version": 2,\n  "canonical_ids": []\n}',
            '{\n  "version": 1,\n  "canonical_ids": [],\n'
            '  "canonical_ids": ["EQUITY:XIST:THYAO"]\n}',
        ],
        ids=["duplicate-version", "duplicate-canonical-ids"],
    )
    def test_duplicate_object_keys_rejected_without_overwrite(self, tmp_path, raw):
        path = _write(tmp_path, raw)
        before = path.read_bytes()
        with pytest.raises(WatchlistCorruptDataError):
            _store(tmp_path).load()
        assert path.read_bytes() == before


# ===================================================================
# Add / remove
# ===================================================================


class TestAddRemove:
    def test_add_appends_preserving_order(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_C, ID_A])
        snapshot = store.add(ID_B)
        assert type(snapshot) is tuple
        assert snapshot == (ID_C, ID_A, ID_B)
        assert store.load() == (ID_C, ID_A, ID_B)

    def test_add_persists_to_disk(self, tmp_path):
        store = _store(tmp_path)
        assert store.add(ID_A) == (ID_A,)
        assert _store(tmp_path).load() == (ID_A,)

    def test_add_duplicate_rejected_file_unchanged(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        before = _watchlist_path(tmp_path).read_bytes()
        with pytest.raises(WatchlistValidationError):
            store.add(ID_A)
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert store.load() == (ID_A, ID_B)

    @pytest.mark.parametrize("bad", ["", "   ", "\t\n", None, 42, 1.5, True,
                                     ["x"], {"id": 1}],
                             ids=["empty", "spaces", "ws", "none", "int",
                                  "float", "bool", "list", "dict"])
    def test_add_rejects_blank_and_non_string_ids(self, tmp_path, bad):
        store = _store(tmp_path)
        with pytest.raises(WatchlistValidationError):
            store.add(bad)
        assert not _watchlist_path(tmp_path).exists()

    def test_add_at_bound_rejected(self, tmp_path):
        store = _store(tmp_path)
        ids = [f"CRYPTO:BINANCE:SPOT:TOKEN-{i:03d}" for i in range(MAX_ENTRIES)]
        store.save(ids)
        before = _watchlist_path(tmp_path).read_bytes()
        with pytest.raises(WatchlistValidationError):
            store.add(ID_A)
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert len(store.load()) == MAX_ENTRIES

    def test_remove_preserves_remaining_order(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_C, ID_A, ID_B])
        snapshot = store.remove(ID_A)
        assert type(snapshot) is tuple
        assert snapshot == (ID_C, ID_B)
        assert store.load() == (ID_C, ID_B)

    def test_remove_absent_rejected_file_unchanged(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A])
        before = _watchlist_path(tmp_path).read_bytes()
        with pytest.raises(WatchlistValidationError):
            store.remove(ID_B)
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert store.load() == (ID_A,)

    @pytest.mark.parametrize("bad", ["", "   ", None, 42, ["x"]],
                             ids=["empty", "spaces", "none", "int", "list"])
    def test_remove_rejects_blank_and_non_string_ids(self, tmp_path, bad):
        store = _store(tmp_path)
        store.save([ID_A])
        before = _watchlist_path(tmp_path).read_bytes()
        with pytest.raises(WatchlistValidationError):
            store.remove(bad)
        assert _watchlist_path(tmp_path).read_bytes() == before

    def test_remove_last_entry_leaves_empty_persisted_watchlist(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A])
        assert store.remove(ID_A) == ()
        assert _watchlist_path(tmp_path).exists()
        assert _store(tmp_path).load() == ()


# ===================================================================
# Immutable snapshots
# ===================================================================


class TestImmutableSnapshots:
    def test_load_returns_tuple(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        snapshot = store.load()
        assert type(snapshot) is tuple
        assert snapshot == (ID_A, ID_B)

    def test_snapshot_cannot_mutate_store(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        snapshot = store.load()
        with pytest.raises(TypeError):
            snapshot[0] = ID_C  # type: ignore[index]
        assert store.load() == (ID_A, ID_B)

    def test_save_input_list_is_not_aliased(self, tmp_path):
        store = _store(tmp_path)
        ids = [ID_A, ID_B]
        store.save(ids)
        ids.append(ID_C)
        ids[0] = "EQUITY:XNAS:AAPL"
        assert store.load() == (ID_A, ID_B)


# ===================================================================
# Atomic save and temp cleanup
# ===================================================================


class TestAtomicSave:
    def test_save_uses_same_directory_temp_and_os_replace(self, tmp_path,
                                                          monkeypatch):
        store = _store(tmp_path)
        real_replace = os.replace
        calls = []

        def spy_replace(src, dst):
            calls.append((src, dst))
            return real_replace(src, dst)

        monkeypatch.setattr("trade_tool.watchlists.os.replace", spy_replace)
        store.save([ID_A, ID_B])
        assert len(calls) == 1
        src, dst = calls[0]
        assert os.path.dirname(os.path.abspath(src)) == str(tmp_path)
        assert os.path.abspath(dst) == str(_watchlist_path(tmp_path))
        assert store.load() == (ID_A, ID_B)
        assert _dir_names(tmp_path) == ["watchlist.json"]

    def test_failed_replace_preserves_original_and_cleans_temp(self, tmp_path,
                                                               monkeypatch):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        before = _watchlist_path(tmp_path).read_bytes()

        def boom(src, dst):
            raise OSError("simulated replace failure")

        monkeypatch.setattr("trade_tool.watchlists.os.replace", boom)
        with pytest.raises(WatchlistPersistenceError):
            store.save([ID_C])
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert _dir_names(tmp_path) == ["watchlist.json"]
        assert store.load() == (ID_A, ID_B)

    def test_failed_write_preserves_original_and_cleans_temp(self, tmp_path,
                                                             monkeypatch):
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        before = _watchlist_path(tmp_path).read_bytes()

        def boom(obj, fp, **kwargs):
            raise OSError("simulated write failure")

        monkeypatch.setattr("trade_tool.watchlists.json.dump", boom)
        with pytest.raises(WatchlistPersistenceError):
            store.save([ID_C])
        assert _watchlist_path(tmp_path).read_bytes() == before
        assert _dir_names(tmp_path) == ["watchlist.json"]
        assert store.load() == (ID_A, ID_B)

    def test_successful_save_leaves_no_temp_files(self, tmp_path):
        store = _store(tmp_path)
        store.save([ID_A])
        store.add(ID_B)
        store.remove(ID_A)
        assert _dir_names(tmp_path) == ["watchlist.json"]


# ===================================================================
# trades.json isolation
# ===================================================================


class TestTradesJsonIsolation:
    def test_trades_json_content_and_hash_untouched(self, tmp_path):
        trades = tmp_path / "trades.json"
        trades.write_text(
            '{"portfolio": {"cash": 123.45}, "trade_log": []}',
            encoding="utf-8",
        )
        before = trades.read_bytes()
        before_hash = hashlib.sha256(before).hexdigest()
        store = _store(tmp_path)
        store.save([ID_A, ID_B])
        store.add(ID_C)
        store.remove(ID_A)
        after = trades.read_bytes()
        assert after == before
        assert hashlib.sha256(after).hexdigest() == before_hash

    def test_store_refuses_trades_json_path(self, tmp_path):
        with pytest.raises(ValueError):
            WatchlistStore(str(tmp_path / "trades.json"))
        with pytest.raises(ValueError):
            WatchlistStore(str(tmp_path / "TRADES.JSON"))

    def test_module_source_never_references_trades_json(self):
        lines = [
            line for line in MODULE_SOURCE.splitlines()
            if "trades.json" in line
        ]
        # The only permitted mentions are the constructor's refusal guard.
        assert len(lines) == 2
        for line in lines:
            assert "trades.json" in line
            assert "os.path.basename" in line or "must not use" in line


# ===================================================================
# Module purity (no network / provider / UI / trading behavior)
# ===================================================================


class TestModulePurity:
    def test_imports_are_stdlib_only(self):
        tree = ast.parse(MODULE_SOURCE)
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add((node.module or "").split(".")[0])
        assert modules
        assert modules <= {"__future__", "json", "os", "tempfile", "typing"}

    def test_no_network_ui_trading_or_provider_identifiers(self):
        for token in (
            "requests", "ccxt", "streamlit", "pandas", "numpy",
            "socket", "urllib", "urlopen", "http",
            "market_data", "trade_tool.execution", "trade_tool.pipeline",
            "trade_tool.cli", "trade_tool.sentiment",
            "trade_tool.streamlit_app", "trade_tool.market_data",
        ):
            assert token not in MODULE_SOURCE, (
                f"forbidden identifier {token!r} in watchlists.py"
            )
        assert "Phase 2A7B" in MODULE_SOURCE

    def test_dedicated_error_hierarchy(self):
        assert issubclass(WatchlistStoreError, Exception)
        for cls in (WatchlistCorruptDataError, WatchlistPersistenceError,
                    WatchlistValidationError):
            assert issubclass(cls, WatchlistStoreError)
