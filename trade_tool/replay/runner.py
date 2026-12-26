"""Replay the app's crypto path over stored candles (M1-6).

There is one step per candle, right after it closed: the clock shows the opening
time of the next candle, and that candle's opening price is the live price. A
step belongs to the run when its time lies in ``start <= time < end``.

Signals, ranking, sizing, stops and exits are the app's own code. The replay
adds no trading rule: it cuts the candles to what was known at the step, takes
the cost of each trade from the cash the moment it closes and collects what a
report needs. ``LimitOrders`` changes one thing, as V5 and V6 of DEC-1 ask for:
entries are limit orders that are not always filled.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from trade_tool.config import (
    CRYPTO_DEFAULT_LIMIT,
    MIN_PLANNED_RISK_SHARE,
    TREND_BREAKOUT,
    WATCHLIST,
    StrategyConfig,
    TrendBreakoutConfig,
)
from trade_tool.execution import TradeExecutor
from trade_tool.market_data.history import HISTORY_DIR, HistoryDataError, load_history
from trade_tool.models import PositionRecord, TradeRecord
from trade_tool.pipeline import compute_trend_breakout_signals, evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine
from trade_tool.risk.models import RiskReason
from trade_tool.signals import compute_btc_regime

# The cost of one fill as a share of its value (DEC-1: 0.08%).
COST_PER_FILL = 0.0008

# After this many candles per period of its longest EMA, an EMA of the rules depends less
# than 0.01% on its first candle.
_CANDLES_PER_EMA_PERIOD = 5

_PRICES = ("open", "high", "low", "close")
_CANDLE = [*_PRICES, "volume"]


@dataclass(frozen=True)
class ReplayTrade:
    """A closed trade. ``cost`` covers both fills; the times are aware UTC."""

    symbol: str
    side: str
    amount: float
    entry_time: datetime
    entry_price: float
    first_stop: float
    exit_time: datetime
    exit_price: float
    cost: float


@dataclass(frozen=True)
class LimitOrders:
    """Entries by limit order at the signal candle's close (V5 and V6 of DEC-1).

    ``minutes`` maps a pair to the lowest low and highest high while its order
    stands: a frame with the columns ``low`` and ``high``, indexed by the opening
    time of the candle after the signal; a window without any candle has NaN in
    both (``trade_tool.replay.entry_minutes``). ``cost_per_fill`` is the cost of
    the entry fill; the exit pays the cost per fill of the run.
    """

    minutes: Mapping[str, pd.DataFrame]
    cost_per_fill: float


@dataclass(frozen=True)
class ReplayResult:
    """What a run leaves behind for the report."""

    trades: list[ReplayTrade]  # in the order in which they closed
    open_positions: list[PositionRecord]
    skipped_below_minimum: int  # entries below the minimum share of the planned risk
    initial_cash: float
    final_cash: float  # free cash, after the costs of the closed trades
    settings: dict  # everything that shaped the run, ready for JSON
    fingerprint: str  # SHA-256 over the candles of the run
    orders_placed: int = 0  # limit orders; both stay 0 without limit orders
    orders_filled: int = 0


def load_candles(
    start: datetime,
    end: datetime,
    *,
    symbols: Sequence[str] = WATCHLIST,
    params: TrendBreakoutConfig = TREND_BREAKOUT,
    timeframe: Optional[str] = None,
    directory: Path = HISTORY_DIR,
) -> dict[str, pd.DataFrame]:
    """The stored candles that ``run_replay`` needs from ``start`` up to ``end``.

    Each pair of ``symbols`` and the regime pair, from its first stored candle on.
    A pair with too few candles before ``start`` is refused: 1,000 are needed, or
    five times the longest EMA of the rules when that is less.
    """
    timeframe = timeframe or params.timeframe
    longest_ema = max(params.trend_ema_period, params.regime_slow_ema)
    needed = min(CRYPTO_DEFAULT_LIMIT, _CANDLES_PER_EMA_PERIOD * longest_ema)
    frames = {}
    for symbol in dict.fromkeys([*symbols, params.regime_symbol]):
        frame = load_history(symbol, timeframe, end=end, directory=directory)
        before = int((frame.index < start).sum())
        if before < needed:
            raise HistoryDataError(
                f"{symbol} {timeframe}: {before} candles before {start:%Y-%m-%d}, but "
                f"{needed} are needed; download the history from an earlier date"
            )
        frames[symbol] = frame
    return frames


def run_replay(
    candles: Mapping[str, pd.DataFrame],
    start: datetime,
    end: datetime,
    *,
    symbols: Sequence[str] = WATCHLIST,
    timeframe: Optional[str] = None,
    cfg: Optional[StrategyConfig] = None,
    params: TrendBreakoutConfig = TREND_BREAKOUT,
    risk_config: Optional[RiskConfig] = None,
    cost_per_fill: float = COST_PER_FILL,
    initial_cash: Optional[float] = None,
    limit_orders: Optional[LimitOrders] = None,
) -> ReplayResult:
    """The trades the app would have made from ``start`` up to ``end``.

    ``candles`` maps each pair to its raw candle frame, shaped as
    ``load_history`` returns it, including the candles before ``start`` that the
    indicators need; the regime pair is needed even when it is not traded.
    ``timeframe`` is the strategy's unless given. The account lives in memory:
    no file is written and nothing is printed.

    With ``limit_orders``, the cycle plans each entry at the signal candle's close
    instead of the opening price; an order that was not filled is taken back after
    the step. A signal without a stored window raises ``HistoryDataError``.
    """
    if timeframe is not None:
        params = replace(params, timeframe=timeframe)
    cfg = cfg if cfg is not None else StrategyConfig()
    if initial_cash is not None:
        cfg = replace(cfg, initial_cash=initial_cash)
    if risk_config is None:
        risk_config = RiskConfig(min_planned_risk_share=MIN_PLANNED_RISK_SHARE)
    # tz_convert raises for a time without a zone.
    start, end = pd.Timestamp(start).tz_convert("UTC"), pd.Timestamp(end).tz_convert("UTC")
    symbols = list(dict.fromkeys(symbols))

    frames, steps, signals = signals_of_the_steps(candles, start, end, symbols, cfg, params)
    opening = {symbol: _as_it_opens(frame) for symbol, frame in signals.items()}
    has_entry = {symbol: entry_signals(frame) for symbol, frame in signals.items()}
    # Row of each step's candle in each pair's frame; -1 when the pair has none.
    rows = {symbol: frame.index.get_indexer(steps) for symbol, frame in signals.items()}

    moment = start.to_pydatetime()  # the simulated time; every step moves it
    entry_cost = None if limit_orders is None else limit_orders.cost_per_fill
    executor = _ReplayExecutor(
        cfg, clock=lambda: moment, cost_per_fill=cost_per_fill, entry_cost=entry_cost
    )
    risk_engine = RiskEngine(risk_config)
    entries: dict[int, TradeRecord] = {}
    trades: list[ReplayTrade] = []
    skipped = placed = filled = 0

    # The executor prints every trade and every moved stop.
    with contextlib.redirect_stdout(io.StringIO()):
        for step, opened_at in enumerate(steps):
            # Only a held pair or one with an entry on the closed candle can act;
            # for every other pair the cycle would just advance its candle marker.
            data = {}
            for symbol in symbols:
                row = rows[symbol][step]
                if row > 0 and (executor.portfolio.is_holding(symbol) or has_entry[symbol][row - 1]):
                    data[symbol] = pd.concat([
                        signals[symbol].iloc[max(0, row - CRYPTO_DEFAULT_LIMIT + 1):row],
                        opening[symbol].iloc[row:row + 1],
                    ])
            if not data:
                continue

            moment = opened_at.to_pydatetime()
            stopped: list[TradeRecord] = []
            orders: dict[str, tuple[float, pd.Series]] = {}  # limit and window
            if limit_orders is not None:
                # The cycle's stop check runs first, to know which pairs are still
                # held; its own call then finds nothing new. A pair that is not held
                # and signalled on the closed candle may place an order: the limit,
                # that candle's close, is its live price instead of the opening price.
                stopped = executor.check_closed_candle_stops(
                    data, atr_multiplier=params.trailing_atr_multiplier, timeframe=params.timeframe
                )
                for symbol, frame in data.items():
                    signalled = has_entry[symbol][rows[symbol][step] - 1]
                    if signalled and not executor.portfolio.is_holding(symbol):
                        limit = float(frame["close"].iat[-2])
                        orders[symbol] = limit, _window(limit_orders, symbol, opened_at)
                        frame.iloc[-1, frame.columns.get_indexer(_PRICES)] = limit
            executed = [*stopped, *evaluate_and_trade_all(
                data,
                executor,
                risk_engine=risk_engine,
                timeframe=params.timeframe,
                freshness_by_symbol=dict.fromkeys(data, True),
                trailing_stop=params,
            )]
            for record in executed:
                if record.side == "OPEN":
                    if limit_orders is not None:
                        placed += 1
                        if not _filled(record.position_side, *orders[record.symbol]):
                            _take_back(executor, record)
                            continue
                        filled += 1
                    entries[record.position_id] = record
                    continue
                entry = entries.pop(record.position_id)
                trades.append(_closed_trade(entry, record, cost_per_fill, entry_cost))
            skipped += sum(
                RiskReason.BLOCK_RISK_BELOW_MINIMUM.value in decision.record.reasons
                for decision in executor.last_decision_plan.decisions
            )

    return ReplayResult(
        trades=sorted(trades, key=lambda trade: trade.exit_time),
        open_positions=list(executor.portfolio.active_positions.values()),
        skipped_below_minimum=skipped,
        initial_cash=cfg.initial_cash,
        final_cash=executor.portfolio.cash,
        settings={
            "start": start.isoformat(),
            "end": end.isoformat(),
            "symbols": symbols,
            "timeframe": params.timeframe,
            "window_candles": CRYPTO_DEFAULT_LIMIT,
            "initial_cash": cfg.initial_cash,
            "cost_per_fill": cost_per_fill,
            **({} if entry_cost is None else {"limit_order_cost": entry_cost}),
            "strategy": cfg.to_dict(),
            "breakout": {**asdict(params), "entry_priority": list(params.entry_priority)},
            "risk": risk_config.to_dict(),
        },
        fingerprint=_fingerprint(frames),
        orders_placed=placed,
        orders_filled=filled,
    )


def signals_of_the_steps(
    candles: Mapping[str, pd.DataFrame],
    start: pd.Timestamp,
    end: pd.Timestamp,
    symbols: Sequence[str],
    cfg: StrategyConfig,
    params: TrendBreakoutConfig,
) -> tuple[dict[str, pd.DataFrame], pd.DatetimeIndex, dict[str, pd.DataFrame]]:
    """The candles of a run, its steps and the signals of each pair.

    The frames hold the candle columns of ``symbols`` and the regime pair up to
    ``end``; the steps are the opening times of the pairs' candles from ``start`` on.
    """
    # Only the candle columns of a poll, and nothing that opens at or after the end.
    frames = {
        symbol: candles[symbol].loc[candles[symbol].index < end, _CANDLE].astype(float)
        for symbol in dict.fromkeys([*symbols, params.regime_symbol])
    }
    steps = pd.DatetimeIndex([], tz="UTC")
    for symbol in symbols:
        steps = steps.union(frames[symbol].index)
    steps = steps[steps >= start]  # the frames already stop before the end

    regime = _regime_of_the_steps(frames[params.regime_symbol], steps, params)
    # copy() puts the columns of one type together again, which makes the
    # slicing of every step several times faster.
    signals = {
        symbol: compute_trend_breakout_signals(frames[symbol], cfg, regime, params).copy()
        for symbol in symbols
    }
    return frames, steps, signals


def entry_signals(signals: pd.DataFrame) -> np.ndarray:
    """True on the candles that signal an entry, long or short."""
    return (signals["long_entry"] | signals["short_entry"]).to_numpy(dtype=bool)


def _window(orders: LimitOrders, symbol: str, opened_at: pd.Timestamp) -> pd.Series:
    """The lowest low and highest high while the order of a signal stands."""
    frame = orders.minutes.get(symbol)
    if frame is None or opened_at not in frame.index:
        raise HistoryDataError(
            f"{symbol}: no minutes stored for the entry at {opened_at:%Y-%m-%d %H:%M} UTC; "
            "download them with python -m trade_tool.replay.entry_minutes"
        )
    return frame.loc[opened_at]


def _filled(side: str, limit: float, window: pd.Series) -> bool:
    """Whether the price traded beyond the limit in the order's minutes (DEC-1)."""
    return bool(window["low"] < limit if side == "LONG" else window["high"] > limit)


def _take_back(executor: TradeExecutor, record: TradeRecord) -> None:
    """Remove an order that was not filled, as if it had never been there."""
    position = executor.portfolio.active_positions.pop(record.symbol)
    executor.portfolio.cash += position.margin
    executor.trade_log.remove(record)


def _regime_of_the_steps(
    btc: pd.DataFrame, steps: pd.DatetimeIndex, params: TrendBreakoutConfig
) -> pd.Series:
    """The BTC regime of the last closed candle at each step, as the live scan sees it.

    The app calculates it from the last 1,000 candles, too few for its EMA400 to
    settle: calculated over the whole history, the label changes at other hours.
    """
    labels = {}
    # The newest candle of a window is the unfinished one, which compute_btc_regime drops.
    for newest in btc.index.searchsorted(steps, side="right"):
        window = btc.iloc[max(0, newest - CRYPTO_DEFAULT_LIMIT):newest]
        regime = compute_btc_regime(window, params)
        if len(regime):
            labels[regime.index[-1]] = regime.iat[-1]
    return pd.Series(labels, dtype=object)


def _as_it_opens(signals: pd.DataFrame) -> pd.DataFrame:
    """Each candle as a poll sees it the moment it opens: its opening price only."""
    opening = signals.copy()
    for name in opening.columns:
        if name in _PRICES:
            opening[name] = signals["open"]
        elif opening[name].dtype == bool:
            opening[name] = False
        else:
            opening[name] = np.nan
    return opening.copy()


def _cost(exit_: TradeRecord, cost_per_fill: float, entry_cost: Optional[float] = None) -> float:
    """The cost of the entry and the exit fill of a closed trade.

    ``entry_cost`` is that of a limit order; without it both fills cost the same.
    """
    if entry_cost is None:
        return cost_per_fill * exit_.amount * (exit_.entry_price + exit_.price)
    return exit_.amount * (entry_cost * exit_.entry_price + cost_per_fill * exit_.price)


class _ReplayExecutor(TradeExecutor):
    """The app's executor, in memory, that pays the cost of a trade as it closes.

    Every close goes through ``_close_position_locked``, be it a stop that a
    closed candle reached or one at the live price. The cost comes off right
    after the exit released the money, so a position that opens later in the
    same cycle is sized from what is left.
    """

    def __init__(
        self,
        cfg: StrategyConfig,
        *,
        clock: Callable[[], datetime],
        cost_per_fill: float,
        entry_cost: Optional[float] = None,
    ):
        super().__init__(cfg, storage_path=None, clock=clock)
        self._cost_per_fill = cost_per_fill
        self._entry_cost = entry_cost

    def _close_position_locked(self, *args, **kwargs) -> Optional[TradeRecord]:
        trade = super()._close_position_locked(*args, **kwargs)
        if trade is not None:
            self.portfolio.cash -= _cost(trade, self._cost_per_fill, self._entry_cost)
        return trade


def _closed_trade(
    entry: TradeRecord, exit_: TradeRecord, cost_per_fill: float, entry_cost: Optional[float]
) -> ReplayTrade:
    return ReplayTrade(
        symbol=exit_.symbol,
        side=exit_.position_side,
        amount=exit_.amount,
        entry_time=datetime.fromisoformat(entry.timestamp),
        entry_price=entry.price,
        first_stop=entry.stop_loss_price,
        exit_time=datetime.fromisoformat(exit_.timestamp),
        exit_price=exit_.price,
        cost=_cost(exit_, cost_per_fill, entry_cost),
    )


def _fingerprint(frames: Mapping[str, pd.DataFrame]) -> str:
    """SHA-256 over the candles of the run, pair by pair in the order of their names."""
    digest = hashlib.sha256()
    for symbol in sorted(frames):
        frame = frames[symbol]
        digest.update(f"{symbol}\n{len(frame)}\n".encode("ascii"))
        digest.update(frame.index.as_unit("ms").asi8.astype("<i8").tobytes())
        digest.update(frame.to_numpy(dtype="<f8").tobytes())
    return digest.hexdigest()
