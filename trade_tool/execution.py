"""Trade Tool — trade execution (paper trading now, live-ready structure for later)."""

from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from trade_tool.config import STORAGE_PATH, VALID_SIDES, StrategyConfig
from trade_tool.models import (
    EntryAttemptResult,
    Portfolio,
    PositionRecord,
    RiskRuntimeState,
    TradeRecord,
)
from trade_tool.risk.models import (
    AssetClass,
    OpenPositionRiskInput,
    RiskDecision,
    RiskReason,
    is_risk_reason_retryable,
)


import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Trade execution (paper trading now, live-ready structure for later)
# ---------------------------------------------------------------------------

from trade_tool.locking import FileLock
from trade_tool.stops import (
    calculate_candle_stop_fill,
    calculate_close_proceeds,
    calculate_position_pnl_pct,
    calculate_trailing_stop,
    check_position_stop_trigger,
    ratchet_stop,
)


def _parse_utc_timestamp(value) -> Optional[datetime]:
    """Aware UTC datetime from a persisted ISO timestamp (naive values are UTC)."""
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_valid_id(value) -> bool:
    """A persisted trade/position ID counts for collision detection only when
    it is a genuine positive integer. bools (an int subclass) and NaN-like
    floats are excluded so malformed record IDs can neither create a false
    collision nor mask a real one."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _generate_corrupt_backup_path(storage_path: str) -> str:
    """Generate a collision-free backup path with microsecond precision."""
    timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    base_path = f"{storage_path}.corrupt.{timestamp_str}.bak"
    if not os.path.exists(base_path):
        return base_path
    counter = 1
    while True:
        seq_path = f"{storage_path}.corrupt.{timestamp_str}_{counter}.bak"
        if not os.path.exists(seq_path):
            return seq_path
        counter += 1


def _generate_archive_path(storage_path: str, now: datetime) -> str:
    """A name next to the ledger that no file has yet: ``trades.<UTC time>.archive.json``."""
    root = os.path.splitext(storage_path)[0]
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = f"{root}.{stamp}.archive.json"
    counter = 1
    while os.path.exists(path):
        path = f"{root}.{stamp}_{counter}.archive.json"
        counter += 1
    return path


# Replacing the ledger is blocked on Windows while another program has the file
# open. The save then waits and tries again, for about one second in all.
SAVE_RETRIES = 20
SAVE_RETRY_DELAY_SECONDS = 0.05


def _replace_when_free(source: str, target: str) -> None:
    """``os.replace``, tried again for a short time while it is blocked."""
    for _ in range(SAVE_RETRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(SAVE_RETRY_DELAY_SECONDS)
    os.replace(source, target)


class TradeExecutor:
    """Executes trades against a persisted, simulated, multi-asset,
    long-and-short margin portfolio.

    Currently paper-trading only. To go live later: keep this public
    interface (`open_position` / `close_position` /
    `check_stop_loss_take_profit`) and swap the internals for
    `self.exchange.create_order(...)` calls (with the appropriate `side` and
    `reduceOnly`/position-mode flags) using an authenticated ccxt instance —
    the rest of the app (Streamlit UI, CLI, signal logic) does not need to
    change.

    ``clock`` returns the executor's time as an aware UTC datetime; by default
    it is the real time. ``storage_path=None`` keeps the state in memory: no
    file is read or written, not even a lock file.
    """

    last_entry_attempt: Optional[EntryAttemptResult] = None
    risk_runtime: RiskRuntimeState

    def __init__(
        self,
        cfg: StrategyConfig,
        storage_path: Optional[str] = STORAGE_PATH,
        live: bool = False,
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self.cfg = cfg
        self.storage_path = storage_path
        self.live = live
        self.clock = clock
        self._memory_lock = threading.Lock()

        self.portfolio = Portfolio(cash=cfg.initial_cash)
        self.trade_log: list[TradeRecord] = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts: dict[str, Optional[str]] = {}
        self.risk_runtime = RiskRuntimeState()
        self.last_entry_attempt = None
        self.last_decision_plan: Optional[object] = None
        self.last_decision_audit_error: Optional[str] = None
        self.last_cycle_audit: Optional[object] = None  # of the last evaluate_and_trade_all



        self._last_mtime: Optional[float] = None
        self._last_size: Optional[int] = None
        self._unread = False  # the ledger is there but could not be read

        self._load()

    def utc_now(self) -> datetime:
        """The executor's time: the injected ``clock``, else the real time."""
        if self.clock is not None:
            return self.clock()
        return datetime.now(timezone.utc)

    @property
    def lock_path(self) -> Optional[str]:
        return None if self.storage_path is None else f"{self.storage_path}.lock"

    # -- persistence ---------------------------------------------------

    def _state_lock(self):
        """Guard for one read-modify-write of the state."""
        if self.storage_path is None:
            return self._memory_lock
        return FileLock(self.lock_path)

    def _sync_disk_state_if_modified(self) -> None:
        """Reload persisted state if an external writer updated the file."""
        if self.storage_path is None or not os.path.exists(self.storage_path):
            return
        try:
            st = os.stat(self.storage_path)
            if (st.st_mtime, st.st_size) != (self._last_mtime, self._last_size):
                self._load()
        except OSError:
            pass

    def _load(self) -> None:
        if self.storage_path is None:
            return
        self._unread = False
        # Proactively clean up any stale .tmp file left by an interrupted prior save.
        tmp_path = f"{self.storage_path}.tmp"
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

        if not os.path.exists(self.storage_path):
            return
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            if not isinstance(state, dict):
                raise ValueError(
                    f"invalid persisted state: top-level value must be a JSON object, "
                    f"got {type(state).__name__}"
                )
            p = state.get("portfolio", {})
            active_positions = {
                sym: PositionRecord.from_dict(pos) for sym, pos in p.get("active_positions", {}).items()
            }
            self.portfolio = Portfolio(cash=p.get("cash", self.cfg.initial_cash), active_positions=active_positions)
            self.trade_log = [TradeRecord.from_dict(t) for t in state.get("trade_log", [])]
            trade_ids = {t.id for t in self.trade_log if _is_valid_id(t.id)}
            position_ids = (
                {pos.position_id for pos in active_positions.values() if _is_valid_id(pos.position_id)}
                | {t.position_id for t in self.trade_log if _is_valid_id(t.position_id)}
            )
            self.next_trade_id = self._restore_counter(state, "next_trade_id", trade_ids)
            self.next_position_id = self._restore_counter(state, "next_position_id", position_ids)
            self.last_processed_ts = state.get("last_processed_ts") or {}
            self.risk_runtime = RiskRuntimeState.from_dict(state.get("risk_runtime", {}))
            try:
                st = os.stat(self.storage_path)
                self._last_mtime = st.st_mtime
                self._last_size = st.st_size
            except OSError:
                pass
        except OSError as e:
            # Unreadable is not corrupt: the ledger may be whole, so nothing is
            # written over it before it has been read.
            self._unread = True
            print(f"WARNING: could not read '{self.storage_path}' ({e}). "
                  "It is not written over until it can be read.")
        except (json.JSONDecodeError, TypeError, KeyError, ValueError, AttributeError) as e:
            backup_path = _generate_corrupt_backup_path(self.storage_path)
            try:
                shutil.copy(self.storage_path, backup_path)
            except OSError:
                pass
            print(f"WARNING: could not load '{self.storage_path}' ({e}). "
                  f"Backed up to '{backup_path}' and starting a fresh portfolio.")
            self.portfolio = Portfolio(cash=self.cfg.initial_cash)
            self.trade_log = []
            self.next_trade_id = 1
            self.next_position_id = 1
            self.last_processed_ts = {}
            self.risk_runtime = RiskRuntimeState()

    @staticmethod
    def _restore_counter(state: dict, key: str, existing_ids) -> int:
        if key not in state:
            return (max(existing_ids) + 1) if existing_ids else 1
        value = state[key]
        if not _is_valid_id(value):
            raise ValueError(f"invalid persisted state: '{key}' must be a positive integer")
        minimum = (max(existing_ids) + 1) if existing_ids else 1
        return max(value, minimum)

    def _save(self) -> bool:
        """Write the state to the ledger; False when the file did not take it.

        The state then stays in memory and goes to disk with the next save,
        unless the file is read again because someone else has written it.
        """
        if self.storage_path is None:
            return True
        if self._unread:
            print(f"WARNING: failed to persist trade state to '{self.storage_path}': it could not be read")
            return False
        state = {
            "portfolio": self.portfolio.to_dict(),
            "trade_log": [t.to_dict() for t in self.trade_log],
            "next_trade_id": self.next_trade_id,
            "next_position_id": self.next_position_id,
            "last_processed_ts": self.last_processed_ts,
            "initial_cash": self.cfg.initial_cash,
            "risk_runtime": self.risk_runtime.to_dict(),
        }
        tmp_path = f"{self.storage_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, default=str)
            _replace_when_free(tmp_path, self.storage_path)  # atomic on POSIX & Windows
            try:
                st = os.stat(self.storage_path)
                self._last_mtime = st.st_mtime
                self._last_size = st.st_size
            except OSError:
                pass
        except OSError as e:
            print(f"WARNING: failed to persist trade state to '{self.storage_path}': {e}")
            return False
        return True

    def reset(self) -> None:
        """Wipe the simulated portfolio, risk runtime, and trade history back to a fresh start.

        An existing ledger is copied to an archive next to it first. Raises
        OSError, and resets nothing, when the copy or the new ledger cannot be
        written.
        """
        with self._state_lock():
            self._sync_disk_state_if_modified()
            self._archive_ledger()
            self.portfolio = Portfolio(cash=self.cfg.initial_cash)
            self.trade_log = []
            self.next_trade_id = 1
            self.next_position_id = 1
            self.last_processed_ts = {}
            self.risk_runtime = RiskRuntimeState()
            self.last_entry_attempt = None
            if not self._save():
                self._last_mtime = None  # the file is still the old ledger: read it again
                self._sync_disk_state_if_modified()
                raise OSError(f"could not write the new ledger to '{self.storage_path}'")

    def _archive_ledger(self) -> None:
        """Copy an existing ledger file to ``<name>.<UTC time>.archive.json``."""
        if self.storage_path is None or not os.path.exists(self.storage_path):
            return
        archive_path = _generate_archive_path(self.storage_path, self.utc_now())
        try:
            shutil.copy(self.storage_path, archive_path)
        except OSError:
            # A half-written copy must not pass for an archive.
            with contextlib.suppress(OSError):
                os.remove(archive_path)
            raise

    def mark_processed(self, symbol: str, confirmed_ts: str) -> None:
        """Remember the closed candle *symbol* was decided on, and save.

        Like every other change: under the ledger lock, on the state as the
        file has it now.
        """
        with self._state_lock():
            self._sync_disk_state_if_modified()
            self.last_processed_ts[symbol] = confirmed_ts
            self._save()

    def ensure_daily_risk_baseline(
        self,
        current_prices: Optional[dict[str, float]] = None,
        now: Optional[datetime] = None,
    ) -> Optional[float]:
        """Ensure and return the persisted starting-day equity baseline for the current UTC day."""
        with self._state_lock():
            return self._ensure_daily_risk_baseline_locked(current_prices=current_prices, now=now)

    def _ensure_daily_risk_baseline_locked(
        self,
        current_prices: Optional[dict[str, float]] = None,
        now: Optional[datetime] = None,
    ) -> Optional[float]:
        now_utc = now or self.utc_now()
        current_utc_day = now_utc.strftime("%Y-%m-%d")

        self._sync_disk_state_if_modified()
        if (
            self.risk_runtime.utc_day == current_utc_day
            and self.risk_runtime.starting_day_equity is not None
            and self.risk_runtime.starting_day_equity > 0
        ):
            return self.risk_runtime.starting_day_equity

        # Need to capture baseline for current_utc_day
        if self.portfolio.active_positions:
            prices = current_prices or {}
            for sym in self.portfolio.active_positions:
                p = prices.get(sym)
                if (
                    p is None
                    or isinstance(p, bool)
                    or not isinstance(p, (int, float))
                    or not math.isfinite(p)
                    or p <= 0
                ):
                    return None  # Incomplete valuation, fail closed without recording fake baseline
            total_equity = self.portfolio.total_value(prices)
        else:
            total_equity = self.portfolio.cash

        if (
            isinstance(total_equity, bool)
            or not isinstance(total_equity, (int, float))
            or not math.isfinite(total_equity)
            or total_equity <= 0
        ):
            return None

        self.risk_runtime.utc_day = current_utc_day
        self.risk_runtime.starting_day_equity = float(total_equity)
        self.risk_runtime.baseline_captured_at = now_utc.isoformat()
        self._save()
        return self.risk_runtime.starting_day_equity

    # -- trading ---------------------------------------------------------

    @staticmethod
    def _position_pnl_pct(position_side: str, entry_price: float, current_price: float) -> float:
        """Unrealized PnL percentage for a single position given a current polled price."""
        return calculate_position_pnl_pct(position_side, entry_price, current_price)

    def realized_pnl_today(self, now: Optional[datetime] = None) -> float:
        """Realized PnL (USDT) of positions closed on the current UTC day.

        The daily loss kill switch counts realized losses only.
        """
        with self._state_lock():
            self._sync_disk_state_if_modified()
            return self._realized_pnl_today_locked(now)

    def _realized_pnl_today_locked(self, now: Optional[datetime] = None) -> float:
        day = (now or self.utc_now()).astimezone(timezone.utc).strftime("%Y-%m-%d")
        total = 0.0
        for t in self.trade_log:
            if t.side != "CLOSE" or t.pnl_pct is None or t.entry_price is None:
                continue
            closed_at = _parse_utc_timestamp(t.timestamp)
            if closed_at is None or closed_at.strftime("%Y-%m-%d") != day:
                continue
            total += (float(t.pnl_pct) / 100.0) * float(t.amount) * float(t.entry_price)
        return total

    @staticmethod
    def _closed_candles(df: Optional[pd.DataFrame], pos: PositionRecord):
        """``(closed candles, their UTC open times, entry time)`` for one position.

        The last row of a polled frame is still forming. None when the frame or
        the position's entry time cannot be used.
        """
        if df is None or len(df) < 2 or "atr" not in df.columns:
            return None
        closed = df.iloc[:-1]
        if not isinstance(closed.index, pd.DatetimeIndex):
            return None
        entry_at = _parse_utc_timestamp(pos.entry_time)
        if entry_at is None:
            return None
        index = closed.index
        index = index.tz_localize("UTC") if index.tz is None else index.tz_convert("UTC")
        return closed, index, pd.Timestamp(entry_at)

    def check_closed_candle_stops(
        self,
        data: dict[str, pd.DataFrame],
        atr_multiplier: float,
        timeframe: str,
    ) -> list[TradeRecord]:
        """Check each closed candle once against the stops of the open positions.

        A pair's candles after its last processed one are taken oldest first,
        starting no earlier than the candle in which the position was opened.
        A candle that reached the stop closes the position (see
        ``calculate_candle_stop_fill``). Otherwise the stop is trailed with
        that candle: highest high since the entry - ``atr_multiplier`` x its
        ATR (SHORT: lowest low + ...), and the next one is checked. The moved
        stops, the last processed candles and the exits are saved together.
        Exits are booked in the order of time and dated to the last second of
        their candle. Positions without a dynamic stop are left alone.

        Returns the closed trades.
        """
        candle = pd.Timedelta(timeframe)
        mode = "LIVE" if self.live else "PAPER"
        exits = []  # (candle open time, symbol, price, candle row, note)
        trades: list[TradeRecord] = []
        changed = False
        with self._state_lock():
            self._sync_disk_state_if_modified()
            for symbol, pos in self.portfolio.active_positions.items():
                if pos.stop_loss_price is None:
                    continue
                candles = self._closed_candles(data.get(symbol), pos)
                if candles is None:
                    continue
                closed, index, entry_at = candles
                # Unchecked candles: after the last processed one, and not before the entry's.
                after = entry_at - candle
                last = _parse_utc_timestamp(self.last_processed_ts.get(symbol))
                if last is not None:
                    after = max(after, pd.Timestamp(last))
                new = index > after
                if not new.any():
                    continue
                if index[0] > after + candle:
                    print(f"WARNING: {symbol}: candles before {index[0]:%Y-%m-%d %H:%M} UTC are missing; "
                          "the stop check starts with the oldest one.")

                is_long = pos.position_side == "LONG"
                # Best price since the entry in the candles that were checked before.
                checked = closed.loc[(index > entry_at - candle) & ~new, "high" if is_long else "low"]
                extreme = float(pos.entry_price)
                if not checked.empty:
                    extreme = max(extreme, float(checked.max())) if is_long else min(extreme, float(checked.min()))

                stop = float(pos.stop_loss_price)
                rows = closed[new]
                opened = index[new]
                values = rows[["open", "high", "low", "atr"]].to_numpy(dtype=float)
                for i, (open_price, high, low, atr) in enumerate(values.tolist()):
                    price = calculate_candle_stop_fill(
                        pos.position_side, stop, None if opened[i] <= entry_at else open_price, high, low,
                    )
                    if price is not None:
                        how = "reached" if price == stop else "opened beyond"
                        note = (f"Stop-Loss: closed {timeframe} candle of {opened[i]:%Y-%m-%d %H:%M} UTC "
                                f"{how} the stop {stop:.6g}")
                        exits.append((opened[i], symbol, price, rows.iloc[i], note))
                        break  # the last processed candle stays the one before this one
                    extreme = max(extreme, high) if is_long else min(extreme, low)
                    candidate = calculate_trailing_stop(pos.position_side, extreme, atr, atr_multiplier)
                    if candidate is not None:
                        stop = ratchet_stop(pos.position_side, stop, candidate)
                    self.last_processed_ts[symbol] = rows.index[i].isoformat()

                if stop != pos.stop_loss_price:
                    print(f"[{mode}] Trailing stop {symbol}: {pos.stop_loss_price:.6g} -> {stop:.6g}")
                    pos.stop_loss_price = stop
                changed = True

            for opened_at, symbol, price, row, note in sorted(exits, key=lambda item: item[0]):
                trade = self._close_position_locked(
                    symbol, price, row, note=note, reason="STOP_LOSS",
                    closed_at=(opened_at + candle - pd.Timedelta(seconds=1)).to_pydatetime(),
                )
                if trade is not None:
                    trades.append(trade)
            if changed:
                self._save()
        return trades

    def update_trailing_stops(
        self,
        data: dict[str, pd.DataFrame],
        atr_multiplier: float,
        timeframe: str,
    ) -> dict[str, tuple[float, float]]:
        """Ratchet open positions' dynamic stops to the ATR trailing level.

        LONG: highest high since entry - ``atr_multiplier`` x ATR; SHORT: lowest
        low since entry + ``atr_multiplier`` x ATR. Only CLOSED candles are
        used (the last row of a polled frame is still forming) and ATR is the
        last closed candle's. A stop only ever tightens. Positions without a
        dynamic stop (legacy percentage stops) are left alone.

        Returns ``{symbol: (old_stop, new_stop)}`` for every stop that moved.
        """
        candle = pd.Timedelta(timeframe)
        updates: dict[str, tuple[float, float]] = {}
        with self._state_lock():
            self._sync_disk_state_if_modified()
            for symbol, pos in self.portfolio.active_positions.items():
                if pos.stop_loss_price is None:
                    continue
                candles = self._closed_candles(data.get(symbol), pos)
                if candles is None:
                    continue
                closed, index, entry_at = candles
                # Candles that close after the entry moment: the entry candle onward.
                since_entry = closed[index > entry_at - candle]
                if since_entry.empty:
                    continue

                atr = float(closed["atr"].iloc[-1])
                if pos.position_side == "LONG":
                    extreme = max(float(since_entry["high"].max()), float(pos.entry_price))
                else:
                    extreme = min(float(since_entry["low"].min()), float(pos.entry_price))
                candidate = calculate_trailing_stop(pos.position_side, extreme, atr, atr_multiplier)
                if candidate is None:
                    continue
                new_stop = ratchet_stop(pos.position_side, float(pos.stop_loss_price), candidate)
                if new_stop != pos.stop_loss_price:
                    updates[symbol] = (float(pos.stop_loss_price), new_stop)
                    pos.stop_loss_price = new_stop
            if updates:
                self._save()
        mode = "LIVE" if self.live else "PAPER"
        for symbol, (old, new) in updates.items():
            print(f"[{mode}] Trailing stop {symbol}: {old:.6g} -> {new:.6g}")
        return updates



    def _snapshot_indicators(self, row: pd.Series) -> dict:
        return {
            "rsi": float(row.get("rsi", np.nan)),
            "macd": float(row.get("macd", np.nan)),
            "macd_signal": float(row.get("macd_signal", np.nan)),
            "sma200": float(row.get("sma200", np.nan)),
        }

    def open_position(
        self,
        symbol: str,
        side: str,
        price: float,
        row: pd.Series,
        note: str = "",
        sentiment_score: Optional[float] = None,
        risk_engine: Optional[object] = None,
        starting_day_equity: Optional[float] = None,
        current_prices: Optional[dict[str, float]] = None,
        open_positions_risk: Optional[object] = None,
        net_external_cashflow_today: float = 0.0,
        asset_class: Optional[AssetClass] = None,
        market_data_fresh: bool = True,
    ) -> Optional[TradeRecord]:
        """Open a new LONG or SHORT position for `symbol`.

        If `risk_engine` is provided, sizing and validation are computed
        via deterministic risk controls. If `risk_engine` is None, legacy
        fixed-margin allocation (`cfg.allocation_per_trade`) is used.

        Skips (returns None) if: `side` is invalid, the symbol already has an
        open position (either direction — hedge mode is disabled, so a symbol
        can never be simultaneously long and short), the concurrent-position
        cap is reached, there isn't enough shared cash, or risk controls block.
        """
        if side not in VALID_SIDES:
            raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")
        if price <= 0:
            self.last_entry_attempt = EntryAttemptResult(
                symbol=symbol,
                side=side,
                action=f"OPEN_{side}",
                executed=False,
                reasons=(RiskReason.BLOCK_INVALID_PRICE.value,),
                retryable=False,
            )
            return None

        with self._state_lock():
            self._sync_disk_state_if_modified()
            if self.portfolio.is_holding(symbol):
                self.last_entry_attempt = EntryAttemptResult(
                    symbol=symbol,
                    side=side,
                    action=f"OPEN_{side}",
                    executed=False,
                    reasons=("ALREADY_HOLDING_POSITION",),
                    retryable=False,
                )
                return None  # one position per symbol max, regardless of direction


            if not market_data_fresh:
                self.last_entry_attempt = EntryAttemptResult(
                    symbol=symbol,
                    side=side,
                    action=f"OPEN_{side}",
                    executed=False,
                    reasons=(RiskReason.BLOCK_STALE_MARKET_DATA.value,),
                    retryable=True,
                )
                return None

            if len(self.portfolio.active_positions) >= self.cfg.max_concurrent_positions:
                self.last_entry_attempt = EntryAttemptResult(
                    symbol=symbol,
                    side=side,
                    action=f"OPEN_{side}",
                    executed=False,
                    reasons=("BLOCK_MAX_CONCURRENT_POSITIONS",),
                    retryable=True,
                )
                return None

            stop_loss_price: Optional[float] = None
            take_profit_price: Optional[float] = None
            risk_pct: Optional[float] = None
            risk_decision: Optional[str] = None
            sizing_result = None
            leverage = 1.0

            if risk_engine is not None:
                atr_val = row.get("atr")
                if atr_val is None or (isinstance(atr_val, float) and np.isnan(atr_val)):
                    atr_val = row.get("atr_14")
                atr = (
                    float(atr_val)
                    if atr_val is not None and not (isinstance(atr_val, float) and np.isnan(atr_val))
                    else 0.0
                )

                live_prices = dict(current_prices) if current_prices is not None else {}
                if symbol not in live_prices:
                    live_prices[symbol] = price

                # Authoritative open positions risk mapping without synthetic %2 stops
                if open_positions_risk is not None:
                    active_open_risk = open_positions_risk
                else:
                    missing_stop_data = False
                    constructed_risk = {}
                    for pos_sym, pos in self.portfolio.active_positions.items():
                        if pos.stop_loss_price is None:
                            missing_stop_data = True
                        else:
                            constructed_risk[pos_sym] = OpenPositionRiskInput(
                                symbol=pos.symbol,
                                side=pos.position_side,
                                stop_loss_price=pos.stop_loss_price,
                            )
                    active_open_risk = None if missing_stop_data else constructed_risk

                # Authoritative daily baseline from persisted state
                active_baseline = (
                    starting_day_equity
                    if starting_day_equity is not None
                    else self._ensure_daily_risk_baseline_locked(current_prices=live_prices)
                )

                sizing_result = risk_engine.evaluate_entry(
                    symbol=symbol,
                    side=side,
                    entry_price=price,
                    atr=atr,
                    portfolio=self.portfolio,
                    current_prices=live_prices,
                    open_positions_risk=active_open_risk,
                    starting_day_equity=active_baseline,
                    net_external_cashflow_today=net_external_cashflow_today,
                    asset_class=asset_class,
                    realized_pnl_today=self._realized_pnl_today_locked(),
                )

                if (
                    sizing_result.decision is RiskDecision.BLOCK
                    or sizing_result.decision.value == "BLOCK"
                    or sizing_result.amount <= 0
                    or sizing_result.margin <= 0
                ):
                    is_retry = is_risk_reason_retryable(sizing_result.reasons)
                    self.last_entry_attempt = EntryAttemptResult(
                        symbol=symbol,
                        side=side,
                        action=f"OPEN_{side}",
                        executed=False,
                        risk_result=sizing_result,
                        reasons=sizing_result.reasons,
                        retryable=is_retry,
                    )
                    return None


                margin = sizing_result.margin
                coin_amount = sizing_result.amount
                leverage_for = getattr(risk_engine, "margin_leverage_for", None)
                leverage = float(leverage_for(symbol, asset_class)) if callable(leverage_for) else 1.0
                if sizing_result.stop_levels is not None:
                    stop_loss_price = sizing_result.stop_levels.stop_loss_price
                    take_profit_price = sizing_result.stop_levels.take_profit_price
                risk_pct = sizing_result.risk_pct
                risk_decision = sizing_result.decision.value
            else:
                if self.portfolio.cash < self.cfg.allocation_per_trade:
                    self.last_entry_attempt = EntryAttemptResult(
                        symbol=symbol,
                        side=side,
                        action=f"OPEN_{side}",
                        executed=False,
                        reasons=("BLOCK_INSUFFICIENT_CASH",),
                        retryable=True,
                    )
                    return None
                margin = self.cfg.allocation_per_trade
                coin_amount = margin / price

            ind = self._snapshot_indicators(row)
            position_id = self.next_position_id
            self.next_position_id += 1
            now_iso = self.utc_now().isoformat()

            self.portfolio.cash -= margin
            self.portfolio.active_positions[symbol] = PositionRecord(
                symbol=symbol,
                position_side=side,
                amount=coin_amount,
                entry_price=price,
                margin=margin,
                position_id=position_id,
                entry_time=now_iso,
                entry_rsi=ind["rsi"],
                entry_macd=ind["macd"],
                entry_sma200=ind["sma200"],
                entry_sentiment_score=sentiment_score,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
                risk_pct=risk_pct,
                risk_decision=risk_decision,
                leverage=leverage,
            )

            trade = TradeRecord(
                id=self.next_trade_id,
                position_id=position_id,
                side="OPEN",
                position_side=side,
                reason="SIGNAL",
                symbol=symbol,
                price=price,
                amount=coin_amount,
                cash_after=self.portfolio.cash,
                timestamp=now_iso,
                note=note,
                sentiment_score=sentiment_score,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
                risk_pct=risk_pct,
                risk_decision=risk_decision,
                **ind,
            )
            self.trade_log.append(trade)
            self.next_trade_id += 1
            self.last_entry_attempt = EntryAttemptResult(
                symbol=symbol,
                side=side,
                action=f"OPEN_{side}",
                executed=True,
                trade=trade,
                risk_result=sizing_result,
                reasons=sizing_result.reasons if sizing_result else ("OK",),
                retryable=False,
            )
            self._log_console(trade)
            self._save()
            return trade

    def close_position(self, symbol: str, price: float, row: pd.Series, note: str = "",
                        reason: str = "SIGNAL", sentiment_score: Optional[float] = None,
                        closed_at: Optional[datetime] = None) -> Optional[TradeRecord]:
        """Close `symbol`'s open position (LONG or SHORT) and return its
        margin plus/minus realized PnL to the shared cash pool.

        Realized PnL is floored so that returned proceeds never go negative —
        this simulator does not model a liquidation engine, so a position can
        lose at most the margin that was allocated to it.

        ``closed_at`` dates the exit; by default it is the executor's time.
        """
        with self._state_lock():
            self._sync_disk_state_if_modified()
            trade = self._close_position_locked(
                symbol, price, row, note=note, reason=reason,
                sentiment_score=sentiment_score, closed_at=closed_at,
            )
            if trade is not None:
                self._save()
            return trade

    def _close_position_locked(self, symbol: str, price: float, row: pd.Series, note: str = "",
                               reason: str = "SIGNAL", sentiment_score: Optional[float] = None,
                               closed_at: Optional[datetime] = None) -> Optional[TradeRecord]:
        """``close_position`` without the lock and the save, both the caller's."""
        position = self.portfolio.active_positions.get(symbol)
        if position is None or price <= 0:
            return None

        pnl_pct, proceeds = calculate_close_proceeds(
            position.position_side, position.entry_price, price, position.amount, position.margin,
            leverage=position.leverage,
        )
        ind = self._snapshot_indicators(row)

        self.portfolio.cash += proceeds
        del self.portfolio.active_positions[symbol]

        trade = TradeRecord(
            id=self.next_trade_id,
            position_id=position.position_id,
            side="CLOSE",
            position_side=position.position_side,
            reason=reason,
            symbol=symbol,
            price=price,
            amount=position.amount,
            cash_after=self.portfolio.cash,
            timestamp=(closed_at or self.utc_now()).isoformat(),
            entry_price=position.entry_price,
            pnl_pct=pnl_pct,
            sentiment_score=sentiment_score,
            note=note,
            stop_loss_price=position.stop_loss_price,
            take_profit_price=position.take_profit_price,
            risk_pct=position.risk_pct,
            risk_decision=position.risk_decision,
            **ind,
        )
        self.trade_log.append(trade)
        self.next_trade_id += 1
        self._log_console(trade)
        return trade

    def check_stop_loss_take_profit(self, symbol: str, current_price: float, row: pd.Series) -> Optional[TradeRecord]:
        """Independently monitor ONE symbol's open position (LONG or SHORT)
        against dynamic SL/TP price levels (or fallback percentage), using the
        latest polled price.
        """
        position = self.portfolio.active_positions.get(symbol)
        if position is None:
            return None

        trigger = check_position_stop_trigger(position, current_price, self.cfg)
        if trigger is not None:
            reason, note, pnl_pct, _ = trigger
            return self.close_position(
                symbol, current_price, row,
                note=note,
                reason=reason,
            )
        return None



    def _log_console(self, trade: TradeRecord) -> None:
        mode = "LIVE" if self.live else "PAPER"
        extra = f" | PnL: {trade.pnl_pct:+.2f}%" if trade.pnl_pct is not None else ""
        sent = f" | Sentiment: {trade.sentiment_score:+.2f}" if trade.sentiment_score is not None else ""
        print(f"[{mode}] {trade.timestamp} {trade.side} {trade.position_side} ({trade.reason}) {trade.symbol} "
              f"@ {trade.price:.2f} amount={trade.amount:.6f}{extra}{sent} — {trade.note}")
