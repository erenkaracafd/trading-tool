"""The AI shadow service in the scan loop of the command line (issue #206)."""

import copy
import itertools
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from tests.test_closed_candle_stops import BTC, ETH
from tests.test_entries_disabled import _poll_of_now
from tests.test_state_folder import _python
from trade_tool import cli
from trade_tool.ai import service as ai_service
from trade_tool.ai.audit import AIAuditStore
from trade_tool.ai.loop import CycleObserver
from trade_tool.ai.mock_provider import MockAIProvider
from trade_tool.ai.schemas import AIMode, build_ai_request
from trade_tool.config import StrategyConfig
from trade_tool.decision.audit import DecisionAuditStore
from trade_tool.execution import TradeExecutor
from trade_tool.pipeline import evaluate_and_trade_all

SOL = "SOL/USDT"
AI_AUDIT = Path("storage") / "ai_audit.jsonl"
DECISION_AUDIT = Path("storage") / "decision_audit.jsonl"
LEDGER = Path("trades.json")
SHADOW = ("--ai-mode", "shadow")
_MOCK_ANALYZE = MockAIProvider.analyze  # the mock itself, to spoil its answer


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _poll(signal: str = "long", live: float = 100.0) -> pd.DataFrame:
    """A poll of now, with an entry signal (``long``, ``short`` or none) on the last closed candle."""
    df = _poll_of_now()
    df["long_entry"] = False
    if signal:
        df.loc[df.index[-2], f"{signal}_entry"] = True
    df.loc[df.index[-1], "close"] = live
    return df


def _stand_in(monkeypatch, scans: list) -> list:
    """Scans that ``cli.run_cli`` gets one by one: a frame per pair, ``{}`` for a scan
    without data, or the error that the scan raises."""
    rounds = list(scans)

    def run_scan(*args, **kwargs):
        scan = rounds.pop(0)
        if isinstance(scan, Exception):
            raise scan
        return scan, {}

    monkeypatch.setattr(cli, "run_scan", run_scan)
    monkeypatch.setattr(cli, "gather_sentiment", lambda *args, **kwargs: ({}, {}))
    monkeypatch.setattr(cli, "print_radar_summary", lambda *args, **kwargs: None)
    return rounds


def _run(monkeypatch, scans: list, *options: str) -> None:
    """``cli.run_cli`` with --loop, one round for each of ``scans``."""
    rounds = _stand_in(monkeypatch, scans)

    def wait(seconds):
        if not rounds:
            raise KeyboardInterrupt  # the end of the test

    monkeypatch.setattr(cli.time, "sleep", wait)
    monkeypatch.setattr(sys, "argv", ["app.py", "--loop", *options])
    with pytest.raises(KeyboardInterrupt):
        cli.run_cli()
    assert not rounds


def _asked() -> list:
    return AIAuditStore(AI_AUDIT).load()


def _cycles() -> list:
    return DecisionAuditStore(str(DECISION_AUDIT)).load_cycle_audits()


def _lines(out: str) -> list:
    return [line for line in out.splitlines() if line.startswith("AI shadow:")]


PROBE = """
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from trade_tool import cli

index = pd.date_range(end=datetime.now(timezone.utc) - timedelta(minutes=1), periods=12, freq="1h")
df = pd.DataFrame(
    {
        "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 100.0,
        "atr": 2.0, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 90.0,
        "long_entry": False, "long_exit": False, "short_entry": False, "short_exit": False,
    },
    index=index,
)
df.loc[index[-2], "long_entry"] = True
cli.run_scan = lambda *args, **kwargs: ({"BTC/USDT": df}, {})
cli.gather_sentiment = lambda *args, **kwargs: ({}, {})
cli.print_radar_summary = lambda *args, **kwargs: None
sys.argv = ["app.py", *sys.argv[1:]]
cli.run_cli()
print("loaded:", sorted(name for name in sys.modules if name.startswith("trade_tool.ai")))
"""


def test_without_shadow_a_scan_loads_no_ai_writes_no_audit_and_prints_the_same(tmp_path):
    printed = {}
    for name, options in (("none", []), ("disabled", ["--ai-mode", "disabled"]),
                          ("shadow", list(SHADOW))):
        work = tmp_path / name
        work.mkdir()
        result = _python(PROBE, *options, cwd=work, state_dir=None)
        assert result.returncode == 0 and "ERROR" not in result.stdout, result.stdout + result.stderr
        *printed[name], loaded = result.stdout.splitlines()
        assert (loaded == "loaded: []") is (name != "shadow"), loaded
        assert (work / AI_AUDIT).exists() is (name == "shadow")

    assert printed["none"] == printed["disabled"]
    assert _lines("\n".join(printed["none"])) == []
    assert len(printed["shadow"]) == len(printed["none"]) + 1  # its own line, at the end
    assert printed["shadow"][-1].startswith("AI shadow: ACCEPTED")


def test_one_line_for_each_cycle_with_an_entry_signal_and_none_for_the_others(monkeypatch, capsys):
    scans = [
        {BTC: _poll("long"), ETH: _poll("long")},  # two signals, one question
        {"ADA/USDT": _poll("")},  # no entry candidate
        {},  # no data
        {SOL: _poll("short")},
    ]

    _run(monkeypatch, scans, *SHADOW)

    calls, cycles = _asked(), _cycles()
    assert len(cycles) == 3
    assert [call.record.cycle_id for call in calls] == [
        cycles[0].planned_plan.cycle_id, cycles[2].planned_plan.cycle_id]
    for call, cycle in zip(calls, (cycles[0], cycles[2])):
        record = call.record
        of_that_line = build_ai_request(
            cycle.replay_snapshot, cycle.planned_plan, request_id=record.request_id,
            prompt_version="mock-v1", requested_at=record.requested_at)
        assert (record.snapshot_fingerprint, record.plan_fingerprint) == (
            of_that_line.snapshot_fingerprint, of_that_line.plan_fingerprint)
        assert record.cycle_id in record.request_id
        assert (record.status.value, record.provider_id, record.prompt_version) == (
            "ACCEPTED", "mock", "mock-v1")
        assert call.observation is not None
    assert _lines(capsys.readouterr().out) == [
        f"AI shadow: ACCEPTED for {call.record.cycle_id}, recorded. Trades are not affected."
        for call in calls
    ]


def test_the_audit_lies_beside_the_ledger(monkeypatch, tmp_path):
    (tmp_path / "state").mkdir()
    monkeypatch.setattr(cli, "STORAGE_PATH", str(tmp_path / "state" / "trades.json"))

    _run(monkeypatch, [{BTC: _poll()}], *SHADOW)

    assert len(AIAuditStore(tmp_path / "state" / "ai_audit.jsonl").load()) == 1
    assert not AI_AUDIT.exists()


def test_the_question_changes_nothing_in_the_files_or_in_the_portfolio(monkeypatch):
    executors, seen = [], []
    evaluate, observe = cli.evaluate_and_trade_all, CycleObserver.observe

    def state():
        executor = executors[-1]
        return (LEDGER.read_bytes(), DECISION_AUDIT.read_bytes(), copy.deepcopy(executor.portfolio),
                list(executor.trade_log), dict(executor.last_processed_ts))

    def kept(data, executor, *args, **kwargs):
        executors.append(executor)
        return evaluate(data, executor, *args, **kwargs)

    def watched(self, cycle):
        before = state()
        line = observe(self, cycle)
        seen.append((before, state()))
        return line

    monkeypatch.setattr(cli, "CRYPTO_ENTRIES_ENABLED", True)
    monkeypatch.setattr(cli, "evaluate_and_trade_all", kept)
    monkeypatch.setattr(CycleObserver, "observe", watched)

    _run(monkeypatch, [{BTC: _poll()}], *SHADOW)

    [(before, after)] = seen
    assert before == after
    assert [(t.side, t.symbol) for t in executors[-1].trade_log] == [("OPEN", BTC)]
    assert len(_asked()) == 1


def test_a_run_with_shadow_trades_and_audits_like_one_without(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "CRYPTO_ENTRIES_ENABLED", True)
    # two entries and one stop; a held pair needs its price before another one can be bought
    scans = [{BTC: _poll()}, {BTC: _poll(""), ETH: _poll()}, {BTC: _poll("", live=90.0), ETH: _poll("")}]
    start = datetime.now(timezone.utc)
    written = []

    for name, options in (("without", ()), ("with", SHADOW)):
        ticks = itertools.count()
        monkeypatch.setattr(TradeExecutor, "utc_now",
                            lambda self: start + timedelta(milliseconds=next(ticks)))
        (tmp_path / name).mkdir()
        monkeypatch.chdir(tmp_path / name)

        _run(monkeypatch, scans, *options)

        written.append((LEDGER.read_bytes(), DECISION_AUDIT.read_bytes()))
        assert AI_AUDIT.exists() is bool(options)

    assert written[0] == written[1]
    trades = TradeExecutor(StrategyConfig(), storage_path=str(LEDGER)).trade_log
    assert [(t.side, t.symbol) for t in trades] == [("OPEN", BTC), ("OPEN", ETH), ("CLOSE", BTC)]
    assert len(_asked()) == 2  # the cycle with only the stop asks nothing


def _raises(error: BaseException):
    def analyze(self, request, *, timeout_seconds):
        raise error
    return analyze


def _answers_another_request(self, request, *, timeout_seconds):
    answer = _MOCK_ANALYZE(self, request, timeout_seconds=timeout_seconds)
    return replace(answer, cycle_id="secret words")


def _too_late(monkeypatch):
    ticks = itertools.count(step=30)  # 30 seconds pass for each look at the clock

    class Slow(ai_service.AIShadowService):
        def __init__(self, config, provider):
            super().__init__(config, provider, monotonic=lambda: next(ticks))

    monkeypatch.setattr(ai_service, "AIShadowService", Slow)


@pytest.mark.parametrize(
    "fail, status, cause",
    [
        (lambda patch: patch.setattr(MockAIProvider, "analyze", _raises(RuntimeError("secret words"))),
         "PROVIDER_ERROR", " (RuntimeError)"),
        (lambda patch: patch.setattr(MockAIProvider, "analyze", _raises(TimeoutError("secret words"))),
         "TIMEOUT", " (TimeoutError)"),
        (lambda patch: patch.setattr(MockAIProvider, "analyze", _answers_another_request),
         "INVALID_RESPONSE", " (ValueError)"),
        (_too_late, "TIMEOUT", ""),
    ],
    ids=["raises", "times-out", "wrong-answer", "too-late"],
)
def test_a_failing_provider_leaves_one_line_and_the_loop_goes_on(
        monkeypatch, capsys, fail, status, cause):
    fail(monkeypatch)

    _run(monkeypatch, [{BTC: _poll()}, {ETH: _poll()}], *SHADOW)

    calls = _asked()
    assert [call.record.status.value for call in calls] == [status, status]
    out = capsys.readouterr().out
    assert _lines(out) == [
        f"AI shadow: {status}{cause} for {call.record.cycle_id}, recorded. Trades are not affected."
        for call in calls
    ]
    stored = AI_AUDIT.read_text(encoding="utf-8")
    for text in ("secret words", "does not match"):
        assert text not in out and text not in stored


def test_an_audit_that_cannot_be_written_leaves_one_line_and_the_loop_goes_on(monkeypatch, capsys):
    AI_AUDIT.mkdir(parents=True)  # a folder where the file belongs

    _run(monkeypatch, [{BTC: _poll()}, {ETH: _poll()}], *SHADOW)

    out = capsys.readouterr().out
    assert _lines(out) == 2 * ["AI shadow: not recorded (AIAuditError). Trades are not affected."]
    assert "ERROR during scan cycle" not in out
    assert len(_cycles()) == 2


@pytest.mark.parametrize("second", [{}, RuntimeError("no market data")], ids=["empty", "failed"])
def test_a_scan_without_data_asks_nothing_about_the_cycle_before(monkeypatch, capsys, second):
    _run(monkeypatch, [{BTC: _poll()}, second], *SHADOW)

    assert len(_asked()) == 1
    assert len(_lines(capsys.readouterr().out)) == 1


def test_the_question_comes_after_the_trades_and_the_printing(monkeypatch, capsys):
    monkeypatch.setattr(cli, "CRYPTO_ENTRIES_ENABLED", True)
    monkeypatch.setattr(MockAIProvider, "analyze", _raises(KeyboardInterrupt()))
    _stand_in(monkeypatch, [{BTC: _poll()}])
    monkeypatch.setattr(sys, "argv", ["app.py", *SHADOW])

    with pytest.raises(KeyboardInterrupt):  # one scan, no loop: only the provider raises it
        cli.run_cli()

    assert [(t.side, t.symbol) for t in TradeExecutor(StrategyConfig(), storage_path=str(LEDGER)).trade_log] == [
        ("OPEN", BTC)]
    assert len(_cycles()) == 1
    assert "Decision Engine Audit & Execution Plan" in capsys.readouterr().out


def test_the_cycle_audit_is_kept_only_for_the_last_call():
    executor = TradeExecutor(StrategyConfig(), storage_path=None)
    assert executor.last_cycle_audit is None
    store = DecisionAuditStore(str(DECISION_AUDIT))

    evaluate_and_trade_all({BTC: _poll()}, executor, audit_store=store)
    [written] = store.load_cycle_audits()
    assert executor.last_cycle_audit.to_dict() == written.to_dict()

    evaluate_and_trade_all({}, executor, audit_store=store)
    assert executor.last_cycle_audit is None


class _Disabled(ai_service.AIShadowService):
    def __init__(self):
        super().__init__(ai_service.ShadowServiceConfig(mode=AIMode.DISABLED))


def test_the_observer_returns_none_when_there_is_nothing_to_ask_and_never_raises():
    executor = TradeExecutor(StrategyConfig(), storage_path=None)
    evaluate_and_trade_all({BTC: _poll()}, executor, audit_store=DecisionAuditStore(str(DECISION_AUDIT)))
    cycle = executor.last_cycle_audit
    store = AIAuditStore(AI_AUDIT)
    shadow = ai_service.AIShadowService(
        ai_service.ShadowServiceConfig(mode=AIMode.SHADOW), MockAIProvider())

    assert CycleObserver(shadow, store, "mock-v1").observe(None) is None
    assert CycleObserver(_Disabled(), store, "mock-v1").observe(cycle) is None
    assert not AI_AUDIT.exists()
    for broken, error, asked_with in ((object(), "AttributeError", "mock-v1"), (cycle, "ValueError", " ")):
        assert CycleObserver(shadow, store, asked_with).observe(broken) == (
            f"AI shadow: not recorded ({error}). Trades are not affected.")


@pytest.mark.parametrize(
    "command",
    [
        ["--report"], ["--reset"], ["--risk-status"], ["--unified-daily-scan"],
        ["--equity-search", "thy"], ["--equity-analyze", "EQUITY:XIST:THYAO"],
        ["--equity-watchlist-list"], ["--equity-watchlist-add", "EQUITY:XIST:THYAO"],
        ["--equity-watchlist-remove", "EQUITY:XIST:THYAO"], ["--equity-watchlist-scan"],
    ],
    ids=lambda command: command[0],
)
def test_shadow_is_refused_before_anything_is_opened(monkeypatch, capsys, tmp_path, command):
    def opened(*args, **kwargs):
        raise AssertionError("something was opened")

    for name in ("TradeExecutor", "build_application_market_data_service", "CcxtCryptoProvider"):
        monkeypatch.setattr(cli, name, opened)
    monkeypatch.setattr(sys, "argv", ["app.py", *SHADOW, *command])

    with pytest.raises(SystemExit) as ended:
        cli.run_cli()

    assert ended.value.code == 2
    assert f"--ai-mode shadow cannot be combined with {command[0]}" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []
