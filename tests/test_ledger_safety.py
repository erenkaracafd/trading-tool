"""A reset or a blocked file never loses a trade record (issue #185)."""

from __future__ import annotations

import builtins
import inspect
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.conftest import _make_row
from tests.test_pipeline import _flat_df
from tests.test_streamlit_app import (
    _make_mock_plotly_module,
    _make_mock_streamlit_module,
    _run_with_mocks,
)
from trade_tool import cli, pipeline, streamlit_app
from trade_tool.execution import TradeExecutor
from trade_tool.locking import FileLock


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    return tmp_path / "trades.json"


def _executor(config, path: Path, **kwargs) -> TradeExecutor:
    return TradeExecutor(config, storage_path=str(path), **kwargs)


def _open(executor: TradeExecutor, symbol: str = "BTC/USDT") -> None:
    assert executor.open_position(symbol, "LONG", 100.0, _make_row()) is not None


def _refuse(*args, **kwargs):
    raise OSError("refused")


def _block_replace(monkeypatch, path: Path, times: int) -> list[float]:
    """Refuse the next *times* replaces of the ledger, as Windows does while
    another program has it open. Returns the waits, which take no real time."""
    real_replace = os.replace
    refused: list[str] = []
    waits: list[float] = []

    def replace(source, target):
        if target == str(path) and len(refused) < times:
            refused.append(target)
            raise PermissionError(13, "the file is used by another process")
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(time, "sleep", waits.append)
    return waits


# -- reset ---------------------------------------------------------------


def test_reset_keeps_a_copy_of_the_ledger_under_its_name(config, tmp_path):
    path = tmp_path / "paper.json"
    executor = _executor(config, path)
    _open(executor)
    before = path.read_bytes()

    executor.reset()

    [archive] = tmp_path.glob("paper.*.archive.json")
    assert archive.read_bytes() == before
    assert _executor(config, path).trade_log == []


def test_two_resets_within_one_second_keep_two_archives(config, ledger):
    second = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    executor = _executor(config, ledger, clock=lambda: second)

    for symbol in ("BTC/USDT", "ETH/USDT"):
        _open(executor, symbol)
        executor.reset()

    archives = sorted(ledger.parent.glob("trades.*.archive.json"))
    assert all("20260102T030405Z" in archive.name for archive in archives)
    assert sorted(
        json.loads(archive.read_text(encoding="utf-8"))["trade_log"][0]["symbol"]
        for archive in archives
    ) == ["BTC/USDT", "ETH/USDT"]


def test_reset_without_a_ledger_archives_nothing(config, ledger):
    _executor(config, ledger).reset()

    assert sorted(path.name for path in ledger.parent.iterdir()) == ["trades.json", "trades.json.lock"]


def test_reset_whose_archive_fails_changes_nothing(config, ledger, monkeypatch):
    executor = _executor(config, ledger)
    _open(executor)
    before = ledger.read_bytes()

    def half_a_copy(source, target):
        Path(target).write_text("{", encoding="utf-8")
        raise OSError("no space left")

    monkeypatch.setattr(shutil, "copy", half_a_copy)
    with pytest.raises(OSError):
        executor.reset()

    assert executor.portfolio.is_holding("BTC/USDT") and len(executor.trade_log) == 1
    assert ledger.read_bytes() == before
    assert list(ledger.parent.glob("*.archive.json")) == []


def test_reset_whose_new_ledger_cannot_be_written_changes_nothing(config, ledger, monkeypatch):
    executor = _executor(config, ledger)
    _open(executor)
    before = ledger.read_bytes()
    _block_replace(monkeypatch, ledger, times=1000)

    with pytest.raises(OSError):
        executor.reset()

    assert executor.portfolio.is_holding("BTC/USDT") and len(executor.trade_log) == 1
    assert ledger.read_bytes() == before


def test_the_cli_does_not_report_a_reset_that_failed(ledger, monkeypatch, capsys):
    ledger.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "STORAGE_PATH", str(ledger))
    monkeypatch.setattr(sys, "argv", ["app.py", "--reset"])
    monkeypatch.setattr(shutil, "copy", _refuse)

    with pytest.raises(SystemExit) as ended:
        cli.run_cli()

    shown = capsys.readouterr()
    assert ended.value.code == 2
    assert "the portfolio was not reset: refused" in shown.err
    assert "Portfolio reset to initial state." not in shown.out


def test_the_dashboard_does_not_report_a_reset_that_failed():
    st = _make_mock_streamlit_module()

    def press_reset(label, **kwargs):
        if "Reset" not in label:
            return False
        streamlit_app.TradeExecutor.return_value.reset.side_effect = OSError("refused")
        return True

    st.sidebar.button.side_effect = press_reset

    _run_with_mocks(st, _make_mock_plotly_module())

    st.sidebar.error.assert_any_call("Portfolio was not reset: refused")
    st.sidebar.success.assert_not_called()
    st.rerun.assert_not_called()


# -- a blocked save ------------------------------------------------------


def test_a_save_goes_through_after_a_short_block(config, ledger, monkeypatch, capsys):
    executor = _executor(config, ledger)
    waits = _block_replace(monkeypatch, ledger, times=3)

    _open(executor)

    assert _executor(config, ledger).portfolio.is_holding("BTC/USDT")
    assert len(waits) == 3
    assert "WARNING" not in capsys.readouterr().out


def test_a_save_that_stays_blocked_warns_and_keeps_the_record(config, ledger, monkeypatch, capsys):
    executor = _executor(config, ledger)
    executor.mark_processed("SOL/USDT", "2026-01-01T00:00:00+00:00")  # there is a ledger
    waits = _block_replace(monkeypatch, ledger, times=1000)

    _open(executor)

    assert "WARNING: failed to persist trade state" in capsys.readouterr().out
    assert sum(waits) == pytest.approx(1.0)
    assert _executor(config, ledger).trade_log == []

    monkeypatch.undo()
    executor.mark_processed("BTC/USDT", "2026-01-01T01:00:00+00:00")  # reads the file first

    assert [trade.side for trade in _executor(config, ledger).trade_log] == ["OPEN"]


def test_a_ledger_that_cannot_be_read_is_not_written_over(config, ledger, monkeypatch, capsys):
    first = _executor(config, ledger)
    _open(_executor(config, ledger), "ETH/USDT")  # so the first one has to read the ledger again
    real_open = builtins.open

    def refuse_reads(file, mode="r", *args, **kwargs):
        if str(file) == str(ledger) and "r" in mode:
            raise PermissionError(13, "the file is used by another process")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", refuse_reads)
    first.mark_processed("BTC/USDT", "2026-01-01T00:00:00+00:00")
    monkeypatch.undo()

    assert "could not read" in capsys.readouterr().out
    assert _executor(config, ledger).portfolio.is_holding("ETH/USDT")
    assert list(ledger.parent.glob("*.corrupt.*")) == []

    first.reset()  # readable again

    [archive] = ledger.parent.glob("*.archive.json")
    assert "ETH/USDT" in archive.read_text(encoding="utf-8")


# -- a second process ----------------------------------------------------


@pytest.mark.parametrize("cycle", [
    lambda df, executor: pipeline.evaluate_and_trade_symbol(df, executor, "BTC/USDT"),
    lambda df, executor: pipeline.evaluate_and_trade_all({"BTC/USDT": df}, executor),
], ids=["one-symbol", "watchlist"])
def test_a_cycle_does_not_overwrite_the_trade_of_a_second_process(config, ledger, cycle):
    first = _executor(config, ledger)
    second = _executor(config, ledger)
    _open(second, "ETH/USDT")  # after the first one has read the ledger
    df = _flat_df(config)

    cycle(df, first)

    saved = _executor(config, ledger)
    assert saved.portfolio.is_holding("ETH/USDT")
    assert saved.last_processed_ts["BTC/USDT"] == df.index[-2].isoformat()


def test_the_pipeline_writes_the_ledger_only_through_the_executor():
    source = inspect.getsource(pipeline)

    assert re.findall(r"\._save\(|last_processed_ts\[[^\]]*\]\s*=(?!=)", source) == []


def test_the_ledger_is_locked_while_a_candle_is_saved_and_while_it_is_reset(config, ledger, monkeypatch):
    executor = _executor(config, ledger)
    _open(executor)
    locked: list[bool] = []

    def look_at_the_lock():
        try:
            with FileLock(executor.lock_path, timeout=0.01):
                locked.append(False)
        except TimeoutError:
            locked.append(True)

    def watched(real):
        def call(source, target):
            look_at_the_lock()
            return real(source, target)
        return call

    monkeypatch.setattr(shutil, "copy", watched(shutil.copy))
    monkeypatch.setattr(os, "replace", watched(os.replace))

    executor.mark_processed("BTC/USDT", "2026-01-01T00:00:00+00:00")
    executor.reset()

    assert locked == [True, True, True]  # the candle, the archive, the new ledger
