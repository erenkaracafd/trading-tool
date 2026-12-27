"""The state folder of a paper run: TRADE_TOOL_STATE_DIR (issue #184).

``config`` reads the variable once, when it is imported, so every case here runs
the app in a new Python process. conftest has removed the variable from this
process, so a child gets it only where a test sets it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Two one-shot scans: the first opens a LONG, the second closes it at its stop.
# The scan, the sentiment and the radar table are stand-ins; the rest is the app.
CYCLE = """
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from trade_tool import cli

# The last closed candle ended a minute ago, inside the entry window.
index = pd.date_range(end=datetime.now(timezone.utc) - timedelta(minutes=1), periods=12, freq="1h")


def scan(live_price):
    df = pd.DataFrame(
        {
            "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 100.0,
            "atr": 2.0, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 90.0,
            "long_entry": False, "long_exit": False, "short_entry": False, "short_exit": False,
        },
        index=index,
    )
    df.loc[index[-2], "long_entry"] = True
    df.loc[index[-1], "close"] = live_price
    return lambda *args, **kwargs: ({"BTC/USDT": df}, {})


cli.gather_sentiment = lambda *args, **kwargs: ({}, {})
cli.print_radar_summary = lambda *args, **kwargs: None
cli.CRYPTO_ENTRIES_ENABLED = True  # off in the app since DEC-1; this cycle needs an entry
sys.argv = ["app.py"]
for live_price in (100.0, 90.0):
    cli.run_scan = scan(live_price)
    cli.run_cli()
"""

# The CLI with every way to the network replaced by a line that says so.
NO_NETWORK = """
import sys

from trade_tool import cli


def reached_the_network(*args, **kwargs):
    print("FETCHED")
    raise SystemExit(3)


cli.run_scan = cli.gather_sentiment = cli.CcxtCryptoProvider = reached_the_network
sys.argv = ["app.py", *sys.argv[1:]]
cli.run_cli()
"""

# The dashboard under Streamlit's own test runner; the last line printed is the result.
DASHBOARD = """
import json
import sys

from streamlit.testing.v1 import AppTest

from trade_tool import streamlit_app

opened = []


def open_ledger(*args, **kwargs):
    opened.append(kwargs.get("storage_path"))
    raise RuntimeError("the ledger was opened")


streamlit_app.TradeExecutor = open_ledger
streamlit_app.run_scan = lambda *args, **kwargs: ({}, {})
app = AppTest.from_file(sys.argv[1], default_timeout=120).run()
print(json.dumps({"errors": [element.value for element in app.error],
                  "exceptions": [element.value for element in app.exception],
                  "buttons": len(app.button),
                  "opened": opened}))
"""


def _python(code: str, *args: str, cwd: Path, state_dir: str | None) -> subprocess.CompletedProcess:
    """Run *code* in a new Python process, in *cwd*, with the state folder set to *state_dir*."""
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    if state_dir is not None:
        env["TRADE_TOOL_STATE_DIR"] = state_dir
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """An empty working directory, so that nothing relative can reach the repository."""
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.mark.parametrize("state_dir", [None, ""], ids=["not-set", "empty"])
def test_without_a_state_folder_the_ledger_path_is_the_one_of_before(work, state_dir):
    result = _python("from trade_tool import config; print(config.STORAGE_PATH)",
                     cwd=work, state_dir=state_dir)

    assert result.stdout.strip() == "trades.json", result.stderr


def test_an_open_and_close_cycle_writes_only_into_the_state_folder(tmp_path, work):
    state = tmp_path / "paper run"
    state.mkdir()

    result = _python(CYCLE, cwd=work, state_dir=str(state))

    assert result.returncode == 0, result.stderr
    assert "ERROR during scan cycle" not in result.stdout, result.stdout
    ledger = json.loads((state / "trades.json").read_text(encoding="utf-8"))
    assert [trade["side"] for trade in ledger["trade_log"]] == ["OPEN", "CLOSE"]
    assert (state / "trades.json.lock").is_file()
    assert (state / "decision_audit.jsonl").is_file()
    assert list(work.iterdir()) == []


@pytest.mark.parametrize("argv, kind", [
    ([], "missing"),
    (["--reset"], "missing"),
    (["--risk-status"], "missing"),
    ([], "file"),
], ids=["scan", "reset", "risk-status", "path-is-a-file"])
def test_a_missing_state_folder_ends_the_cli_before_it_writes_or_fetches(tmp_path, work, argv, kind):
    state = tmp_path / "no-such-folder"
    if kind == "file":
        state.write_text("not a folder", encoding="utf-8")

    result = _python(NO_NETWORK, *argv, cwd=work, state_dir=str(state))

    assert result.returncode == 2, result.stdout + result.stderr
    assert "TRADE_TOOL_STATE_DIR" in result.stderr
    assert str(state) in result.stderr
    assert "Create the folder first" in result.stderr
    assert "FETCHED" not in result.stdout
    assert list(work.iterdir()) == []
    assert not state.is_dir()


def test_a_command_that_opens_no_ledger_runs_without_the_state_folder(tmp_path, work):
    result = _python(NO_NETWORK, "--equity-watchlist-list", cwd=work,
                     state_dir=str(tmp_path / "no-such-folder"))

    assert result.returncode == 0, result.stderr
    assert "Equity watchlist is empty." in result.stdout


def test_the_dashboard_shows_the_missing_folder_and_opens_no_ledger(tmp_path, work):
    state = tmp_path / "no-such-folder"

    result = _python(DASHBOARD, str(ROOT / "app.py"), cwd=work, state_dir=str(state))

    assert result.returncode == 0, result.stderr
    shown = json.loads(result.stdout.splitlines()[-1])
    [error] = shown["errors"]
    assert "TRADE_TOOL_STATE_DIR" in error and str(state) in error
    assert shown["exceptions"] == []
    assert shown["buttons"] == 0  # not even the reset button, which would write the ledger
    assert shown["opened"] == []
    assert list(work.iterdir()) == []
    assert not state.exists()
