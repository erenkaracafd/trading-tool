"""Replay of the app's crypto path over stored candles (issue #160).

The trades that are calculated by hand use a prepared signal frame (ATR 2, an
entry where the candle says so); the others run the app's own signal functions
on made-up candles.
"""

import json
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tests.test_candle_history import START, FakeExchange, hours, make_candles, source_for
from trade_tool.config import (
    MIN_PLANNED_RISK_SHARE,
    TREND_BREAKOUT,
    WATCHLIST,
    StrategyConfig,
    TrendBreakoutConfig,
)
from trade_tool.market_data.history import HistoryDataError, update_history
from trade_tool.replay import runner
from trade_tool.replay.runner import load_candles, run_replay
from trade_tool.risk import RiskConfig
from trade_tool.signals import TREND_BREAKOUT_STRATEGY_ID, compute_btc_regime

BTC, ETH, SOL, XRP = "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"
PRICES = ["open", "high", "low", "close"]

# In the prepared frame the volume of a candle says which signal it carries.
QUIET, LONG, SHORT = 1.0, 2.0, 3.0

# Small windows, so that a few hundred candles give many real signals.
SMALL = TrendBreakoutConfig(
    breakout_lookback=3, trend_ema_period=5, adx_period=3, adx_threshold=1.0,
    regime_fast_ema=2, regime_slow_ema=4,
)


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def prepared(monkeypatch):
    def signals(raw, cfg, regime, params):
        return raw.assign(
            atr=2.0, rsi=50.0, macd=0.0, macd_signal=0.0, sma200=90.0, vol_sma20=1.0,
            breakout_high=raw["close"] - 1.0, breakout_low=raw["close"] + 1.0,
            long_entry=raw["volume"] == LONG, short_entry=raw["volume"] == SHORT,
            long_exit=False, short_exit=False, strategy_id=TREND_BREAKOUT_STRATEGY_ID,
        )

    monkeypatch.setattr(runner, "compute_trend_breakout_signals", signals)


def _at(hour: int, minute: int = 0, second: int = 0) -> datetime:
    """A moment on 2024-03-05, UTC."""
    return datetime(2024, 3, 5, hour, minute, second, tzinfo=timezone.utc)


def _candles(rows: dict, *, last: int, price: float = 100.0, missing: tuple = ()) -> pd.DataFrame:
    """Hourly candles of 2024-03-05 from 00:00 up to ``last``, flat at ``price``
    unless ``rows`` says otherwise: ``{hour: (open, high, low, close[, signal])}``."""
    opened, values = [], []
    for hour in range(last + 1):
        if hour in missing:
            continue
        row = rows.get(hour, (price,) * 4)
        opened.append(_at(hour))
        values.append((*row[:4], row[4] if len(row) > 4 else QUIET))
    return pd.DataFrame(values, columns=[*PRICES, "volume"], index=pd.DatetimeIndex(opened))


def _random_candles(count: int, seed: int) -> pd.DataFrame:
    """Hourly candles with trends and swings, the same for every run."""
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, count)))
    open_ = np.concatenate([[100.0], close[:-1]])
    reach = np.abs(rng.normal(0.0, 0.004, (2, count)))
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * (1 + reach[0]),
            "low": np.minimum(open_, close) * (1 - reach[1]),
            "close": close,
            "volume": rng.uniform(10.0, 100.0, count),
        },
        index=pd.date_range("2024-01-01", periods=count, freq="1h", tz="UTC"),
    )


def _from_closes(close: np.ndarray) -> pd.DataFrame:
    """Hourly candles that open at the close before them and reach 0.2 beyond both."""
    open_ = np.concatenate([close[:1], close[:-1]])
    return pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + 0.2,
            "low": np.minimum(open_, close) - 0.2,
            "close": close,
            "volume": 1.0,
        },
        index=pd.date_range("2024-01-01", periods=len(close), freq="1h", tz="UTC"),
    )


def _a_long_then_a_short() -> dict:
    """A LONG signal on the 09:00 candle and a SHORT signal on the 13:00 one."""
    return {BTC: _candles({
        9: (100.0, 100.0, 100.0, 100.0, LONG),
        10: (100.0, 104.0, 99.0, 103.0),    # stop 96 -> 104 - 2.5 x 2 = 99
        11: (103.0, 107.0, 102.0, 106.0),   # -> 102
        12: (106.0, 106.0, 101.0, 102.0),   # reaches 102
        13: (102.0, 102.0, 100.0, 100.0, SHORT),
        14: (100.0, 101.0, 96.0, 97.0),     # stop 104 -> 96 + 2.5 x 2 = 101
        15: (97.0, 98.0, 90.0, 91.0),       # -> 95
        16: (91.0, 96.0, 90.5, 95.5),       # reaches 95
        17: (95.5, 95.5, 95.5, 95.5),
    }, last=17)}


def test_a_long_and_a_short_are_replayed_with_their_trailing_stops_and_costs(prepared):
    result = run_replay(_a_long_then_a_short(), _at(8), _at(18), symbols=[BTC])

    long_trade, short_trade = result.trades
    # 0.5% of 1,000 over the 4 to the stop is 1.25.
    assert (long_trade.symbol, long_trade.side) == (BTC, "LONG")
    assert long_trade.amount == pytest.approx(1.25)
    assert (long_trade.entry_time, long_trade.entry_price, long_trade.first_stop) == (_at(10), 100.0, 96.0)
    assert (long_trade.exit_time, long_trade.exit_price) == (_at(12, 59, 59), 102.0)
    assert long_trade.cost == pytest.approx(0.0008 * 1.25 * (100 + 102))
    # 0.5% of 1,000 + 2.5 - 0.202 over 4 is 1.2528.
    assert (short_trade.symbol, short_trade.side) == (BTC, "SHORT")
    assert short_trade.amount == pytest.approx(1.2528)
    assert (short_trade.entry_time, short_trade.entry_price, short_trade.first_stop) == (_at(14), 100.0, 104.0)
    assert (short_trade.exit_time, short_trade.exit_price) == (_at(16, 59, 59), 95.0)
    assert short_trade.cost == pytest.approx(0.0008 * 1.2528 * (100 + 95))
    for trade in result.trades:
        assert trade.entry_time.utcoffset() == trade.exit_time.utcoffset() == timedelta(0)

    assert result.initial_cash == 1000.0
    assert result.final_cash == pytest.approx(1000 + 2 * 1.25 - 0.202 + 5 * 1.2528 - 0.1954368)
    assert result.open_positions == []


def test_the_next_position_is_sized_from_what_the_costs_left(prepared):
    amounts = {
        cost: run_replay(_a_long_then_a_short(), _at(8), _at(18), symbols=[BTC],
                         cost_per_fill=cost).trades[1].amount
        for cost in (0.0, 0.01)
    }

    # The LONG made 2.5; its costs at 1% are 2.525, which leaves 999.975 and not 1,002.5.
    assert amounts[0.0] == pytest.approx(1.2531)
    assert amounts[0.01] == pytest.approx(1.2499)


def test_the_given_cost_per_fill_is_reported_and_leaves_the_cash(prepared):
    result = run_replay(_a_long_then_a_short(), _at(8), _at(18), symbols=[BTC], cost_per_fill=0.01)

    long_trade, short_trade = result.trades
    assert long_trade.cost == pytest.approx(0.01 * 1.25 * (100 + 102))  # 2.525
    assert short_trade.cost == pytest.approx(0.01 * 1.2499 * (100 + 95))  # 2.437305
    # Before costs the LONG made 2.5 and the SHORT 5 x 1.2499.
    assert result.final_cash == pytest.approx(1000 + 2.5 + 5 * 1.2499 - 2.525 - 2.437305)


def _a_full_account_that_turns_over() -> dict:
    """BTC and ETH use up the cash at 10:00. At 11:00 the closed candle has reached
    BTC's stop and SOL signals. At 13:00 the opening price is beyond SOL's stop. XRP
    signals for 12:00 and for 13:00. Every stop is 4 under the entry at 800."""
    long = (800.0,) * 4 + (LONG,)
    return {
        BTC: _candles({9: long, 10: (800.0, 800.0, 796.0, 800.0)}, last=13, price=800.0),
        ETH: _candles({9: long}, last=13, price=800.0),
        SOL: _candles({10: long, 13: (790.0,) * 4}, last=13, price=800.0),
        XRP: _candles({11: long, 12: long}, last=13, price=800.0),
    }


def test_the_costs_leave_the_cash_before_the_same_step_opens_a_position(prepared):
    # At leverage 1.5 the 1.25 BTC take two thirds of the 1,000 and 0.625 ETH the rest.
    result = run_replay(_a_full_account_that_turns_over(), _at(10), _at(14), symbols=[BTC, ETH, SOL, XRP])

    btc, sol = result.trades
    assert (btc.symbol, btc.exit_time, btc.exit_price) == (BTC, _at(10, 59, 59), 796.0)
    assert btc.cost == pytest.approx(0.0008 * 1.25 * (800 + 796))  # 1.596
    # SOL gets what is left in that step: 666.67 - 5 - 1.596 = 660.07, which buys
    # 660.07 x 1.5 / 800 = 1.2376. Without the costs it would be 1.2406.
    assert (sol.symbol, sol.amount) == (SOL, pytest.approx(1.2376))
    assert (sol.exit_time, sol.exit_price) == (_at(13), 790.0)  # closed at the live price
    assert sol.cost == pytest.approx(0.0008 * 1.2376 * (800 + 790))  # 1.574
    assert result.skipped_below_minimum == 1  # XRP at 12:00: 0.017 of cash is left
    # XRP opens at 13:00 with 0.017 + 660.053 - 12.376 - 1.574 = 646.12.
    assert [position.symbol for position in result.open_positions] == [ETH, XRP]
    assert result.open_positions[1].amount == pytest.approx(1.2114)
    assert result.final_cash == pytest.approx(646.1204 - 1.2114 * 800 / 1.5, abs=1e-4)


def test_only_the_opening_price_of_the_unfinished_candle_reaches_the_cycle(monkeypatch):
    candles = {BTC: _random_candles(1100, seed=1), ETH: _random_candles(1100, seed=2)}
    seen = []
    cycle = runner.evaluate_and_trade_all

    def spy(data, executor, **options):
        seen.append((executor.utc_now(), data))
        return cycle(data, executor, **options)

    monkeypatch.setattr(runner, "evaluate_and_trade_all", spy)
    index = candles[BTC].index
    run_replay(candles, index[1040], index[-1], symbols=[BTC, ETH], params=SMALL)

    assert seen
    for now, data in seen:
        for symbol, frame in data.items():
            assert len(frame) == 1000 and frame.index[-1] == now
            assert (frame[PRICES].iloc[-1] == candles[symbol].loc[now, "open"]).all()
            for name, column in frame.drop(columns=PRICES).items():
                assert not column.iloc[-1] if column.dtype == bool else pd.isna(column.iloc[-1]), name
            assert not pd.isna(frame["ema_trend"].iloc[-2])


def test_the_regime_is_the_regime_pairs_from_the_last_1000_candles():
    # The first 199 of 1,199 BTC candles are far above the rest: the EMA400 of the whole
    # history is still up there and reads BEAR, while the last 1,000 candles only rise.
    params = replace(SMALL, regime_fast_ema=100, regime_slow_ema=400)
    rise = 100.0 + 0.1 * np.arange(1000)
    btc = _from_closes(np.concatenate([np.full(199, 1_000_000.0), rise]))
    # ETH falls all the way, so its own regime is BEAR, and breaks out on the last closed candle.
    eth = _from_closes(np.concatenate([200.0 - 0.08 * np.arange(1197), [110.0, 110.0]]))
    assert [compute_btc_regime(frame, params).iat[-1] for frame in (btc, btc.iloc[-1000:])] == [
        "BEAR", "BULL",
    ]
    assert compute_btc_regime(eth.iloc[-1000:], params).iat[-1] == "BEAR"

    start = btc.index[-1]
    result = run_replay({BTC: btc, ETH: eth}, start, start + timedelta(hours=1),
                        symbols=[ETH], params=params)

    assert [(position.symbol, position.position_side) for position in result.open_positions] == [
        (ETH, "LONG"),
    ]


def test_the_settings_and_the_starting_cash_reach_the_run(prepared):
    candles = {symbol: _candles({9: (100.0,) * 4 + (LONG,)}, last=10) for symbol in (BTC, ETH)}

    result = run_replay(
        candles, _at(10), _at(11), symbols=[BTC, ETH], initial_cash=2000.0,
        cfg=StrategyConfig(max_concurrent_positions=1),
        risk_config=RiskConfig(max_risk_per_trade_pct=1.0),
    )

    # One position only; 1% of 2,000 over the 4 to the stop is 5.
    [position] = result.open_positions
    assert position.amount == pytest.approx(5.0)
    assert result.initial_cash == 2000.0


def test_cutting_the_data_after_a_moment_changes_no_trade_closed_before_it():
    candles = {BTC: _random_candles(400, seed=1), ETH: _random_candles(400, seed=2)}
    index = candles[BTC].index
    moment = index[250]

    def run(frames):
        return run_replay(frames, index[50], index[-1], symbols=[BTC, ETH], params=SMALL)

    whole = run(candles)
    cut = run({symbol: frame[frame.index <= moment] for symbol, frame in candles.items()})

    before = [trade for trade in whole.trades if trade.exit_time < moment]
    assert len(before) >= 3
    assert [trade for trade in cut.trades if trade.exit_time < moment] == before


def test_a_step_belongs_to_the_run_from_the_start_up_to_but_not_at_the_end(prepared):
    candles = {BTC: _candles({
        8: (100.0, 100.0, 100.0, 100.0, LONG),
        9: (100.0, 100.0, 100.0, 100.0, LONG),
        10: (100.0, 104.0, 99.0, 103.0),
        11: (103.0, 103.0, 90.0, 95.0, LONG),  # would reach the stop at 12:00
    }, last=14)}

    result = run_replay(candles, _at(10), _at(12), symbols=[BTC])

    # The signal of the 09:00 candle enters at the start; nothing runs before it or at the end.
    assert result.trades == []
    [position] = result.open_positions
    assert datetime.fromisoformat(position.entry_time) == _at(10)
    assert (position.entry_price, position.stop_loss_price) == (100.0, 99.0)
    # An open position has paid no cost yet: only its margin of 125 / 1.5 is away.
    assert result.final_cash == pytest.approx(1000 - 125 / 1.5)
    assert run_replay({BTC: candles[BTC][candles[BTC].index < _at(12)]},
                      _at(10), _at(12), symbols=[BTC]) == result


def test_a_held_pair_without_a_candle_keeps_its_position_and_the_next_candle_is_checked(prepared):
    candles = {
        BTC: _candles({
            9: (100.0, 100.0, 100.0, 100.0, LONG),
            10: (100.0, 106.0, 99.0, 104.0),    # stop 96 -> 101
            12: (104.0, 105.0, 100.0, 101.0),   # reaches 101
            13: (101.0, 101.0, 101.0, 101.0),
        }, last=13, missing=(11,)),
        ETH: _candles({}, last=13),  # has a candle at 11:00, so there is a step then
    }

    result = run_replay(candles, _at(10), _at(14), symbols=[BTC, ETH])

    [trade] = result.trades
    assert (trade.entry_time, trade.exit_time, trade.exit_price) == (_at(10), _at(12, 59, 59), 101.0)


def test_a_run_on_4h_candles_steps_and_checks_stops_by_their_length(prepared):
    candles = _candles({
        1: (100.0, 100.0, 100.0, 100.0, LONG),
        2: (100.0, 104.0, 99.0, 103.0),     # stop 96 -> 99
        3: (103.0, 103.0, 98.0, 99.0),      # reaches 99
    }, last=4)
    candles.index = pd.date_range(_at(0), periods=5, freq="4h")

    result = run_replay({BTC: candles}, _at(4), _at(20), symbols=[BTC], timeframe="4h")

    [trade] = result.trades
    assert (trade.entry_time, trade.exit_time, trade.exit_price) == (_at(8), _at(15, 59, 59), 99.0)
    assert result.settings["timeframe"] == result.settings["breakout"]["timeframe"] == "4h"


def test_trades_are_listed_in_the_order_in_which_they_closed(prepared):
    # BTC reached its stop before the gap, which is found two hours later; ETH opens
    # under its stop in between, so it is closed first and lists second.
    candles = {
        BTC: _candles({
            9: (100.0, 100.0, 100.0, 100.0, LONG),
            10: (100.0, 101.0, 95.0, 100.0),
        }, last=12, missing=(11,)),
        ETH: _candles({
            9: (100.0, 100.0, 100.0, 100.0, LONG),
            10: (100.0, 101.0, 99.0, 100.0),
            11: (95.0, 95.0, 95.0, 95.0),
            12: (95.0, 95.0, 95.0, 95.0),
        }, last=12),
    }

    result = run_replay(candles, _at(10), _at(13), symbols=[BTC, ETH])

    assert [(trade.symbol, trade.exit_time, trade.exit_price) for trade in result.trades] == [
        (BTC, _at(10, 59, 59), 96.0), (ETH, _at(11), 95.0),
    ]


def test_two_runs_are_equal_and_write_and_print_nothing(prepared, tmp_path, capsys):
    first, second = (
        run_replay(_a_long_then_a_short(), _at(8), _at(18), symbols=[BTC]) for _ in range(2)
    )

    assert len(first.trades) == 2 and first == second
    assert list(tmp_path.iterdir()) == []
    assert capsys.readouterr() == ("", "")


def test_every_entry_below_the_minimum_risk_is_counted(prepared):
    # With ATR 2 the stop is 4 away: BTC at 800 takes 1,000 of the 1,500 that the
    # exposure limit allows and ETH at 320 takes 400, so SOL could risk 0.05% only.
    candles = {
        BTC: _candles({9: (800.0,) * 4 + (LONG,)}, last=11, price=800.0),
        ETH: _candles({9: (320.0,) * 4 + (LONG,)}, last=11, price=320.0),
        SOL: _candles({9: (800.0,) * 4 + (LONG,), 10: (800.0,) * 4 + (LONG,)}, last=11, price=800.0),
    }

    result = run_replay(candles, _at(10), _at(12), symbols=[BTC, ETH, SOL])

    assert result.skipped_below_minimum == 2  # SOL at 10:00 and again at 11:00
    assert [position.symbol for position in result.open_positions] == [BTC, ETH]


def test_the_defaults_are_the_apps():
    result = run_replay({symbol: _candles({}, last=10) for symbol in WATCHLIST}, _at(10), _at(11))

    settings = result.settings
    assert settings["symbols"] == WATCHLIST
    assert settings["timeframe"] == TREND_BREAKOUT.timeframe
    assert settings["breakout"] == {**asdict(TREND_BREAKOUT), "entry_priority": list(TREND_BREAKOUT.entry_priority)}
    assert settings["strategy"] == StrategyConfig().to_dict()
    assert settings["risk"] == RiskConfig(min_planned_risk_share=MIN_PLANNED_RISK_SHARE).to_dict()
    assert (settings["risk"]["max_risk_per_trade_pct"], MIN_PLANNED_RISK_SHARE) == (0.5, 0.35)
    assert settings["cost_per_fill"] == 0.0008
    assert settings["initial_cash"] == result.initial_cash == result.final_cash == 1000.0
    assert json.loads(json.dumps(settings)) == settings


def test_a_changed_price_or_a_changed_time_changes_the_fingerprint():
    candles = _candles({}, last=10)
    changed = candles.copy()
    changed.loc[_at(3), "low"] = 99.5
    earlier = candles.set_axis(candles.index - timedelta(hours=1))

    fingerprints = [
        run_replay({BTC: frame}, _at(10), _at(11), symbols=[BTC]).fingerprint
        for frame in (candles, changed, earlier)
    ]

    assert len(set(fingerprints)) == 3 and len(fingerprints[0]) == 64


def test_load_candles_gives_each_pair_the_1000_candles_before_the_start(tmp_path):
    for symbol in (BTC, ETH):
        exchange = FakeExchange(make_candles(1010), now_ms=hours(1010))
        update_history(source_for(exchange), symbol, "1h", START, exchange.now_ms, tmp_path)
    start = START + timedelta(hours=1000)
    end = start + timedelta(hours=5)

    frames = load_candles(start, end, symbols=[ETH], directory=tmp_path)

    assert list(frames) == [ETH, BTC]  # the regime pair comes along, traded or not
    for frame in frames.values():
        assert len(frame) == 1005 and frame.index[-1] == end - timedelta(hours=1)
    assert run_replay(frames, start, end, symbols=[ETH]).settings["symbols"] == [ETH]
    with pytest.raises(HistoryDataError, match="999 candles before"):
        load_candles(start - timedelta(hours=1), end, symbols=[ETH], directory=tmp_path)
