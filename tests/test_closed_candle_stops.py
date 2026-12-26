"""Stops on closed candles: each new closed candle is checked once (issue #158)."""

import json
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
import pytest

from trade_tool.config import TREND_BREAKOUT, StrategyConfig
from trade_tool.decision.engine import DecisionEngine
from trade_tool.execution import TradeExecutor
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskEngine

BTC = "BTC/USDT"
ETH = "ETH/USDT"

# Candles are (open, high, low, close), with an optional ATR (default 2). A LONG
# entered at 100 starts with its stop at 96 (2 ATR); a closed candle moves it to
# its high - 2.5 ATR. SHORT cases mirror the same candles around 100.
FLAT = (100.0, 100.0, 100.0, 100.0)
QUIET = (100.0, 101.0, 99.0, 100.0)         # the stop stays at 96
ENTRY_CANDLE = (100.0, 102.0, 99.0, 101.0)  # the stop moves to 102 - 5 = 97
TOUCH = (100.0, 101.0, 96.5, 99.0)          # low under 97
GAP = (95.0, 96.0, 94.0, 95.5)              # opens under 97
RISE = (101.0, 106.0, 98.0, 104.0)          # stays above 97; 106 - 5 = 101
DROP = (100.0, 100.0, 95.0, 97.0)           # low under 96


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _utc(hour: int, minute: int = 0, day: int = 5) -> datetime:
    """A moment in March 2024, far from the real time of any test run."""
    return datetime(2024, 3, day, hour, minute, tzinfo=timezone.utc)


class _Clock:
    """Settable simulated time."""

    now = _utc(0)

    def __call__(self) -> datetime:
        return self.now


def _mirror(candle: tuple) -> tuple:
    open_price, high, low, close = candle
    return (200.0 - open_price, 200.0 - low, 200.0 - high, 200.0 - close)


def _frame(*candles: tuple, live: float = 100.0, signal: str = "", lead: int = 10,
           timeframe: str = "1h") -> pd.DataFrame:
    """A poll of 2024-03-05: ``lead`` flat candles from 00:00, then ``candles``,
    all closed, then a forming one at ``live``. ``signal`` marks an entry on the
    last closed candle."""
    rows = [FLAT] * lead + list(candles) + [(live,) * 4]
    df = pd.DataFrame(
        [row[:4] for row in rows], columns=["open", "high", "low", "close"],
        index=pd.date_range(_utc(0), periods=len(rows), freq=timeframe),
    ).assign(
        atr=[row[4] if len(row) > 4 else 2.0 for row in rows], volume=100.0, rsi=50.0,
        macd=0.0, macd_signal=0.0, sma200=90.0,
        long_entry=False, long_exit=False, short_entry=False, short_exit=False,
    )
    if signal:
        df.loc[df.index[-2], f"{signal}_entry"] = True
    return df


def _cycle(executor: TradeExecutor, now: datetime, data, timeframe: str = "1h") -> list:
    """One cycle of the app at ``now``; ``data`` is the BTC frame or a frame per pair."""
    if isinstance(data, pd.DataFrame):
        data = {BTC: data}
    executor.clock.now = now
    return evaluate_and_trade_all(
        data, executor, risk_engine=RiskEngine(), timeframe=timeframe,
        freshness_by_symbol={symbol: True for symbol in data},
        scanner_scores={symbol: 1.0 for symbol in data},
        trailing_stop=TREND_BREAKOUT,
    )


def _open(side: str = "long", symbols: tuple = (BTC,), hour: int = 10, storage_path=None) -> TradeExecutor:
    """An executor with positions entered at 100 at ``hour``:01, stop at 96 (SHORT: 104)."""
    executor = TradeExecutor(StrategyConfig(), storage_path=storage_path, clock=_Clock())
    frames = {symbol: _frame(signal=side, lead=hour) for symbol in symbols}
    assert len(_cycle(executor, _utc(hour, 1), frames)) == len(symbols)
    return executor


@pytest.mark.parametrize(
    "side, candle, exit_price, stop",
    [
        ("long", TOUCH, 97.0, 97.0),
        ("long", GAP, 95.0, 97.0),
        ("long", RISE, None, 101.0),
        ("short", TOUCH, 103.0, 103.0),
        ("short", GAP, 105.0, 103.0),
        ("short", RISE, None, 99.0),
    ],
    ids=["long-touch", "long-gap", "long-miss", "short-touch", "short-gap", "short-miss"],
)
def test_a_touch_closes_at_the_stop_a_gap_at_the_open_and_a_miss_trails(side, candle, exit_price, stop):
    candles = [ENTRY_CANDLE, candle]
    if side == "short":
        candles = [_mirror(item) for item in candles]
    executor = _open(side)

    trades = _cycle(executor, _utc(12, 1), _frame(*candles, live=candles[-1][3]))

    if exit_price is None:
        assert trades == []
        assert executor.portfolio.active_positions[BTC].stop_loss_price == stop
    else:
        [closed] = trades
        assert (closed.reason, closed.price, closed.stop_loss_price) == ("STOP_LOSS", exit_price, stop)
        assert closed.timestamp == "2024-03-05T11:59:59+00:00"
        assert BTC not in executor.portfolio.active_positions


@pytest.mark.parametrize("side, stop", [("long", 96.0), ("short", 104.0)])
def test_the_candle_of_the_entry_closes_at_the_stop_even_when_it_opened_beyond_it(side, stop):
    candle = (95.0, 101.0, 95.0, 100.0)  # it opened under 96, before the entry at 10:01
    executor = _open(side)

    [closed] = _cycle(executor, _utc(11, 1), _frame(_mirror(candle) if side == "short" else candle))

    assert (closed.price, closed.timestamp) == (stop, "2024-03-05T10:59:59+00:00")


@pytest.mark.parametrize(
    "last, price, steady_exit_at",
    [
        ((107.0, 108.0, 104.5, 106.0, 4.0), 105.0, "2024-03-05T13:59:59+00:00"),
        # Opens beyond the stop: a run without a break sees that price live at 13:01.
        ((103.0, 104.0, 102.0, 103.5, 4.0), 103.0, "2024-03-05T13:01:00+00:00"),
    ],
    ids=["touch", "gap"],
)
def test_a_break_of_several_hours_gives_the_exit_of_a_run_without_a_break(last, price, steady_exit_at, capsys):
    candles = [
        ENTRY_CANDLE,                       # 10:00, stop 97
        (101.0, 110.0, 100.0, 108.0, 4.0),  # 11:00, stop 110 - 10 = 100
        (108.0, 109.0, 106.0, 107.0),       # 12:00, stop 110 - 5 = 105: still 11:00's high
        last,                               # 13:00, reaches 105; its wider ATR does not loosen it
    ]
    steady, after_break = _open(), _open()

    steady_trades = []
    for count in range(1, 5):  # one cycle after each candle, at the next one's opening price
        live = candles[count][0] if count < 4 else last[3]
        steady_trades += _cycle(steady, _utc(10 + count, 1), _frame(*candles[:count], live=live))
    trades = steady_trades + _cycle(after_break, _utc(14, 1), _frame(*candles, live=last[3]))

    assert [(t.price, t.stop_loss_price) for t in trades] == [(price, 105.0)] * 2
    assert [t.timestamp for t in trades] == [steady_exit_at, "2024-03-05T13:59:59+00:00"]
    assert "WARNING" not in capsys.readouterr().out


def test_other_timeframes_older_data_and_repeated_cycles_change_nothing():
    executor = _open()
    frame = _frame(ENTRY_CANDLE, RISE, live=104.0)

    def state() -> tuple:
        position = executor.portfolio.active_positions[BTC]
        return position.stop_loss_price, executor.last_processed_ts[BTC], len(executor.trade_log)

    _cycle(executor, _utc(12, 1), frame)
    checked = (101.0, "2024-03-05T11:00:00+00:00", 1)
    assert state() == checked

    # A 4h chart, whose closed 08:00 candle lies under the stop.
    four_hours = _frame((100.0, 101.0, 90.0, 100.0), lead=2, live=104.0, timeframe="4h")
    _cycle(executor, _utc(12, 2), four_hours, timeframe="4h")
    assert state() == checked
    # A 15m chart: its closed candles after 11:00, newer than the processed one, lie under
    # the stop, the 11:45 one far under it.
    quarters = _frame((100.0, 101.0, 90.0, 100.0), lead=47, live=104.0, timeframe="15min")
    _cycle(executor, _utc(12, 2), quarters, timeframe="15m")
    assert state() == checked
    _cycle(executor, _utc(12, 3), _frame(ENTRY_CANDLE, live=104.0))  # data that ends an hour earlier
    assert state() == checked
    _cycle(executor, _utc(12, 4), frame)
    assert state() == checked


def test_the_moved_stop_is_saved_with_its_candle_and_a_restart_gives_the_same_exit(tmp_path):
    path = tmp_path / "trades.json"
    executor = _open(storage_path=str(path))

    # The process dies right after the stop check.
    with patch.object(DecisionEngine, "extract_candidates", side_effect=RuntimeError("crash")):
        with pytest.raises(RuntimeError, match="crash"):
            _cycle(executor, _utc(12, 1), _frame(ENTRY_CANDLE, RISE, live=104.0))

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["portfolio"]["active_positions"][BTC]["stop_loss_price"] == 101.0
    assert saved["last_processed_ts"][BTC] == "2024-03-05T11:00:00+00:00"

    restarted = TradeExecutor(StrategyConfig(), storage_path=str(path), clock=_Clock())
    noon = (104.0, 104.0, 100.0, 102.0)  # 12:00, low under 101
    [closed] = _cycle(restarted, _utc(13, 1), _frame(ENTRY_CANDLE, RISE, noon, live=102.0))

    # Checked a second time, the 11:00 candle (low 98) would have closed it at 11:59:59.
    assert (closed.price, closed.timestamp) == (101.0, "2024-03-05T12:59:59+00:00")


def test_a_stop_reached_yesterday_is_dated_to_that_day_and_not_counted_today():
    executor = _open(hour=22)

    [closed] = _cycle(executor, _utc(0, 1, day=6), _frame(QUIET, DROP, lead=22, live=97.0))

    assert closed.timestamp == "2024-03-05T23:59:59+00:00"
    assert executor.realized_pnl_today() == 0.0  # the clock is on 6 March
    assert executor.realized_pnl_today(now=_utc(23)) < 0


def test_a_signal_on_the_stopped_candle_opens_a_trade_in_the_same_cycle():
    executor = _open()

    trades = _cycle(executor, _utc(11, 1), _frame(DROP, live=97.0, signal="short"))

    assert [(t.side, t.position_side, t.price) for t in trades] == [
        ("CLOSE", "LONG", 96.0), ("OPEN", "SHORT", 97.0),
    ]


def test_exits_of_a_break_are_booked_in_the_order_of_time():
    executor = _open(symbols=(BTC, ETH))
    assert list(executor.portfolio.active_positions) == [BTC, ETH]
    data = {BTC: _frame(QUIET, QUIET, DROP), ETH: _frame(QUIET, DROP, QUIET)}

    trades = _cycle(executor, _utc(13, 1), data)

    assert [(t.symbol, t.timestamp) for t in trades] == [
        (ETH, "2024-03-05T11:59:59+00:00"), (BTC, "2024-03-05T12:59:59+00:00"),
    ]
    assert [t.symbol for t in sorted(executor.trade_log, key=lambda t: t.id) if t.side == "CLOSE"] == [ETH, BTC]


def test_missing_candles_are_reported_and_the_check_starts_with_the_oldest_one(capsys):
    executor = _open()
    # After a long break the poll no longer reaches back: its oldest candle opens at 14:00.
    frame = _frame(FLAT, FLAT, FLAT, FLAT, DROP, QUIET).iloc[14:]

    [closed] = _cycle(executor, _utc(16, 1), frame)

    assert (closed.price, closed.timestamp) == (96.0, "2024-03-05T14:59:59+00:00")
    assert "WARNING: BTC/USDT: candles before 2024-03-05 14:00 UTC are missing" in capsys.readouterr().out
