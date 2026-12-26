"""Limit orders in the replay, their minutes and the command of round 2 (issue #192).

The hand-calculated trades use the prepared signal frame of the runner tests
(ATR 2, so every first stop is 4 from the entry; an entry where the candle says
so): the window of an order says whether it is filled. The download runs
against a fake exchange, ``--round-2`` against a stand-in for the runner and,
once, against the real runner on made-up candles.
"""

import json
import math
from dataclasses import asdict, astuple, replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tests.test_candle_history import FakeExchange, source_for
from tests.test_replay_report import _result
from tests.test_replay_runner import (
    BTC,
    ETH,
    LONG,
    SHORT,
    SMALL,
    SOL,
    XRP,
    _at,
    _candles,
    _random_candles,
    prepared,
)
from tests.test_replay_versions import _series, _traded
from trade_tool.config import WATCHLIST
from trade_tool.market_data.history import HistoryDataError, update_history
from trade_tool.replay import __main__ as command
from trade_tool.replay import entry_minutes, report, runner
from trade_tool.replay.runner import COST_PER_FILL, LimitOrders, run_replay
from trade_tool.replay.versions import ROUND_2, VERSIONS

ENTRY_COST = 0.0003


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _orders(windows: dict, cost: float = ENTRY_COST) -> LimitOrders:
    """Limit orders whose windows are ``{pair: {hour: (low, high)}}`` on 2024-03-05."""
    return LimitOrders(
        {
            symbol: pd.DataFrame(
                list(rows.values()),
                columns=["low", "high"],
                index=pd.DatetimeIndex([_at(hour) for hour in rows]),
            )
            for symbol, rows in windows.items()
        },
        cost,
    )


def _executors(monkeypatch) -> list:
    """The executor of every cycle of a run."""
    seen = []
    cycle = runner.evaluate_and_trade_all

    def spy(data, executor, **options):
        seen.append(executor)
        return cycle(data, executor, **options)

    monkeypatch.setattr(runner, "evaluate_and_trade_all", spy)
    return seen


# ---------------------------------------------------------------------------
# The orders in the runner
# ---------------------------------------------------------------------------

def test_a_long_and_a_short_are_filled_at_the_signal_close_and_pay_both_costs(prepared):
    candles = {BTC: _candles({
        9: (100.0, 100.0, 100.0, 100.0, LONG),
        10: (101.0, 104.0, 99.0, 103.0),    # filled at 100, not at 101; stop 96 -> 99
        11: (103.0, 107.0, 102.0, 106.0),   # -> 102
        12: (106.0, 106.0, 101.0, 102.0),   # reaches 102
        13: (102.0, 102.0, 100.0, 100.0, SHORT),
        14: (99.0, 101.0, 96.0, 97.0),      # filled at 100, not at 99; stop 104 -> 101
        15: (97.0, 98.0, 90.0, 91.0),       # -> 95
        16: (91.0, 96.0, 90.5, 95.5),       # reaches 95
        17: (95.5, 95.5, 95.5, 95.5),
    }, last=17)}
    orders = _orders({BTC: {10: (99.99, 101.0), 14: (99.0, 100.01)}})

    result = run_replay(candles, _at(8), _at(18), symbols=[BTC], limit_orders=orders)

    long_trade, short_trade = result.trades
    # 0.5% of 1,000 over the 4 to the stop is 1.25; the entry costs 0.03%, the exit 0.08%.
    assert (long_trade.side, long_trade.entry_time, long_trade.entry_price, long_trade.first_stop) == (
        "LONG", _at(10), 100.0, 96.0,
    )
    assert (long_trade.amount, long_trade.exit_time, long_trade.exit_price) == (
        pytest.approx(1.25), _at(12, 59, 59), 102.0,
    )
    assert long_trade.cost == pytest.approx(1.25 * (0.0003 * 100 + 0.0008 * 102))  # 0.1395
    # 0.5% of 1,000 + 2.5 - 0.1395 over 4 is 1.2529.
    assert (short_trade.side, short_trade.entry_time, short_trade.entry_price, short_trade.first_stop) == (
        "SHORT", _at(14), 100.0, 104.0,
    )
    assert (short_trade.amount, short_trade.exit_time, short_trade.exit_price) == (
        pytest.approx(1.2529), _at(16, 59, 59), 95.0,
    )
    assert short_trade.cost == pytest.approx(1.2529 * (0.0003 * 100 + 0.0008 * 95))  # 0.1328
    assert result.final_cash == pytest.approx(1000 + 2.5 - 0.1395 + 5 * 1.2529 - 0.1328074)
    assert result.open_positions == []
    assert (result.orders_placed, result.orders_filled) == (2, 2)
    assert (result.settings["cost_per_fill"], result.settings["limit_order_cost"]) == (0.0008, 0.0003)
    assert report.summarize(result)["orders"] == {"placed": 2, "filled": 2}


def test_without_limit_orders_no_order_is_counted_and_no_second_cost_is_reported(prepared):
    candles = {BTC: _candles({9: (100.0, 100.0, 100.0, 100.0, LONG)}, last=11)}

    result = run_replay(candles, _at(10), _at(12), symbols=[BTC])

    assert (result.orders_placed, result.orders_filled) == (0, 0)
    assert "limit_order_cost" not in result.settings
    assert report.summarize(result)["orders"] is None


@pytest.mark.parametrize("signal, window", [
    pytest.param(LONG, (100.0, 101.0), id="long only touched"),
    pytest.param(SHORT, (99.0, 100.0), id="short only touched"),
    pytest.param(LONG, (100.5, 102.0), id="long never back"),
    pytest.param(SHORT, (97.0, 99.5), id="short never back"),
    pytest.param(LONG, (math.nan, math.nan), id="no candle in the window"),
])
def test_an_order_that_the_price_does_not_trade_beyond_leaves_nothing(
    prepared, monkeypatch, signal, window
):
    seen = _executors(monkeypatch)
    candles = {BTC: _candles({
        9: (100.0, 100.0, 100.0, 100.0, signal),
        10: (101.0, 120.0, 80.0, 101.0),  # trades far beyond, but after the order is gone
    }, last=13)}

    result = run_replay(candles, _at(10), _at(14), symbols=[BTC], limit_orders=_orders({BTC: {10: window}}))

    assert result.trades == [] and result.open_positions == []
    assert result.final_cash == pytest.approx(1000.0, abs=0.005)
    assert (result.orders_placed, result.orders_filled) == (1, 0)
    assert result.skipped_below_minimum == 0
    [executor] = seen  # the signal is not tried again
    assert executor.trade_log == []  # the record of the order is gone too


def test_an_unfilled_order_keeps_its_cash_and_risk_in_its_step_and_frees_them_after_it(prepared):
    # With ATR 2 the stop is 4 away: BTC at 800 takes 1,000 of the 1,500 that the
    # exposure limit allows and ETH at 320 takes 400, so SOL could risk 0.05% only.
    def long(price):
        return (price,) * 4 + (LONG,)

    candles = {
        BTC: _candles({9: long(800.0)}, last=11, price=800.0),
        ETH: _candles({9: long(320.0)}, last=11, price=320.0),
        SOL: _candles({9: long(800.0)}, last=11, price=800.0),
        XRP: _candles({10: long(800.0)}, last=11, price=800.0),
    }
    orders = _orders({
        BTC: {10: (800.0, 801.0)},  # only touched
        ETH: {10: (319.0, 321.0)},
        SOL: {10: (799.0, 801.0)},
        XRP: {11: (799.0, 801.0)},
    })

    result = run_replay(candles, _at(10), _at(12), symbols=[BTC, ETH, SOL, XRP], limit_orders=orders)

    # SOL does not move up at 10:00, although BTC's order will not be filled. At
    # 11:00 XRP gets the full 1.25, which BTC's order would have left no room for.
    assert [(position.symbol, position.amount) for position in result.open_positions] == [
        (ETH, pytest.approx(1.25)), (XRP, pytest.approx(1.25)),
    ]
    assert (result.orders_placed, result.orders_filled) == (3, 2)
    assert result.skipped_below_minimum == 1
    assert result.final_cash == pytest.approx(1000 - 400 / 1.5 - 1000 / 1.5, abs=0.005)


def test_a_pair_that_was_stopped_out_can_place_an_order_on_the_same_candle(prepared):
    candles = {BTC: _candles({
        9: (100.0, 100.0, 100.0, 100.0, LONG),
        10: (100.0, 101.0, 99.0, 100.0),
        11: (100.0, 101.0, 95.0, 100.0, SHORT),  # reaches the stop of 96 and signals a SHORT
        12: (97.0, 97.0, 97.0, 97.0),            # the order stands at 100, not at this price
    }, last=12)}
    orders = _orders({BTC: {10: (99.0, 101.0), 12: (96.0, 101.0)}})

    result = run_replay(candles, _at(10), _at(13), symbols=[BTC], limit_orders=orders)

    [trade] = result.trades
    assert (trade.side, trade.exit_time, trade.exit_price) == ("LONG", _at(11, 59, 59), 96.0)
    [position] = result.open_positions
    assert (position.position_side, position.entry_price, position.stop_loss_price) == ("SHORT", 100.0, 104.0)
    assert (result.orders_placed, result.orders_filled) == (2, 2)


def test_a_held_pair_keeps_the_opening_price_as_its_live_price(prepared):
    candles = {BTC: _candles({
        9: (100.0, 100.0, 100.0, 100.0, LONG),
        10: (100.0, 101.0, 99.0, 100.0),
        11: (100.0, 101.0, 99.0, 100.0, LONG),  # a new signal while the pair is held
        12: (95.0, 95.0, 95.0, 95.0),           # opens beyond the stop of 96
    }, last=12)}

    orders = _orders({BTC: {10: (99.0, 101.0), 12: (99.0, 101.0)}})

    result = run_replay(candles, _at(10), _at(13), symbols=[BTC], limit_orders=orders)

    [trade] = result.trades
    assert (trade.exit_time, trade.exit_price) == (_at(12), 95.0)
    assert (result.orders_placed, result.orders_filled) == (1, 1)


@pytest.mark.parametrize("windows", [{}, {BTC: {11: (99.0, 101.0)}}], ids=["no pair", "no time"])
def test_a_signal_without_its_window_ends_the_run_and_names_the_download(prepared, windows):
    candles = {BTC: _candles({9: (100.0, 100.0, 100.0, 100.0, LONG)}, last=11)}

    with pytest.raises(HistoryDataError, match=(
        r"BTC/USDT: no minutes stored for the entry at 2024-03-05 10:00 UTC; "
        r"download them with python -m trade_tool\.replay\.entry_minutes"
    )):
        run_replay(candles, _at(10), _at(12), symbols=[BTC], limit_orders=_orders(windows))


def test_a_signal_window_is_the_candle_after_a_signal_whose_entry_lies_in_the_run(prepared):
    signalled = (100.0, 100.0, 100.0, 100.0, LONG)
    candles = {BTC: _candles({8: signalled, 9: signalled, 11: signalled}, last=13)}

    windows = entry_minutes.signal_windows(candles, _at(10), _at(12), SMALL)

    # The 08:00 signal would enter before the start, the 11:00 one at the end.
    assert list(windows[BTC]) == [_at(10)]


def test_the_signal_windows_hold_every_signal_of_a_run_with_limit_orders():
    candles = {BTC: _random_candles(400, seed=1), ETH: _random_candles(400, seed=2)}
    index = candles[BTC].index
    start, end = index[50], index[-1]
    windows = entry_minutes.signal_windows(candles, start, end, SMALL)
    assert list(windows) == [BTC, ETH]
    assert all(len(at) and at[0] >= start and at[-1] < end for at in windows.values())

    def run(low=None, high=None):
        options = {} if low is None else {"limit_orders": LimitOrders(
            {symbol: pd.DataFrame({"low": low, "high": high}, index=at) for symbol, at in windows.items()},
            COST_PER_FILL,
        )}
        return run_replay(candles, start, end, symbols=[BTC, ETH], params=SMALL, **options)

    market, always, never = run(), run(0.0, 1e9), run(math.inf, 0.0)

    # These candles open at the close before them, so the limit is the opening price:
    # orders that are always filled give the trades of the market orders.
    assert always.orders_placed == always.orders_filled > 10
    assert [astuple(trade)[:-1] for trade in always.trades] == [
        astuple(trade)[:-1] for trade in market.trades
    ]
    assert [trade.cost for trade in always.trades] == pytest.approx([t.cost for t in market.trades])
    assert always.final_cash == pytest.approx(market.final_cash)
    # No order is ever filled: more signals reach one, and each has its window.
    assert never.trades == [] and never.orders_placed > always.orders_placed
    assert (never.orders_filled, never.final_cash) == (0, pytest.approx(1000.0))


def test_round_2_is_v4_with_limit_orders_and_v6_with_more_risk_per_trade():
    v4 = VERSIONS["V4"]

    assert list(VERSIONS) == ["V1", "V2", "V3", "V4"] and list(ROUND_2) == ["V5", "V6"]
    assert all(version.limit_order_cost is None for version in VERSIONS.values())
    assert ROUND_2["V5"] == replace(v4, limit_order_cost=0.0003)
    assert ROUND_2["V6"] == replace(
        v4, limit_order_cost=0.0003, risk=replace(v4.risk, max_risk_per_trade_pct=0.75)
    )
    assert (v4.risk.max_risk_per_trade_pct, ROUND_2["V5"].rules.max_entry_delay_minutes) == (0.5, 15)


# ---------------------------------------------------------------------------
# The minutes after the signals
# ---------------------------------------------------------------------------

def _ms(hour: int, minute: int = 0) -> int:
    return int(_at(hour, minute).timestamp() * 1000)


class MinuteExchange(FakeExchange):
    """A fake exchange of 1-minute candles that records what was asked for."""

    def __init__(self):
        # 10:00 to 10:19, none for the 14:00 window, and three from 18:00.
        candles = [[_ms(10, i), 100.0, 101.0 + i, 99.0 - i * 0.01, 100.0, 1.0] for i in range(20)]
        candles += [[_ms(14, 20), 100.0, 101.0, 99.0, 100.0, 1.0]]
        candles += [[_ms(18, i), 100.0, 102.0, 98.0, 100.0, 1.0] for i in range(3)]
        super().__init__(candles, now_ms=_ms(23))
        self.asked = []

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):
        self.asked.append((symbol, timeframe, since, limit))
        return super().fetch_ohlcv(symbol, timeframe, since, limit)


def _times(*hours: int) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([_at(hour) for hour in hours])


def test_the_download_adds_only_missing_windows_and_keeps_an_empty_one(tmp_path):
    exchange = MinuteExchange()
    directory = tmp_path / "history"

    def download(windows):
        return entry_minutes.update_entry_minutes(source_for(exchange), windows, 15, directory)

    manifest, added = download({BTC: _times(10, 14)})

    assert (added, manifest["windows"], manifest["empty_windows"], manifest["source"]) == (2, 2, 1, "binance")
    # One request for each window, for no more candles than it holds.
    assert exchange.asked == [(BTC, "1m", _ms(10), 15), (BTC, "1m", _ms(14), 15)]
    table = entry_minutes.load_entry_minutes(directory, 15)[BTC]
    assert list(table.index) == [_at(10), _at(14)]
    assert table.loc[_at(10)].tolist() == [pytest.approx(98.86), 115.0]  # 10:00 to 10:14 only
    assert table.loc[_at(14)].isna().all()

    exchange.asked.clear()
    manifest, added = download({BTC: _times(10, 14, 18), ETH: _times(10)})

    assert (added, manifest["windows"]) == (2, 4)
    assert {(symbol, since) for symbol, _, since, _ in exchange.asked if since in (_ms(10), _ms(18))} == {
        (BTC, _ms(18)), (ETH, _ms(10)),
    }
    assert all(since != _ms(14) for _, _, since, _ in exchange.asked)
    assert entry_minutes.load_entry_minutes(directory, 15)[BTC].loc[_at(18)].tolist() == [98.0, 102.0]

    exchange.asked.clear()
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    assert download({BTC: _times(10, 14, 18), ETH: _times(10)}) == (manifest, 0)
    assert exchange.asked == []
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before
    assert sorted(before) == ["entry_minutes_15m.csv", "entry_minutes_15m.manifest.json"]


@pytest.mark.parametrize("name, old, new", [
    pytest.param("entry_minutes_15m.csv", "115.0", "116.0", id="a changed price"),
    pytest.param("entry_minutes_15m.manifest.json", '"windows": 1', '"windows": 2', id="a changed manifest"),
])
def test_changed_minutes_are_refused_and_left_as_they_are(tmp_path, name, old, new):
    exchange = MinuteExchange()
    entry_minutes.update_entry_minutes(source_for(exchange), {BTC: _times(10)}, 15, tmp_path)
    path = tmp_path / name
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_bytes(text.replace(old, new).encode("utf-8"))
    before = {file.name: file.read_bytes() for file in tmp_path.iterdir()}

    with pytest.raises(HistoryDataError, match="Delete entry_minutes_15m.csv"):
        entry_minutes.load_entry_minutes(tmp_path, 15)
    with pytest.raises(HistoryDataError, match="Delete entry_minutes_15m.csv"):
        entry_minutes.update_entry_minutes(source_for(exchange), {BTC: _times(10, 14)}, 15, tmp_path)
    assert {file.name: file.read_bytes() for file in tmp_path.iterdir()} == before


def test_minutes_of_another_exchange_or_no_minutes_are_refused(tmp_path):
    with pytest.raises(HistoryDataError, match="download them with python -m trade_tool.replay.entry_minutes"):
        entry_minutes.load_entry_minutes(tmp_path, 15)

    entry_minutes.update_entry_minutes(source_for(MinuteExchange()), {BTC: _times(10)}, 15, tmp_path)
    other = MinuteExchange()
    other.id = "kraken"
    with pytest.raises(HistoryDataError, match="stored from binance, not kraken"):
        entry_minutes.update_entry_minutes(source_for(other), {BTC: _times(14)}, 15, tmp_path)


# ---------------------------------------------------------------------------
# The command --round-2
# ---------------------------------------------------------------------------

STRONG = _series(420, 180)  # profit factor 2.333, average R +0.4
WEAK = _series(310, 290)  # 1.069 and +0.033
ENOUGH_FIRST = _series(180, 120)  # 1.5 and +0.2 from 300 trades
ENOUGH_LATER = _series(90, 60)  # the same from 150: 450 together, 50 too few


MINUTES = {"sha256": "f00d" * 16, "windows": 900, "empty_windows": 3, "source": "binance"}


class Round2StandIn:
    """Takes the place of the candles, the minutes and ``run_replay`` in ``--round-2``."""

    def __init__(self, monkeypatch, first, later):
        self.first, self.later, self.calls = first, later, []
        monkeypatch.setattr(command, "load_candles", lambda start, end, params: (start, end))
        monkeypatch.setattr(command, "read_entry_minutes", lambda directory, minutes: ({}, MINUTES))
        monkeypatch.setattr(command, "run_replay", self.run_replay)

    def run_replay(self, candles, start, end, params, risk_config, limit_orders):
        assert candles == (start, end) and params == VERSIONS["V4"].rules
        assert limit_orders.cost_per_fill == 0.0003
        name = next(name for name, version in ROUND_2.items() if version.risk == risk_config)
        period = "first" if start.year == 2021 else "later"
        self.calls.append((name, period))
        series = (self.first if period == "first" else self.later)[name]
        result = _result(_traded(series, start), start=start, end=end)
        settings = {
            **result.settings, "timeframe": params.timeframe, "cost_per_fill": 0.0008,
            "limit_order_cost": 0.0003,
        }
        return replace(result, settings=settings, orders_placed=900, orders_filled=600)


MEETS = "meets all KEEP limits in both periods."
NOT_RUN = (
    "misses these limits in the first period: profit factor, average R, so it does not run on "
    "the later period."
)
LATER_MISS = "misses these limits in the later period: profit factor, average R."
RETIRED = "the strategy is retired, because no version meets all KEEP limits of both periods."


@pytest.mark.parametrize("first, later, best, reason", [
    pytest.param(
        {"V5": STRONG, "V6": STRONG}, {"V5": STRONG, "V6": STRONG}, "V5",
        f"V5 {MEETS} V6 {MEETS}", id="V5 wins when both pass",
    ),
    pytest.param(
        {"V5": STRONG, "V6": STRONG}, {"V5": WEAK, "V6": STRONG}, "V6",
        f"V5 {LATER_MISS} V6 {MEETS}", id="only V6 passes",
    ),
    pytest.param(
        {"V5": WEAK, "V6": STRONG}, {"V6": STRONG}, "V6",
        f"V5 {NOT_RUN} V6 {MEETS}", id="V5 does not run on the later period",
    ),
    pytest.param(
        {"V5": STRONG, "V6": WEAK}, {"V5": WEAK}, None,
        f"V5 {LATER_MISS} V6 {NOT_RUN}", id="none passes",
    ),
    pytest.param(
        {"V5": WEAK, "V6": WEAK}, {}, None, f"V5 {NOT_RUN} V6 {NOT_RUN}", id="none runs later",
    ),
    pytest.param(
        {"V5": ENOUGH_FIRST, "V6": WEAK}, {"V5": ENOUGH_LATER}, None,
        f"V5 has too few closed trades in the two periods together. V6 {NOT_RUN}",
        id="too few together",
    ),
])
def test_round_2_runs_the_later_period_only_for_a_version_that_meets_all_limits(
    monkeypatch, capsys, first, later, best, reason
):
    stand_in = Round2StandIn(monkeypatch, first, later)

    assert command.main(["--round-2"], today=date(2026, 12, 26)) == 0

    assert stand_in.calls == [("V5", "first"), ("V6", "first")] + [
        (name, "later") for name in ("V5", "V6") if name in later
    ]
    stem = "round2_2021-01-01_" + ("2026-11-30" if later else "2024-12-31")
    assert sorted(path.name for path in command.REPORT_DIR.iterdir()) == [f"{stem}.json", f"{stem}.md"]
    document = json.loads((command.REPORT_DIR / f"{stem}.json").read_text(encoding="utf-8"))
    assert list(document) == [
        "commit", "code_modified", "entry_minutes", "outcome", "best", "next", "versions", "later",
    ]
    assert document["entry_minutes"] == {"sha256": "f00d" * 16, "windows": 900, "empty_windows": 3}
    outcome, next_step = ("KEEP", "ADOPT") if best else ("NOT KEEP", "RETIRE")
    assert (document["outcome"], document["best"], document["next"]) == (outcome, best, next_step)
    assert list(document["versions"]) == ["V5", "V6"] and list(document["later"]) == list(later)
    for name, run in document["later"].items():
        assert (run["period"], run["from"], run["to"]) == ("later", "2025-01-01", "2026-11-30")

    text = (command.REPORT_DIR / f"{stem}.md").read_text(encoding="utf-8")
    shown = capsys.readouterr().out
    follows = f"{best} becomes the app's rule set (M2-4)." if best else RETIRED
    for output in (text, shown):
        lines = output.splitlines()
        commit = next(at for at, line in enumerate(lines) if line.startswith("Commit: "))
        assert lines[commit + 1] == (
            f"Entry minutes: SHA-256 {'f00d' * 16}, 900 windows, 3 of them without a candle"
        )
        for line in (
            f"# Round 2 of the versions: {outcome}",
            f"Result: {outcome}",
            f"Version to adopt: {best or 'none'}",
            f"Next: {next_step}",
            f"Reason: {reason}",
            f"What follows: {follows}",
            "## The versions on 2021-01-01 to 2024-12-31",
        ):
            assert line in lines, line
        for name in later:
            assert f"## {name} on 2025-01-01 to 2026-11-30" in lines
        assert output.isascii()
    # The files hold the full report of every run, with both costs and the orders.
    reports = [line for line in text.splitlines() if line.startswith("## Report of ")]
    assert reports == [f"## Report of {name}: 2021-01-01 to 2024-12-31" for name in ("V5", "V6")] + [
        f"## Report of {name}: 2025-01-01 to 2026-11-30" for name in later
    ]
    for line in (
        "- Setting cost_per_fill: 0.0008",
        "- Setting limit_order_cost: 0.0003",
        "- Limit orders: 900 placed, 600 filled",
    ):
        assert text.splitlines().count(line) == len(reports), line
    assert "## Report of " not in shown


@pytest.mark.parametrize("argv", [
    ["--round-2", "--round-1"],
    ["--round-2", "--evidence"],
    ["--round-2", "--from", "2024-01-01"],
    ["--round-2", "--to", "2024-01-01"],
])
def test_round_2_takes_no_dates_and_no_other_order(monkeypatch, argv):
    stand_in = Round2StandIn(monkeypatch, {}, {})

    with pytest.raises(SystemExit) as stop:
        command.main(argv)

    assert stop.value.code == 2 and stand_in.calls == []


class EveryMinute(FakeExchange):
    """Every minute trades far beyond every price, so every order is filled."""

    def __init__(self):
        super().__init__([], now_ms=0)

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):
        assert timeframe == "1m"
        return [[since + i * 60_000, 100.0, 1e9, 1e-9, 100.0, 1.0] for i in range(limit)]


def test_round_2_runs_from_start_to_end_with_the_real_runner_on_made_up_candles(
    tmp_path, monkeypatch, capsys
):
    # Stand-ins for the dates and for the numbers of trades only; rules and runner are real.
    monkeypatch.setattr(report, "FIRST_PERIOD", (date(2024, 2, 1), date(2024, 2, 15)))
    monkeypatch.setattr(report, "LATER_PERIOD_FIRST_DAY", date(2024, 2, 16))
    monkeypatch.setattr(report, "ENOUGH_TRADES", {
        "1h": {"first": 1, "later": 1, "both": 2},
        "4h": {"first": 1, "later": 1, "both": 2},
    })
    first, end = datetime(2023, 11, 1, tzinfo=timezone.utc), datetime(2024, 3, 1, tzinfo=timezone.utc)
    step = timedelta(hours=4)
    count = int((end - first) / step)
    # 40 candles that rise by 0.5%, then 4 that fall by 3%, over and over.
    close = 100.0 * np.cumprod(np.resize([1.005] * 40 + [0.97] * 4, count))
    opened = np.concatenate([[100.0], close[:-1]])
    candles = [
        [int((first + i * step).timestamp() * 1000), float(o), float(max(o, c)) * 1.005,
         float(min(o, c)) * 0.995, float(c), 30.0 if i % 3 == 0 else 10.0]
        for i, (o, c) in enumerate(zip(opened, close))
    ]
    for symbol in WATCHLIST:
        exchange = FakeExchange(candles, now_ms=int(end.timestamp() * 1000))
        update_history(source_for(exchange), symbol, "4h", first, exchange.now_ms, tmp_path / "storage" / "history")

    # Without the minutes nothing runs and nothing is written.
    assert command.main(["--round-2"], today=date(2024, 3, 1)) == 1
    assert "download them with python -m trade_tool.replay.entry_minutes" in capsys.readouterr().err
    assert not (tmp_path / "storage" / "replay").exists()

    assert entry_minutes.main([], source=source_for(EveryMinute()), today=date(2024, 3, 1)) == 0
    assert command.main(["--round-2"], today=date(2024, 3, 1)) == 0

    def refuse(constant):
        raise AssertionError(f"{constant} is not valid JSON")

    stem = command.REPORT_DIR / "round2_2024-02-01_2024-02-29"
    document = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"), parse_constant=refuse)
    # The report names the minutes it used.
    stored = json.loads(
        (tmp_path / "storage" / "history" / "entry_minutes_15m.manifest.json").read_text("utf-8")
    )
    assert document["entry_minutes"] == {
        key: stored[key] for key in ("sha256", "windows", "empty_windows")
    }
    assert f"Entry minutes: SHA-256 {stored['sha256']}, {stored['windows']} windows, 0 of them " in (
        stem.with_suffix(".md").read_text(encoding="utf-8")
    )
    v4 = VERSIONS["V4"].rules
    assert list(document["versions"]) == ["V5", "V6"]
    runs = [*document["versions"].items(), *document["later"].items()]
    for name, run in runs:
        summary = run["summary"]
        assert summary["settings"]["breakout"] == {**asdict(v4), "entry_priority": list(v4.entry_priority)}
        assert summary["settings"]["risk"] == ROUND_2[name].risk.to_dict()
        assert summary["settings"]["limit_order_cost"] == 0.0003
        assert summary["orders"]["placed"] == summary["orders"]["filled"] > 0
        assert summary["trades"] == len(run["trades"]) > 0
    assert list(document["later"]) == [
        name for name, run in document["versions"].items() if all(run["keep_limits_met"].values())
    ]
    assert (document["outcome"], document["best"], document["next"]) == ("KEEP", "V5", "ADOPT")
