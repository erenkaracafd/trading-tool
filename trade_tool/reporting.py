"""Trade reports — scoped position pairing, post-mortem analysis, and export
formatting.

All functions are pure: they accept data and return reports. No side effects
on portfolio state, persistence, or network.

Report scopes (Phase 2B4, issue #49): ``ReportScope.SESSION``, ``UTC_DAY``,
``DATE_RANGE``, and ``FULL_HISTORY``. Bounded windows are half-open
``[start, end)`` in timezone-aware UTC; every persisted trade timestamp is
normalized to aware UTC before comparison, and naive or malformed timestamps
fail closed with ``ValueError`` — a timezone is never guessed.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import pandas as pd

from trade_tool.config import StrategyConfig, sentiment_label
from trade_tool.models import Portfolio, TradeRecord


class ReportScope(enum.Enum):
    """Explicit, immutable report scopes (Phase 2B4, issue #49).

    * ``SESSION`` — window ``[session_start, as_of)``; both boundaries are
      required and timezone-aware. The session start is never inferred from
      the oldest persisted trade.
    * ``UTC_DAY`` — one UTC calendar day, 00:00 inclusive to the next 00:00
      exclusive.
    * ``DATE_RANGE`` — explicit aware ``[start, end)`` instants.
    * ``FULL_HISTORY`` — no window; all persisted trades.
    """

    SESSION = "session"
    UTC_DAY = "utc_day"
    DATE_RANGE = "date_range"
    FULL_HISTORY = "full_history"


# ---------------------------------------------------------------------------
# Time normalization and window helpers
# ---------------------------------------------------------------------------

def _require_aware_utc(value, name: str) -> datetime:
    """Validate a boundary instant: aware datetime only, normalized to UTC."""
    if not isinstance(value, datetime):
        raise ValueError(
            f"{name} must be a timezone-aware datetime, got {type(value).__name__}"
        )
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            f"{name} must be timezone-aware (naive datetimes are ambiguous): {value!r}"
        )
    return value.astimezone(timezone.utc)


def _require_window(start, end) -> tuple[datetime, datetime]:
    """Validate a half-open ``[start, end)`` window; both boundaries aware."""
    start_utc = _require_aware_utc(start, "start")
    end_utc = _require_aware_utc(end, "end")
    if start_utc >= end_utc:
        raise ValueError(
            "report window must be half-open with start < end; "
            f"got start={start_utc.isoformat()}, end={end_utc.isoformat()}"
        )
    return start_utc, end_utc


def utc_day_window(day) -> tuple[datetime, datetime]:
    """Resolve one UTC calendar day to its half-open window.

    Accepts a ``datetime.date`` or a timezone-aware ``datetime`` (its UTC
    calendar date is used). A naive datetime raises ``ValueError`` — a UTC
    day is never guessed from a naive local datetime.
    """
    if isinstance(day, datetime):
        day_date = _require_aware_utc(day, "day").date()
    elif isinstance(day, date):
        day_date = day
    else:
        raise ValueError(
            f"day must be a date or timezone-aware datetime, got {type(day).__name__}"
        )
    start = datetime.combine(day_date, time.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _normalize_trade_timestamp(value) -> datetime:
    """Normalize a persisted trade timestamp to timezone-aware UTC.

    Persisted timestamps are ISO-8601 instants. Naive datetimes, malformed
    strings, and non-timestamp values fail closed with ``ValueError`` — no
    timezone is ever guessed.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                f"trade timestamp must be timezone-aware, got naive {value!r}"
            )
        return value.astimezone(timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"malformed trade timestamp {value!r}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(
                f"trade timestamp must be timezone-aware, got naive {value!r}"
            )
        return parsed.astimezone(timezone.utc)
    raise ValueError(
        f"trade timestamp must be an ISO-8601 string or datetime, got {type(value).__name__}"
    )


# ---------------------------------------------------------------------------
# Position pairing
# ---------------------------------------------------------------------------

def _pair_trades_by_position(trade_log: list[TradeRecord]) -> list[dict]:
    """Group OPEN/CLOSE trades into closed (and possibly open) positions.

    `position_id` is unique across ALL symbols and BOTH directions, so this
    pairing is correct even when multiple different assets — some long, some
    short — are open at once.
    """
    positions: dict[int, dict] = {}
    for t in trade_log:
        pos = positions.setdefault(t.position_id, {"open": None, "close": None})
        if t.side == "OPEN":
            pos["open"] = t
        else:
            pos["close"] = t
    return [positions[k] for k in sorted(positions.keys())]


# ---------------------------------------------------------------------------
# Per-position post-mortem
# ---------------------------------------------------------------------------

def _postmortem_for_position(pos: dict, symbol_df: Optional[pd.DataFrame], cfg: StrategyConfig) -> dict:
    open_t: Optional[TradeRecord] = pos.get("open")
    close_t: Optional[TradeRecord] = pos.get("close")

    if open_t is None:
        return {}  # malformed, shouldn't happen

    side = open_t.position_side
    sentiment_note = ""
    if open_t.sentiment_score is not None:
        sentiment_note = f" Entry sentiment score was {open_t.sentiment_score:+.2f} ({sentiment_label(open_t.sentiment_score, cfg.sentiment_reject_threshold).lower()})."

    if close_t is None:
        # Still open
        return {
            "position_id": open_t.position_id,
            "symbol": open_t.symbol,
            "side": side,
            "entry_time": open_t.timestamp,
            "exit_time": None,
            "entry_price": open_t.price,
            "exit_price": None,
            "pnl_pct": None,
            "reason": "OPEN",
            "analysis": (
                f"Position still open ({side} {open_t.symbol} entered at ${open_t.price:,.2f}, "
                f"RSI {open_t.rsi:.1f}).{sentiment_note} No post-mortem yet — will be evaluated once "
                f"closed by SELL/SIGNAL, Stop-Loss, or Take-Profit."
            ),
        }

    pnl = close_t.pnl_pct or 0.0
    analysis_parts: list[str] = []
    direction_word = "rose" if side == "LONG" else "fell"
    adverse_word = "fell" if side == "LONG" else "rose"

    if close_t.reason == "STOP_LOSS":
        analysis_parts.append(f"Hit Stop-Loss on {side} {close_t.symbol} for {pnl:.2f}% "
                               f"(price {adverse_word} against the position).")
        if side == "LONG" and open_t.rsi >= cfg.rsi_oversold - 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the oversold threshold "
                f"({cfg.rsi_oversold:.0f}) rather than deeply oversold — the bounce may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        elif side == "SHORT" and open_t.rsi <= cfg.rsi_overbought + 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the overbought threshold "
                f"({cfg.rsi_overbought:.0f}) rather than deeply overbought — the rejection may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        else:
            analysis_parts.append(
                "Entry conditions looked technically valid; the loss is more likely due to a sharp, "
                "fast move against the position rather than a flawed entry signal."
            )
        analysis_parts.append(
            f"Consider whether a wider stop (> {cfg.stop_loss_pct:.1f}%) or a volatility-based stop "
            "would have avoided a premature exit — check the data to confirm."
        )

    elif close_t.reason == "TAKE_PROFIT":
        analysis_parts.append(f"Take-Profit hit on {side} {close_t.symbol} for +{pnl:.2f}% — target achieved "
                               f"(price {direction_word} in the position's favor).")
        if symbol_df is not None and not symbol_df.empty:
            try:
                exit_ts = pd.to_datetime(close_t.timestamp)
                after = symbol_df[symbol_df.index > exit_ts]
                if not after.empty:
                    if side == "LONG":
                        extreme_after = after["high"].max()
                        upside_missed = ((extreme_after - close_t.price) / close_t.price) * 100.0
                    else:
                        extreme_after = after["low"].min()
                        upside_missed = ((close_t.price - extreme_after) / close_t.price) * 100.0
                    if upside_missed > cfg.take_profit_pct * 0.5:
                        analysis_parts.append(
                            f"Price continued moving in the position's favor to ${extreme_after:,.2f} after the "
                            f"exit (+{upside_missed:.2f}% beyond the close price) — the take-profit target may "
                            "have been set too tight, leaving additional gains on the table."
                        )
                    else:
                        analysis_parts.append("Price did not meaningfully extend beyond the exit level afterward — target sizing looked reasonable.")
            except Exception:  # noqa: BLE001 - post-mortem must never crash the report
                pass

    else:  # normal SIGNAL-based close
        if pnl > 0:
            analysis_parts.append(f"Profitable {side} exit on {close_t.symbol} (+{pnl:.2f}%).")
            trend_ok = (side == "LONG" and close_t.sma200 and close_t.price > close_t.sma200) or \
                       (side == "SHORT" and close_t.sma200 and close_t.price < close_t.sma200)
            if trend_ok:
                analysis_parts.append(f"Price stayed on the correct side of SMA200 for the duration — the "
                                       f"long-term trend filter worked as intended for this {side.lower()}.")
            analysis_parts.append("Exit was triggered by an RSI extreme or an opposing MACD cross, consistent "
                                   "with the strategy's exit rules.")
        else:
            analysis_parts.append(f"Losing {side} exit on {close_t.symbol} ({pnl:.2f}%) via strategy signal (not SL/TP).")
            momentum_against = (side == "LONG" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd < close_t.macd_signal) or \
                                (side == "SHORT" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd > close_t.macd_signal)
            if momentum_against:
                analysis_parts.append("MACD crossed against the position shortly after entry — momentum may not "
                                       "have been strong enough to confirm the entry.")
            analysis_parts.append("Review whether the RSI/MACD confirmation window was too early relative to the "
                                   "actual trend change.")

    analysis_parts.append(sentiment_note.strip())

    return {
        "position_id": open_t.position_id,
        "symbol": open_t.symbol,
        "side": side,
        "entry_time": open_t.timestamp,
        "exit_time": close_t.timestamp,
        "entry_price": open_t.price,
        "exit_price": close_t.price,
        "pnl_pct": pnl,
        "reason": close_t.reason,
        "analysis": " ".join(p for p in analysis_parts if p),
    }


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def _build_report(trade_log: list[TradeRecord], data: dict[str, pd.DataFrame], cfg: StrategyConfig,
                  window: Optional[tuple[datetime, datetime]]) -> list[dict]:
    """Pair, filter (bounded windows only), and post-mortem — the single
    filtering implementation shared by every scope.

    For a bounded window ``[start, end)`` a position is included when it
    opened before ``end`` and has no close or its close is at/after ``start``.
    A persisted close at/after ``end`` is treated as OPEN at the report
    boundary: the future close, exit price, reason, PnL, and future-aware
    post-mortem are never leaked into the historical report. The actual entry
    timestamp is retained even when it precedes the window. Malformed
    close-only pairs are skipped exactly as before.
    """
    positions = _pair_trades_by_position(trade_log)
    report = []
    for p in positions:
        open_t = p.get("open")
        if open_t is None:
            continue  # malformed pair: never reportable (as before)
        # Every reportable pair must contain valid persisted ISO-8601
        # instants, including FULL_HISTORY. Compatibility promises identical
        # rows for valid logs, not acceptance of ambiguous or malformed time.
        open_ts = _normalize_trade_timestamp(open_t.timestamp)
        close_t = p.get("close")
        close_ts = _normalize_trade_timestamp(close_t.timestamp) if close_t is not None else None
        if window is not None:
            start, end = window
            if open_ts >= end:
                continue  # opened at/after the window end
            if close_ts is not None:
                if close_ts < start:
                    continue  # closed before the window
                if close_ts >= end:
                    p = {"open": open_t, "close": None}  # OPEN at the boundary
        symbol_df = data.get(open_t.symbol) if open_t else None
        r = _postmortem_for_position(p, symbol_df, cfg)
        if r:
            report.append(r)
    return report


def generate_report(trade_log: list[TradeRecord], data: dict[str, pd.DataFrame], cfg: StrategyConfig,
                    *, scope: ReportScope, start: Optional[datetime] = None,
                    end: Optional[datetime] = None, day=None) -> list[dict]:
    """Pure scoped report entry point (Phase 2B4, issue #49).

    One row per paired position. ``scope`` selects the window semantics:

    * ``ReportScope.SESSION`` — requires a timezone-aware ``start`` (session
      start; never inferred from the oldest trade) and ``end`` (as-of
      instant); window ``[start, end)``.
    * ``ReportScope.UTC_DAY`` — requires ``day`` (a ``date`` or aware
      datetime); the window is that UTC calendar day, 00:00 inclusive to the
      next 00:00 exclusive.
    * ``ReportScope.DATE_RANGE`` — requires aware ``start``/``end`` instants;
      window ``[start, end)``.
    * ``ReportScope.FULL_HISTORY`` — no window; all valid persisted trades,
      exactly the pre-change all-history rows.

    Invalid scope combinations, missing required boundaries, naive
    datetimes, ``start >= end``, and naive/malformed trade timestamps raise
    ``ValueError``.
    """
    if scope is ReportScope.FULL_HISTORY:
        if start is not None or end is not None or day is not None:
            raise ValueError(
                "FULL_HISTORY scope does not accept window boundaries (start/end/day)"
            )
        return _build_report(trade_log, data, cfg, None)

    if scope is ReportScope.UTC_DAY:
        if start is not None or end is not None:
            raise ValueError("UTC_DAY scope takes `day`, not start/end")
        if day is None:
            raise ValueError("UTC_DAY scope requires `day` (a date or timezone-aware datetime)")
        return _build_report(trade_log, data, cfg, utc_day_window(day))

    if scope in (ReportScope.SESSION, ReportScope.DATE_RANGE):
        if day is not None:
            raise ValueError(f"{scope.name} scope takes start/end, not `day`")
        if start is None or end is None:
            raise ValueError(f"{scope.name} scope requires timezone-aware `start` and `end`")
        return _build_report(trade_log, data, cfg, _require_window(start, end))

    raise ValueError(f"unsupported report scope: {scope!r}")


def generate_eod_report(trade_log: list[TradeRecord], data: dict[str, pd.DataFrame], cfg: StrategyConfig) -> list[dict]:
    """Legacy compatibility path: the full-history report.

    Kept for the CLI ``--report`` flow (``print_eod_report_to_console``) and
    other pre-change callers. Delegates to the scoped entry point with
    ``FULL_HISTORY`` so there is exactly one filtering implementation.
    """
    return generate_report(trade_log, data, cfg, scope=ReportScope.FULL_HISTORY)


# ---------------------------------------------------------------------------
# Export formatters
# ---------------------------------------------------------------------------

def _scope_title(scope: ReportScope) -> str:
    """Truthful heading for a scoped report — never labels it 'EOD'."""
    titles = {
        ReportScope.SESSION: "# Session Report",
        ReportScope.UTC_DAY: "# Daily Report (UTC)",
        ReportScope.DATE_RANGE: "# Date-Range Report",
        ReportScope.FULL_HISTORY: "# Full-History Report",
    }
    if scope not in titles:
        raise ValueError(f"unsupported report scope: {scope!r}")
    return titles[scope]


def _scope_metadata_lines(scope: ReportScope, start, end) -> list[str]:
    """Metadata lines stating the chosen scope and its UTC window."""
    if scope is ReportScope.FULL_HISTORY:
        return ["- Scope: Full history — all persisted trades (no window)"]
    if scope is ReportScope.SESSION:
        return [
            "- Scope: Session report",
            f"- Session started: {start.isoformat()} UTC",
            f"- As of (exclusive): {end.isoformat()} UTC",
        ]
    if scope is ReportScope.UTC_DAY:
        return [
            "- Scope: Daily report (UTC)",
            f"- UTC day: {start.date().isoformat()} — window [{start.isoformat()}, {end.isoformat()}) UTC (half-open)",
        ]
    if scope is ReportScope.DATE_RANGE:
        return [
            "- Scope: Date-range report",
            f"- Window: [{start.isoformat()}, {end.isoformat()}) UTC (half-open)",
        ]
    raise ValueError(f"unsupported report scope: {scope!r}")


def _validated_scope_window(scope, start, end) -> tuple[Optional[ReportScope],
                                                        Optional[datetime],
                                                        Optional[datetime]]:
    """Validate optional export scope/window metadata without guessing."""
    if scope is None:
        if start is not None or end is not None:
            raise ValueError("start/end require an explicit report scope")
        return None, None, None
    if not isinstance(scope, ReportScope):
        raise ValueError(f"unsupported report scope: {scope!r}")
    if scope is ReportScope.FULL_HISTORY:
        if start is not None or end is not None:
            raise ValueError("FULL_HISTORY scope does not accept a window")
        return scope, None, None
    if start is None or end is None:
        raise ValueError(f"{scope.name} scope requires a UTC window (start/end)")
    start_utc, end_utc = _require_window(start, end)
    return scope, start_utc, end_utc


def eod_report_to_markdown(report: list[dict], portfolio: Portfolio, live_prices: dict[str, float],
                           cfg: StrategyConfig, *, scope: Optional[ReportScope] = None,
                           start: Optional[datetime] = None, end: Optional[datetime] = None,
                           generated_at: Optional[datetime] = None) -> str:
    """Render the report as Markdown.

    Legacy callers (the CLI path) call without the keyword-only scope
    parameters and receive the pre-change "# End-of-Day Analyst Report"
    output unchanged. Scoped callers (Streamlit) pass ``scope`` plus the
    resolved UTC window and receive headings/metadata that state the chosen
    scope and UTC window; full history is never labeled as EOD.
    """
    total_value = portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - cfg.initial_cash) / cfg.initial_cash) * 100.0
    generated = generated_at or datetime.now(timezone.utc)

    scope, start, end = _validated_scope_window(scope, start, end)
    if scope is None:
        title = "# End-of-Day Analyst Report"
        meta: list[str] = []
    else:
        title = _scope_title(scope)
        meta = _scope_metadata_lines(scope, start, end)

    lines = [
        title,
        f"_Generated: {generated.isoformat()}_",
        "",
    ]
    lines += meta
    if meta:
        lines.append("")
    lines += [
        f"- Starting balance: ${cfg.initial_cash:,.2f}",
        f"- Current portfolio value: ${total_value:,.2f}",
        f"- Net P/L: {net_pnl_pct:+.2f}%",
        f"- Remaining cash: ${portfolio.cash:,.2f}",
        f"- Active positions: {len(portfolio.active_positions)} / {cfg.max_concurrent_positions}",
        f"- Closed positions: {sum(1 for r in report if r['reason'] != 'OPEN')}",
        "",
        "| # | Symbol | Side | Entry Time | Exit Time | Entry $ | Exit $ | PnL % | Reason | Analysis |",
        "|---|--------|------|-----------|-----------|---------|--------|-------|--------|----------|",
    ]
    for r in report:
        exit_price = f"{r['exit_price']:.2f}" if r["exit_price"] is not None else "—"
        exit_time = r["exit_time"] or "—"
        pnl = f"{r['pnl_pct']:+.2f}%" if r["pnl_pct"] is not None else "—"
        lines.append(
            f"| {r['position_id']} | {r['symbol']} | {r['side']} | {r['entry_time']} | {exit_time} | "
            f"{r['entry_price']:.2f} | {exit_price} | {pnl} | {r['reason']} | {r['analysis'].replace('|', '/')} |"
        )
    return "\n".join(lines)


def eod_report_to_csv(report: list[dict], *, scope: Optional[ReportScope] = None,
                      start: Optional[datetime] = None,
                      end: Optional[datetime] = None) -> str:
    """Render report rows as CSV, with optional truthful scope metadata.

    Legacy callers that omit ``scope`` retain the original columns exactly.
    Scoped exports append the chosen scope and normalized UTC window to every
    row, preserving a one-to-one correspondence with the on-screen and
    Markdown report rows. An empty scoped report still returns the complete
    metadata-aware header.
    """
    scope, start, end = _validated_scope_window(scope, start, end)
    columns = [
        "position_id", "symbol", "side", "entry_time", "exit_time",
        "entry_price", "exit_price", "pnl_pct", "reason", "analysis",
    ]
    df = pd.DataFrame(report, columns=columns)
    if scope is not None:
        df["report_scope"] = scope.value
        df["window_start_utc"] = start.isoformat() if start is not None else ""
        df["window_end_utc_exclusive"] = end.isoformat() if end is not None else ""
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Phase 1 scorecard (paper evaluation of the crypto 1H trend breakout)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Phase1Criteria:
    """Pass / emergency-stop thresholds for the Phase 1 paper run
    (taker execution, 1% risk per trade)."""

    min_closed_trades: int = 60          # minimum sample (ideal: 100)
    min_profit_factor: float = 1.15      # PASS needs PF >= this
    max_drawdown_pass_pct: float = 18.0  # PASS needs MaxDD <= this
    max_drawdown_stop_pct: float = 22.0  # EMERGENCY STOP above this
    max_losing_streak: int = 14          # EMERGENCY STOP above this
    stop_profit_factor: float = 1.0      # EMERGENCY STOP below this after the minimum sample
    planned_cost_per_side: float = 0.0008  # planned taker fee + slippage per fill (0.16% round trip)


PHASE1_TAKER_CRITERIA = Phase1Criteria()

PHASE1_PASS = "PASS"
PHASE1_NOT_PASSED = "NOT PASSED"
PHASE1_INSUFFICIENT_SAMPLE = "INSUFFICIENT SAMPLE"
PHASE1_EMERGENCY_STOP = "EMERGENCY STOP"


def compute_phase1_scorecard(trade_log: list[TradeRecord], initial_cash: float,
                             criteria: Phase1Criteria = PHASE1_TAKER_CRITERIA) -> dict:
    """Score closed positions against the Phase 1 pass / emergency-stop criteria.

    Paper fills carry no fees, so every closed position is charged the planned
    cost per fill (entry and exit notional); PnL, profit factor, R and the
    equity curve are all net of that cost. R uses the initial stop recorded on
    the OPEN trade (positions without one have no R). Drawdown is measured on
    the realized (closed-trade) equity curve, in close order.
    """
    if isinstance(initial_cash, bool) or not isinstance(initial_cash, (int, float)) \
            or not math.isfinite(initial_cash) or initial_cash <= 0:
        raise ValueError(f"initial_cash must be a positive finite number, got {initial_cash!r}")

    closed = []
    for p in _pair_trades_by_position(trade_log):
        open_t, close_t = p.get("open"), p.get("close")
        if open_t is None or close_t is None or close_t.pnl_pct is None:
            continue
        entry = float(close_t.entry_price if close_t.entry_price is not None else open_t.price)
        amount = float(close_t.amount)
        gross = float(close_t.pnl_pct) / 100.0 * amount * entry
        cost = criteria.planned_cost_per_side * amount * (entry + float(close_t.price))
        net = gross - cost
        stop = open_t.stop_loss_price
        risk = amount * abs(entry - float(stop)) if stop is not None else 0.0
        closed.append((close_t.id, net, cost, net / risk if risk > 0 else None))
    closed.sort(key=lambda row: row[0])

    equity = peak = float(initial_cash)
    max_dd = 0.0
    streak = longest_streak = 0
    gains = losses = costs = 0.0
    r_values = []
    for _, net, cost, r_multiple in closed:
        equity += net
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100.0 if peak > 0 else 0.0)
        streak = streak + 1 if net < 0 else 0
        longest_streak = max(longest_streak, streak)
        if net > 0:
            gains += net
        elif net < 0:
            losses -= net
        costs += cost
        if r_multiple is not None:
            r_values.append(r_multiple)

    n = len(closed)
    profit_factor = gains / losses if losses > 0 else (math.inf if gains > 0 else None)
    net_return_pct = (equity - float(initial_cash)) / float(initial_cash) * 100.0

    if (
        max_dd > criteria.max_drawdown_stop_pct
        or longest_streak > criteria.max_losing_streak
        or (n >= criteria.min_closed_trades and profit_factor is not None
            and profit_factor < criteria.stop_profit_factor)
    ):
        verdict = PHASE1_EMERGENCY_STOP
    elif n < criteria.min_closed_trades:
        verdict = PHASE1_INSUFFICIENT_SAMPLE
    elif (
        profit_factor is not None
        and profit_factor >= criteria.min_profit_factor
        and net_return_pct > 0
        and max_dd <= criteria.max_drawdown_pass_pct
    ):
        verdict = PHASE1_PASS
    else:
        verdict = PHASE1_NOT_PASSED

    return {
        "closed_trades": n,
        "profit_factor": profit_factor,
        "avg_r": sum(r_values) / len(r_values) if r_values else None,
        "net_return_pct": net_return_pct,
        "max_drawdown_pct": max_dd,
        "longest_losing_streak": longest_streak,
        "modeled_costs": costs,
        "verdict": verdict,
        "criteria": criteria,
    }


def phase1_scorecard_to_markdown(scorecard: dict) -> str:
    """Render a ``compute_phase1_scorecard`` result as Markdown."""
    c: Phase1Criteria = scorecard["criteria"]
    pf = scorecard["profit_factor"]
    pf_txt = "—" if pf is None else ("∞" if math.isinf(pf) else f"{pf:.2f}")
    avg_r = scorecard["avg_r"]
    avg_r_txt = "—" if avg_r is None else f"{avg_r:+.2f}R"
    return "\n".join([
        "## Phase 1 Scorecard — crypto 1H trend breakout (paper)",
        f"- Closed trades: {scorecard['closed_trades']} (minimum {c.min_closed_trades}, ideal 100)",
        f"- Profit factor: {pf_txt} (PASS >= {c.min_profit_factor:.2f})",
        f"- Average R: {avg_r_txt}",
        f"- Net return: {scorecard['net_return_pct']:+.2f}%",
        f"- Max drawdown (realized): {scorecard['max_drawdown_pct']:.2f}% "
        f"(PASS <= {c.max_drawdown_pass_pct:.0f}%, STOP > {c.max_drawdown_stop_pct:.0f}%)",
        f"- Longest losing streak: {scorecard['longest_losing_streak']} (STOP > {c.max_losing_streak})",
        f"- Modeled commission + slippage: ${scorecard['modeled_costs']:,.2f} "
        f"({c.planned_cost_per_side * 100:.2f}% per fill; paper fills carry no real cost, "
        "so the realized-vs-planned cost check does not apply)",
        f"- Verdict: **{scorecard['verdict']}**",
    ])
