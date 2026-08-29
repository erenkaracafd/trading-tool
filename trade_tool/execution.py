"""Trade Tool — trade execution (paper trading now, live-ready structure for later)."""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from typing import Optional

from trade_tool.config import STORAGE_PATH, VALID_SIDES, StrategyConfig
from trade_tool.models import Portfolio, PositionRecord, TradeRecord

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Trade execution (paper trading now, live-ready structure for later)
# ---------------------------------------------------------------------------

def _is_valid_id(value) -> bool:
    """A persisted trade/position ID counts for collision detection only when
    it is a genuine positive integer. bools (an int subclass) and NaN-like
    floats are excluded so malformed record IDs can neither create a false
    collision nor mask a real one."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _generate_corrupt_backup_path(storage_path: str) -> str:
    """Generate a collision-free backup path with microsecond precision.

    Uses aware-UTC timestamp with microseconds. If a file with that name
    already exists, appends an incrementing counter suffix to guarantee that
    multiple corrupt-load events in the same microsecond never overwrite
    prior backups.
    """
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

    def __init__(self, cfg: StrategyConfig, storage_path: str = STORAGE_PATH, live: bool = False):
        self.cfg = cfg
        self.storage_path = storage_path
        self.live = live

        self.portfolio = Portfolio(cash=cfg.initial_cash)
        self.trade_log: list[TradeRecord] = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts: dict[str, Optional[str]] = {}

        self._load()

    # -- persistence ---------------------------------------------------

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
            # Fail-closed shape validation: the persisted state must be a JSON
            # object before any .get(). A list, string, number, boolean or null
            # top level is classified as corrupt/incompatible and enters the
            # backup-and-fresh-start path below.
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
            # Collision-free counter restoration: existing record IDs are never
            # renumbered, but the next counters must stay strictly ahead of
            # every valid ID observed in the loaded records.
            trade_ids = {t.id for t in self.trade_log if _is_valid_id(t.id)}
            position_ids = (
                {pos.position_id for pos in active_positions.values() if _is_valid_id(pos.position_id)}
                | {t.position_id for t in self.trade_log if _is_valid_id(t.position_id)}
            )
            self.next_trade_id = self._restore_counter(state, "next_trade_id", trade_ids)
            self.next_position_id = self._restore_counter(state, "next_position_id", position_ids)
            # D9 simplification: None (missing key) or empty dict defaults cleanly to {}
            self.last_processed_ts = state.get("last_processed_ts") or {}
        except (json.JSONDecodeError, TypeError, KeyError, OSError, ValueError, AttributeError) as e:
            # Corrupt or incompatible file: back it up and start fresh rather than crash.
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

    @staticmethod
    def _restore_counter(state: dict, key: str, existing_ids) -> int:
        """Fail-closed, collision-free restoration of a persisted ID counter.

        - Counter absent (legacy state): infer max(existing) + 1, or 1 when
          no IDs exist.
        - Counter invalid (bool, non-integer, non-positive, NaN-like): raise
          ValueError — the state is incompatible and must fail closed through
          the backup-and-fresh-start path, never be silently coerced.
        - Counter valid but stale/too small: advance it deterministically to
          max(existing) + 1 so no existing ID can ever be reused.
        - Counter valid and already above the observed maximum: preserved.
        """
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
        }
        tmp_path = f"{self.storage_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, default=str)
            os.replace(tmp_path, self.storage_path)  # atomic on POSIX & Windows
        except OSError as e:
            print(f"WARNING: failed to persist trade state to '{self.storage_path}': {e}")

    def reset(self) -> None:
        """Wipe the simulated portfolio and trade history back to a fresh start."""
        self.portfolio = Portfolio(cash=self.cfg.initial_cash)
        self.trade_log = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts = {}
        self._save()

    # -- trading ---------------------------------------------------------

    def _snapshot_indicators(self, row: pd.Series) -> dict:
        return {
            "rsi": float(row.get("rsi", np.nan)),
            "macd": float(row.get("macd", np.nan)),
            "macd_signal": float(row.get("macd_signal", np.nan)),
            "sma200": float(row.get("sma200", np.nan)),
        }

    @staticmethod
    def _position_pnl_pct(side: str, entry_price: float, current_price: float) -> float:
        """Direction-aware PnL %, per spec:
          LONG:  ((current - entry) / entry) * 100
          SHORT: ((entry - current) / entry) * 100
        """
        if side == "LONG":
            return ((current_price - entry_price) / entry_price) * 100.0
        if side == "SHORT":
            return ((entry_price - current_price) / entry_price) * 100.0
        raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")

    def open_position(self, symbol: str, side: str, price: float, row: pd.Series,
                       note: str = "", sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
        """Open a new fixed-margin LONG or SHORT position for `symbol`.

        Skips (returns None) if: `side` is invalid, the symbol already has an
        open position (either direction — hedge mode is disabled, so a symbol
        can never be simultaneously long and short), the concurrent-position
        cap is reached, or there isn't enough shared cash for the fixed
        margin allocation.
        """
        if side not in VALID_SIDES:
            raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")
        if self.portfolio.is_holding(symbol):
            return None  # one position per symbol max, regardless of direction
        if len(self.portfolio.active_positions) >= self.cfg.max_concurrent_positions:
            return None
        if self.portfolio.cash < self.cfg.allocation_per_trade or price <= 0:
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
            **ind,
        )
        self.trade_log.append(trade)
        self.next_trade_id += 1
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
        position = self.portfolio.active_positions.get(symbol)
        if position is None or price <= 0:
            return None

        pnl_pct = self._position_pnl_pct(position.position_side, position.entry_price, price)
        proceeds = max(position.margin * (1 + pnl_pct / 100.0), 0.0)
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
            **ind,
        )
        self.trade_log.append(trade)
        self.next_trade_id += 1
        self._log_console(trade)
        self._save()
        return trade

    def check_stop_loss_take_profit(self, symbol: str, current_price: float, row: pd.Series) -> Optional[TradeRecord]:
        """Independently monitor ONE symbol's open position (LONG or SHORT)
        against SL/TP, using the latest polled price.

        For a LONG:  loss when price falls, so SL triggers on a price drop and
                      TP triggers on a price rise (relative to entry).
        For a SHORT: loss when price rises, so SL triggers on a price rise and
                      TP triggers on a price drop (relative to entry) — this
                      falls directly out of using the same direction-aware
                      `_position_pnl_pct` for both sides.

        Sentiment is intentionally NOT consulted here: it is only a filter on
        new entries, never an override of an active risk-management exit.

        Note: this intentionally uses the LIVE (possibly still-forming) price,
        not the closed-candle price, because risk-management exits should react
        as fast as the data feed allows — unlike new entries/exits from the
        strategy signals, which must wait for candle confirmation.
        """
        position = self.portfolio.active_positions.get(symbol)
        if position is None:
            return None

        pnl_pct = self._position_pnl_pct(position.position_side, position.entry_price, current_price)

        if pnl_pct <= -abs(self.cfg.stop_loss_pct):
            return self.close_position(symbol, current_price, row,
                                        note=f"Auto Stop-Loss triggered at {pnl_pct:.2f}%", reason="STOP_LOSS")
        if pnl_pct >= abs(self.cfg.take_profit_pct):
            return self.close_position(symbol, current_price, row,
                                        note=f"Auto Take-Profit triggered at {pnl_pct:.2f}%", reason="TAKE_PROFIT")
        return None

    def _log_console(self, trade: TradeRecord) -> None:
        mode = "LIVE" if self.live else "PAPER"
        extra = f" | PnL: {trade.pnl_pct:+.2f}%" if trade.pnl_pct is not None else ""
        sent = f" | Sentiment: {trade.sentiment_score:+.2f}" if trade.sentiment_score is not None else ""
        print(f"[{mode}] {trade.timestamp} {trade.side} {trade.position_side} ({trade.reason}) {trade.symbol} "
              f"@ {trade.price:.2f} amount={trade.amount:.6f}{extra}{sent} — {trade.note}")
