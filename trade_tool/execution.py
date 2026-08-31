"""Trade Tool — trade execution (paper trading now, live-ready structure for later)."""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Optional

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

_process_locks: dict[str, threading.Lock] = {}
_process_locks_guard = threading.Lock()


def _get_process_lock(path: str) -> threading.Lock:
    norm = os.path.abspath(path)
    with _process_locks_guard:
        if norm not in _process_locks:
            _process_locks[norm] = threading.Lock()
        return _process_locks[norm]


class FileLock:
    """Cross-platform advisory file lock using msvcrt (Windows) and fcntl (POSIX)."""

    def __init__(self, lock_path: str, timeout: float = 10.0, poll_interval: float = 0.02):
        self.lock_path = lock_path
        self.timeout = timeout
        self.poll_interval = poll_interval
        self._thread_lock = _get_process_lock(lock_path)
        self._fd: Optional[int] = None

    def __enter__(self):
        self._thread_lock.acquire()
        start_time = time.time()
        parent_dir = os.path.dirname(self.lock_path)
        if parent_dir and not os.path.exists(parent_dir):
            try:
                os.makedirs(parent_dir, exist_ok=True)
            except OSError:
                pass

        try:
            self._fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR)
        except OSError:
            # Best effort fallback
            return self

        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except (OSError, IOError):
                if time.time() - start_time >= self.timeout:
                    try:
                        os.close(self._fd)
                    except OSError:
                        pass
                    self._fd = None
                    self._thread_lock.release()
                    raise TimeoutError(f"could not acquire file lock on '{self.lock_path}' within {self.timeout}s")
                time.sleep(self.poll_interval)

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    except (OSError, IOError):
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                    except (OSError, IOError):
                        pass
            finally:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
        self._thread_lock.release()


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


def calculate_position_pnl_pct(position_side: str, entry_price: float, current_price: float) -> float:

    """Pure calculation of position PnL percentage given entry and current price."""
    if entry_price <= 0:
        return 0.0
    if position_side == "LONG":
        return ((current_price - entry_price) / entry_price) * 100.0
    elif position_side == "SHORT":
        return ((entry_price - current_price) / entry_price) * 100.0
    raise ValueError(f"Unknown position side: {position_side!r}. Must be one of {VALID_SIDES}.")


def calculate_close_proceeds(
    position_side: str,
    entry_price: float,
    current_price: float,
    amount: float,
    margin: float,
) -> tuple[float, float]:
    """Pure calculation of closed position PnL % and returned cash proceeds.

    Proceeds are floored at 0.0 (maximum loss is allocated margin).
    Returns (pnl_pct, proceeds).
    """
    pnl_pct = calculate_position_pnl_pct(position_side, entry_price, current_price)
    proceeds = max(margin * (1.0 + pnl_pct / 100.0), 0.0)
    return pnl_pct, proceeds


def check_position_stop_trigger(
    position: PositionRecord,
    current_price: float,
    cfg: Optional[StrategyConfig] = None,
) -> Optional[tuple[str, str, float, Optional[float]]]:
    """Pure evaluation of dynamic stop loss / take profit and legacy percentage fallback.

    Returns (reason, note, pnl_pct, target_price) if triggered, else None.
    reason is either 'STOP_LOSS' or 'TAKE_PROFIT'.
    """
    if current_price <= 0 or position.entry_price <= 0:
        return None

    pnl_pct = calculate_position_pnl_pct(position.position_side, position.entry_price, current_price)

    # 1. Dynamic ATR price levels are authoritative when recorded on position
    if position.stop_loss_price is not None:
        if position.position_side == "LONG" and current_price <= position.stop_loss_price:
            return (
                "STOP_LOSS",
                f"Dynamic Stop-Loss triggered at price {current_price:.2f} (SL: {position.stop_loss_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.stop_loss_price,
            )
        elif position.position_side == "SHORT" and current_price >= position.stop_loss_price:
            return (
                "STOP_LOSS",
                f"Dynamic Stop-Loss triggered at price {current_price:.2f} (SL: {position.stop_loss_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.stop_loss_price,
            )

    if position.take_profit_price is not None:
        if position.position_side == "LONG" and current_price >= position.take_profit_price:
            return (
                "TAKE_PROFIT",
                f"Dynamic Take-Profit triggered at price {current_price:.2f} (TP: {position.take_profit_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.take_profit_price,
            )
        elif position.position_side == "SHORT" and current_price <= position.take_profit_price:
            return (
                "TAKE_PROFIT",
                f"Dynamic Take-Profit triggered at price {current_price:.2f} (TP: {position.take_profit_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.take_profit_price,
            )

    # 2. Percentage-based stop/take-profit applies only when dynamic targets are absent (legacy positions)
    if cfg is not None:
        if position.stop_loss_price is None and cfg.stop_loss_pct is not None:
            if pnl_pct <= -abs(cfg.stop_loss_pct):
                return (
                    "STOP_LOSS",
                    f"Auto Stop-Loss triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )
        if position.take_profit_price is None and cfg.take_profit_pct is not None:
            if pnl_pct >= abs(cfg.take_profit_pct):
                return (
                    "TAKE_PROFIT",
                    f"Auto Take-Profit triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )

    return None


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
    """

    last_entry_attempt: Optional[EntryAttemptResult] = None
    risk_runtime: RiskRuntimeState

    def __init__(self, cfg: StrategyConfig, storage_path: str = STORAGE_PATH, live: bool = False):
        self.cfg = cfg
        self.storage_path = storage_path
        self.live = live

        self.portfolio = Portfolio(cash=cfg.initial_cash)
        self.trade_log: list[TradeRecord] = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts: dict[str, Optional[str]] = {}
        self.risk_runtime = RiskRuntimeState()
        self.last_entry_attempt = None
        self.last_decision_plan: Optional[object] = None


        self._last_mtime: Optional[float] = None
        self._last_size: Optional[int] = None

        self._load()

    @property
    def lock_path(self) -> str:
        return f"{self.storage_path}.lock"

    # -- persistence ---------------------------------------------------

    def _sync_disk_state_if_modified(self) -> None:
        """Reload persisted state if an external writer updated the file."""
        if not os.path.exists(self.storage_path):
            return
        try:
            st = os.stat(self.storage_path)
            if (st.st_mtime, st.st_size) != (self._last_mtime, self._last_size):
                self._load()
        except OSError:
            pass

    def _load(self) -> None:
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
        except (json.JSONDecodeError, TypeError, KeyError, OSError, ValueError, AttributeError) as e:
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

    def _save(self) -> None:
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
            os.replace(tmp_path, self.storage_path)  # atomic on POSIX & Windows
            try:
                st = os.stat(self.storage_path)
                self._last_mtime = st.st_mtime
                self._last_size = st.st_size
            except OSError:
                pass
        except OSError as e:
            print(f"WARNING: failed to persist trade state to '{self.storage_path}': {e}")

    def reset(self) -> None:
        """Wipe the simulated portfolio, risk runtime, and trade history back to a fresh start."""
        with FileLock(self.lock_path):
            self.portfolio = Portfolio(cash=self.cfg.initial_cash)
            self.trade_log = []
            self.next_trade_id = 1
            self.next_position_id = 1
            self.last_processed_ts = {}
            self.risk_runtime = RiskRuntimeState()
            self.last_entry_attempt = None
            self._save()

    def ensure_daily_risk_baseline(
        self,
        current_prices: Optional[dict[str, float]] = None,
        now: Optional[datetime] = None,
    ) -> Optional[float]:
        """Ensure and return the persisted starting-day equity baseline for the current UTC day."""
        with FileLock(self.lock_path):
            return self._ensure_daily_risk_baseline_locked(current_prices=current_prices, now=now)

    def _ensure_daily_risk_baseline_locked(
        self,
        current_prices: Optional[dict[str, float]] = None,
        now: Optional[datetime] = None,
    ) -> Optional[float]:
        now_utc = now or datetime.now(timezone.utc)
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
            return None

        with FileLock(self.lock_path):
            self._sync_disk_state_if_modified()
            if self.portfolio.is_holding(symbol):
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
            now_iso = datetime.now(timezone.utc).isoformat()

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
                        reason: str = "SIGNAL", sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
        """Close `symbol`'s open position (LONG or SHORT) and return its
        margin plus/minus realized PnL to the shared cash pool.

        Realized PnL is floored so that returned proceeds never go negative —
        this simulator does not model a liquidation engine, so a position can
        lose at most the margin that was allocated to it.
        """
        if price <= 0:
            return None

        with FileLock(self.lock_path):
            self._sync_disk_state_if_modified()
            position = self.portfolio.active_positions.get(symbol)
            if position is None:
                return None

            pnl_pct, proceeds = calculate_close_proceeds(
                position.position_side, position.entry_price, price, position.amount, position.margin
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
                timestamp=datetime.now(timezone.utc).isoformat(),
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
            self._save()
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
