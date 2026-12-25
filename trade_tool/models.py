"""Trade Tool — passive data models.

TradeRecord, PositionRecord, and Portfolio are pure data structures with
serialisation helpers. They contain no trading logic, no execution logic,
and no persistence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from typing import Optional


@dataclass
class TradeRecord:
    id: int
    position_id: int
    side: str            # "OPEN" or "CLOSE" (the order action)
    position_side: str    # "LONG" or "SHORT" (the position direction)
    reason: str            # "SIGNAL", "STOP_LOSS", "TAKE_PROFIT"
    symbol: str
    price: float
    amount: float           # coin/contract quantity transacted
    cash_after: float        # shared cash balance after this trade
    timestamp: str             # ISO 8601 UTC
    rsi: float
    macd: float
    macd_signal: float
    sma200: float
    entry_price: Optional[float] = None   # only populated on CLOSE trades
    pnl_pct: Optional[float] = None       # only populated on CLOSE trades
    sentiment_score: Optional[float] = None  # combined sentiment at time of trade, if available
    note: str = ""
    stop_loss_price: Optional[float] = None  # dynamic stop loss price set at entry
    take_profit_price: Optional[float] = None  # dynamic take profit price set at entry
    risk_pct: Optional[float] = None  # portfolio risk percentage risked on trade
    risk_decision: Optional[str] = None  # ALLOW, REDUCE

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TradeRecord":
        """Tolerant loader — accepts records from earlier versions of this
        tool, where `side` was "BUY"/"SELL", `position_side` did not exist
        (implicitly always "LONG"), and `sentiment_score` did not exist."""
        side = d.get("side", "OPEN")
        if side == "BUY":
            side = "OPEN"
        elif side == "SELL":
            side = "CLOSE"
        return cls(
            id=d["id"],
            position_id=d["position_id"],
            side=side,
            position_side=d.get("position_side", "LONG"),
            reason=d.get("reason", "SIGNAL"),
            symbol=d["symbol"],
            price=d["price"],
            amount=d["amount"],
            cash_after=d.get("cash_after", 0.0),
            timestamp=d.get("timestamp", ""),
            rsi=d.get("rsi", 50.0),
            macd=d.get("macd", 0.0),
            macd_signal=d.get("macd_signal", 0.0),
            sma200=d.get("sma200", d.get("price", 0.0)),
            entry_price=d.get("entry_price"),
            pnl_pct=d.get("pnl_pct"),
            sentiment_score=d.get("sentiment_score"),
            note=d.get("note", ""),
            stop_loss_price=d.get("stop_loss_price"),
            take_profit_price=d.get("take_profit_price"),
            risk_pct=d.get("risk_pct"),
            risk_decision=d.get("risk_decision"),
        )


@dataclass
class PositionRecord:
    """One currently-open position (LONG or SHORT) for a single symbol."""
    symbol: str
    position_side: str   # "LONG" or "SHORT"
    amount: float
    entry_price: float
    margin: float          # USDT committed to this position at entry
    position_id: int
    entry_time: str
    entry_rsi: float
    entry_macd: float
    entry_sma200: float
    entry_sentiment_score: Optional[float] = None  # combined sentiment at entry, if available
    stop_loss_price: Optional[float] = None  # dynamic stop loss price set at entry
    take_profit_price: Optional[float] = None  # dynamic take profit price set at entry
    risk_pct: Optional[float] = None  # portfolio risk percentage risked on trade
    risk_decision: Optional[str] = None  # ALLOW, REDUCE
    # Notional / margin. PnL accrues on the notional (margin * leverage);
    # 1.0 for positions opened without margin leverage.
    leverage: float = 1.0

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["leverage"] == 1.0:
            # Unleveraged records keep exactly the shape of earlier versions.
            del d["leverage"]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "PositionRecord":
        """Tolerant loader — accepts records from earlier versions of this
        tool, where `position_side`, `margin`, `entry_sentiment_score` and
        `leverage` did not exist."""
        amount = d.get("amount", 0.0)
        entry_price = d.get("entry_price", 0.0)
        margin = d.get("margin")
        if margin is None:
            # Legacy records predate explicit margin tracking; reconstruct it
            # from amount * entry_price (their all-cash-in sizing was
            # mathematically equivalent to a margin equal to that product).
            margin = amount * entry_price
        leverage = d.get("leverage", 1.0)
        if (
            isinstance(leverage, bool)
            or not isinstance(leverage, (int, float))
            or not math.isfinite(leverage)
            or leverage <= 0
        ):
            raise ValueError(f"position leverage must be a positive finite number, got {leverage!r}")
        return cls(
            symbol=d["symbol"],
            position_side=d.get("position_side", "LONG"),
            amount=amount,
            entry_price=entry_price,
            margin=margin,
            position_id=d.get("position_id", 0),
            entry_time=d.get("entry_time", ""),
            entry_rsi=d.get("entry_rsi", 50.0),
            entry_macd=d.get("entry_macd", 0.0),
            entry_sma200=d.get("entry_sma200", entry_price),
            entry_sentiment_score=d.get("entry_sentiment_score"),
            stop_loss_price=d.get("stop_loss_price"),
            take_profit_price=d.get("take_profit_price"),
            risk_pct=d.get("risk_pct"),
            risk_decision=d.get("risk_decision"),
            leverage=float(leverage),
        )


@dataclass
class Portfolio:
    cash: float
    active_positions: dict[str, PositionRecord] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "cash": self.cash,
            "active_positions": {sym: pos.to_dict() for sym, pos in self.active_positions.items()},
        }

    def is_holding(self, symbol: str) -> bool:
        return symbol in self.active_positions

    def side_of(self, symbol: str) -> Optional[str]:
        pos = self.active_positions.get(symbol)
        return pos.position_side if pos else None

    def positions_market_value(self, live_prices: dict[str, float]) -> float:
        """Mark-to-market value of all open positions' margin, including
        unrealized PnL, in USDT. This is what would be returned to cash if
        every position were closed right now at `live_prices`. PnL accrues on
        the notional (margin * leverage)."""
        total = 0.0
        for sym, pos in self.active_positions.items():
            price = live_prices.get(sym, pos.entry_price)
            if pos.position_side == "LONG":
                pnl_pct = ((price - pos.entry_price) / pos.entry_price) * 100.0
            else:
                pnl_pct = ((pos.entry_price - price) / pos.entry_price) * 100.0
            equity = max(pos.margin * (1 + getattr(pos, "leverage", 1.0) * pnl_pct / 100.0), 0.0)
            total += equity
        return total

    def total_value(self, live_prices: dict[str, float]) -> float:
        return self.cash + self.positions_market_value(live_prices)


@dataclass(frozen=True)
class EntryAttemptResult:
    """Explicit outcome of an entry attempt (success or risk/capacity block)."""
    symbol: str
    side: str
    action: str
    executed: bool
    trade: Optional[TradeRecord] = None
    risk_result: Optional[object] = None
    retryable: bool = False
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        from trade_tool.decision.models import is_decision_attempt_retryable

        active_reasons = self.reasons or ()
        if hasattr(self.risk_result, "reasons") and not active_reasons:
            active_reasons = tuple(getattr(self.risk_result, "reasons", ()) or ())
        if active_reasons and not self.reasons:
            object.__setattr__(self, "reasons", active_reasons)

        derived_retryable = (
            False if self.executed else is_decision_attempt_retryable(active_reasons)
        )
        object.__setattr__(self, "retryable", derived_retryable)





@dataclass
class RiskRuntimeState:
    """Persisted daily risk runtime baseline for daily-loss kill switch and accounting."""
    utc_day: Optional[str] = None
    starting_day_equity: Optional[float] = None
    baseline_captured_at: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "utc_day": self.utc_day,
            "starting_day_equity": self.starting_day_equity,
            "baseline_captured_at": self.baseline_captured_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> RiskRuntimeState:
        if not isinstance(d, dict):
            return cls()
        utc_day = d.get("utc_day")
        if utc_day is not None and not isinstance(utc_day, str):
            utc_day = None
        starting_day_equity = d.get("starting_day_equity")
        if starting_day_equity is not None:
            if (
                isinstance(starting_day_equity, bool)
                or not isinstance(starting_day_equity, (int, float))
                or not math.isfinite(starting_day_equity)
                or starting_day_equity <= 0
            ):
                starting_day_equity = None
            else:
                starting_day_equity = float(starting_day_equity)
        baseline_captured_at = d.get("baseline_captured_at")
        if baseline_captured_at is not None and not isinstance(baseline_captured_at, str):
            baseline_captured_at = None
        return cls(
            utc_day=utc_day,
            starting_day_equity=starting_day_equity,
            baseline_captured_at=baseline_captured_at,
        )
