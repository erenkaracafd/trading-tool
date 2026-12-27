"""No new crypto positions after the rounds of DEC-1 (issue #202)."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from tests.test_closed_candle_stops import (
    BTC, DROP, ETH, QUIET, RISE, _Clock, _cycle, _frame, _open, _utc,
)
from tests.test_streamlit_app import _make_mock_plotly_module, _make_mock_streamlit_module
from trade_tool import cli, streamlit_app
from trade_tool.config import CRYPTO_ENTRIES_DISABLED_NOTICE, TREND_BREAKOUT, StrategyConfig
from trade_tool.decision.audit import DecisionAuditStore
from trade_tool.decision.models import DecisionOutcome, replay_decision_snapshot
from trade_tool.execution import TradeExecutor
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskEngine

REFUSED = (DecisionOutcome.NO_ACTION, ("BLOCK_ENTRIES_DISABLED",))


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _poll_of_now(**columns) -> pd.DataFrame:
    """1h candles at 100 up to now, with a LONG entry signal on the last closed one,
    which closed a minute ago."""
    index = pd.date_range(end=datetime.now(timezone.utc) - timedelta(minutes=1), periods=12, freq="1h")
    df = pd.DataFrame(
        {
            "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 100.0,
            "atr": 2.0, "rsi": 50.0, "macd": 0.0, "macd_signal": 0.0, "sma200": 90.0,
            "long_entry": False, "long_exit": False, "short_entry": False, "short_exit": False,
            **columns,
        },
        index=index,
    )
    df.loc[index[-2], "long_entry"] = True
    return df


def _decided(plan) -> list:
    return [(item.record.outcome, item.record.reasons) for item in plan.decisions]


def _audited() -> list:
    """The decisions of every cycle in the app's own audit file."""
    store = DecisionAuditStore(str(Path("storage") / "decision_audit.jsonl"))
    return [_decided(audit.final_plan) for audit in store.load_cycle_audits()]


def _trades_in_the_ledger() -> list:
    return json.loads(Path("trades.json").read_text(encoding="utf-8"))["trade_log"]


def test_the_command_line_opens_nothing_and_says_so_once_for_each_scan(monkeypatch, capsys):
    frame = _poll_of_now()
    waits = []

    def wait(seconds):  # two scans of the loop, both on the same candle
        waits.append(seconds)
        if len(waits) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_scan", lambda *args, **kwargs: ({BTC: frame}, {}))
    monkeypatch.setattr(cli, "gather_sentiment", lambda *args, **kwargs: ({}, {}))
    monkeypatch.setattr(cli, "print_radar_summary", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli.time, "sleep", wait)
    monkeypatch.setattr(sys, "argv", ["app.py", "--loop"])

    with pytest.raises(KeyboardInterrupt):
        cli.run_cli()

    assert capsys.readouterr().out.count(CRYPTO_ENTRIES_DISABLED_NOTICE) == 2
    assert _trades_in_the_ledger() == []
    assert _audited() == [[REFUSED], []]  # no second decision on that candle


def test_the_dashboard_opens_nothing_and_says_so(monkeypatch):
    frame = _poll_of_now(ema_trend=97.0, adx=25.0, breakout_high=101.0, breakout_low=99.0,
                         macd_hist=0.0, btc_regime="BULL")
    st = _make_mock_streamlit_module()
    go = _make_mock_plotly_module()
    monkeypatch.setitem(sys.modules, "streamlit", st)
    monkeypatch.setitem(sys.modules, "plotly", MagicMock(graph_objects=go))
    monkeypatch.setitem(sys.modules, "plotly.graph_objects", go)
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    monkeypatch.setattr(streamlit_app, "run_scan", lambda *args, **kwargs: ({BTC: frame}, {}))
    monkeypatch.setattr(streamlit_app, "gather_sentiment",
                        lambda *args, **kwargs: ({}, {"value": 50, "classification": "Neutral"}))
    monkeypatch.setattr(streamlit_app, "print_radar_summary", lambda *args, **kwargs: None)

    streamlit_app.run_streamlit_app()

    assert _trades_in_the_ledger() == []
    assert _audited() == [[REFUSED]]
    warnings = [call.args[0] for call in st.warning.call_args_list]
    assert warnings.count(CRYPTO_ENTRIES_DISABLED_NOTICE) == 1
    assert st.sidebar.caption.call_args.args[0].startswith(CRYPTO_ENTRIES_DISABLED_NOTICE)
    header = st.caption.call_args_list[0].args[0]
    assert "no new positions" in header and "long & short enabled" not in header
    assert any("no new position opens" in str(call.args[0]) for call in st.markdown.call_args_list)
    assert "retired" not in streamlit_app._regime_line({BTC: frame})  # the text of before


def _cycle_with_entries_off(executor: TradeExecutor, data: dict, **options) -> list:
    return evaluate_and_trade_all(
        data, executor, risk_engine=RiskEngine(), trailing_stop=TREND_BREAKOUT,
        freshness_by_symbol={symbol: True for symbol in data},
        scanner_scores={symbol: 1.0 for symbol in data},
        entries_enabled=False, **options,
    )


def _one_held_position_and_a_signal(candle: tuple, live: float) -> tuple:
    """BTC held from 10:01 in the only place (stop at 96), then a poll of 11:01 in
    which BTC had ``candle`` and ETH gives a signal."""
    executor = _open()
    executor.cfg.max_concurrent_positions = 1
    executor.clock.now = _utc(11, 1)
    return executor, {BTC: _frame(candle, live=live), ETH: _frame(QUIET, signal="long")}


@pytest.mark.parametrize(
    "candle, live, sold_at, stop",
    [(DROP, 97.0, 96.0, None), (QUIET, 95.0, 95.0, None), (RISE, 104.0, None, 101.0)],
    ids=["stop-on-a-closed-candle", "stop-at-the-live-price", "stop-trailed"],
)
def test_a_held_position_is_managed_and_nothing_new_takes_its_place(candle, live, sold_at, stop):
    executor, data = _one_held_position_and_a_signal(candle, live)

    trades = _cycle_with_entries_off(executor, data)

    assert [(t.side, t.symbol, t.price) for t in trades] == ([("CLOSE", BTC, sold_at)] if sold_at else [])
    assert [p.stop_loss_price for p in executor.portfolio.active_positions.values()] == ([stop] if stop else [])
    [refused] = [d for d in executor.last_decision_plan.decisions if d.candidate.symbol == ETH]
    assert (refused.record.outcome, refused.record.reasons) == REFUSED


def test_without_the_argument_the_freed_place_is_taken_as_before():
    executor, data = _one_held_position_and_a_signal(DROP, 97.0)

    trades = _cycle(executor, _utc(11, 1), data)

    assert [(t.side, t.symbol) for t in trades] == [("CLOSE", BTC), ("OPEN", ETH)]


@pytest.mark.parametrize(
    "side, now, sentiment, fresh",
    [
        ("long", _utc(10, 11), None, True),
        ("long", _utc(10, 1), {BTC: {"sentiment_score": -0.5}}, True),
        ("long", _utc(10, 1), None, False),
        ("short", _utc(10, 1), None, True),  # nothing else would hold it back
    ],
    ids=["signal-too-old", "sentiment-veto", "stale-data", "short-signal"],
)
def test_the_refusal_comes_before_every_other_check_and_is_final(side, now, sentiment, fresh):
    executor = TradeExecutor(StrategyConfig(enable_sentiment_filter=True), storage_path=None, clock=_Clock())
    executor.clock.now = now
    data = {BTC: _frame(signal=side)}  # its signal candle closed at 10:00
    store = DecisionAuditStore("decision_audit.jsonl")

    for _ in range(2):  # the second cycle is on the same candle
        assert evaluate_and_trade_all(
            data, executor, sentiment_data=sentiment, risk_engine=RiskEngine(),
            freshness_by_symbol={BTC: fresh}, scanner_scores={BTC: 1.0},
            trailing_stop=TREND_BREAKOUT, audit_store=store, entries_enabled=False,
        ) == []

    first, second = store.load_cycle_audits()
    assert _decided(first.final_plan) == [REFUSED]
    assert _decided(second.final_plan) == []
    assert replay_decision_snapshot(first.replay_snapshot).to_dict() == first.planned_plan.to_dict()
