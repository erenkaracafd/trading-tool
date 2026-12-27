"""Terminal / CLI mode — argument parsing and unattended loop orchestration."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
import time


from trade_tool.config import (
    CRYPTO_DEFAULT_LIMIT,
    CRYPTO_ENTRIES_DISABLED_NOTICE,
    CRYPTO_ENTRIES_ENABLED,
    DEFAULT_LIMIT,
    DEFAULT_TIMEFRAME,
    MIN_PLANNED_RISK_SHARE,
    STORAGE_PATH,
    SUPPORTED_TIMEFRAMES,
    TREND_BREAKOUT,
    WATCHLIST,
    StrategyConfig,
    state_dir_error,
)
from trade_tool.display import (
    print_decision_plan_summary,
    print_eod_report_to_console,
    print_radar_summary,
)

from trade_tool.execution import TradeExecutor
from trade_tool.instruments import (
    AssetClass,
    Timeframe,
    instrument_from_canonical_id,
)
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import MarketDataError
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider
from trade_tool.market_data.service import DEFAULT_ROUTE_POLICY, MarketDataService
from trade_tool.pipeline import (
    evaluate_and_trade_all,
    run_instrument_scan,
    run_scan,
)
from trade_tool.risk.models import RiskReason
from trade_tool.scanner import filter_and_rank_candidates
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment


def _sanitize_cli_error(error: object, api_key: str) -> str:
    """Return a visible error message without exposing the configured key."""
    message = str(error)
    for secret_value in (api_key, api_key.strip()):
        if secret_value:
            message = message.replace(secret_value, "[REDACTED]")
    return message


_ALL_EQUITY_FLAGS = (
    ("--equity-search", "equity_search"),
    ("--equity-analyze", "equity_analyze"),
    ("--equity-watchlist-list", "equity_watchlist_list"),
    ("--equity-watchlist-add", "equity_watchlist_add"),
    ("--equity-watchlist-remove", "equity_watchlist_remove"),
    ("--equity-watchlist-scan", "equity_watchlist_scan"),
    ("--unified-daily-scan", "unified_daily_scan"),
)


def _check_unified_conflicts(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Ensure unified daily scan is mutually exclusive with incompatible execution/equity flags."""
    import sys
    conflicts = []
    for flag_cli, attr in _ALL_EQUITY_FLAGS:
        if flag_cli == "--unified-daily-scan":
            continue
        val = getattr(args, attr, None)
        if val is not None and val is not False:
            conflicts.append(flag_cli)
    if args.loop:
        conflicts.append("--loop")
    if args.report:
        conflicts.append("--report")
    if args.reset:
        conflicts.append("--reset")
    if args.no_sentiment:
        conflicts.append("--no-sentiment")
    if conflicts:
        parser.error(
            "--unified-daily-scan cannot be combined with " + ", ".join(conflicts)
        )
    if any(arg.startswith("--timeframe") for arg in sys.argv) and args.timeframe != "1d":
        parser.error("--unified-daily-scan supports only 1d timeframe")


def _check_equity_conflicts(
    parser: argparse.ArgumentParser, args, active_flag: str
) -> None:
    """Ensure equity actions are mutually exclusive with legacy and other equity flags."""
    conflicts = []
    for flag_cli, attr in _ALL_EQUITY_FLAGS:
        if flag_cli == active_flag:
            continue
        val = getattr(args, attr, None)
        if val is not None and val is not False:
            conflicts.append(flag_cli)
    if args.loop:
        conflicts.append("--loop")
    if args.report:
        conflicts.append("--report")
    if args.reset:
        conflicts.append("--reset")
    if args.no_sentiment:
        conflicts.append("--no-sentiment")
    if args.symbols != WATCHLIST:
        conflicts.append("--symbols")
    if args.timeframe != DEFAULT_TIMEFRAME:
        conflicts.append("--timeframe")
    if args.limit is not None and args.limit != DEFAULT_LIMIT:
        conflicts.append("--limit")
    if conflicts:
        parser.error(
            f"{active_flag} cannot be combined with " + ", ".join(conflicts)
        )


_YAHOO_XIST_ONLY = "Yahoo Finance serves Borsa Istanbul (XIST) stocks only"


def _check_equity_provider(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Refuse --equity-provider where it has no meaning."""
    if args.equity_provider is None:
        return
    if args.equity_provider == "yahoo" and args.equity_search is not None:
        parser.error(
            "--equity-search does not work with --equity-provider yahoo: Yahoo Finance "
            "has no search, so enter the exact ID, for example EQUITY:XIST:THYAO"
        )
    if not (
        args.equity_analyze is not None
        or args.equity_watchlist_scan
        or args.unified_daily_scan
    ):
        parser.error(
            "--equity-provider applies only to --equity-analyze, "
            "--equity-watchlist-scan and --unified-daily-scan"
        )


def _equity_source(
    parser: argparse.ArgumentParser, args: argparse.Namespace, command: str
) -> tuple[dict[str, str], str]:
    """Where an equity command gets its prices: the service's arguments and the key
    to keep out of messages. With Yahoo no key is read at all.
    """
    if args.equity_provider == "yahoo":
        return {"xist_equity_provider": "YAHOO_FINANCE"}, ""
    api_key = os.environ.get("TWELVE_DATA_API_KEY", "")
    if not api_key.strip():
        parser.error(
            f"{command} requires a nonblank TWELVE_DATA_API_KEY "
            "environment variable"
        )
    return {"twelve_data_api_key": api_key}, api_key


def _explain_unserved_stocks(
    args: argparse.Namespace, instruments: list[Instrument], errors: dict[str, str]
) -> None:
    """Say why a stock that Yahoo does not serve has no data."""
    if args.equity_provider != "yahoo":
        return
    for instrument in instruments:
        if instrument.asset_class is AssetClass.EQUITY and instrument.venue != "XIST":
            errors[instrument.canonical_id] = _YAHOO_XIST_ONLY


def _run_equity_search(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated, read-only equity discovery mode."""
    query = args.equity_search
    if not query.strip():
        parser.error("--equity-search QUERY must not be blank")

    _check_equity_conflicts(parser, args, "--equity-search")

    api_key = os.environ.get("TWELVE_DATA_API_KEY", "")
    if not api_key.strip():
        parser.error(
            "--equity-search requires a nonblank TWELVE_DATA_API_KEY "
            "environment variable"
        )

    try:
        service = build_application_market_data_service(
            twelve_data_api_key=api_key,
        )
        results = service.search_instruments(
            query,
            AssetClass.EQUITY,
            limit=25,
        )
    except (MarketDataError, ValueError, TypeError) as exc:
        parser.error(
            "equity search failed: " + _sanitize_cli_error(exc, api_key)
        )

    if not results:
        print("No equity instruments found.")
        return

    print("Canonical ID | Symbol | Venue | Display Name")
    for result in sorted(
        results,
        key=lambda item: (
            item.instrument.canonical_id,
            item.provider_instrument.provider,
            item.display_name,
        ),
    ):
        instrument = result.instrument
        print(
            f"{instrument.canonical_id} | {instrument.symbol} | "
            f"{instrument.venue} | {result.display_name}"
        )


def _run_equity_analyze(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated, read-only one-instrument equity daily analysis mode."""
    canonical_id = args.equity_analyze
    if not canonical_id.strip():
        parser.error("--equity-analyze CANONICAL_ID must not be blank")

    _check_equity_conflicts(parser, args, "--equity-analyze")

    source, api_key = _equity_source(parser, args, "--equity-analyze")

    try:
        instrument = instrument_from_canonical_id(canonical_id)
    except (ValueError, TypeError) as exc:
        parser.error(f"invalid canonical ID: {exc}")

    if (
        instrument.asset_class != AssetClass.EQUITY
        or instrument.venue not in ("XIST", "XNAS", "XNYS")
    ):
        parser.error(
            f"unsupported instrument {canonical_id}: "
            "--equity-analyze supports only EQUITY instruments on XIST, XNAS, and XNYS"
        )

    try:
        service = build_application_market_data_service(**source)
        data, errors = run_instrument_scan(
            [instrument],
            Timeframe("1d"),
            DEFAULT_LIMIT,
            StrategyConfig(),
            service,
        )
    except (MarketDataError, ValueError, TypeError) as exc:
        parser.error(
            "equity analysis failed: " + _sanitize_cli_error(exc, api_key)
        )

    _explain_unserved_stocks(args, [instrument], errors)
    if canonical_id in errors:
        error_msg = _sanitize_cli_error(errors[canonical_id], api_key)
        parser.error(f"equity analysis failed for {canonical_id}: {error_msg}")

    df = data.get(canonical_id)
    if df is None or df.empty:
        parser.error(f"equity analysis returned no data for {canonical_id}")

    from trade_tool.signals import (
        SignalGenerator,
        get_confirmed_row,
        get_live_row,
    )

    live_row = get_live_row(df)
    confirmed_row = get_confirmed_row(df)
    status = SignalGenerator.evaluate(confirmed_row, None)

    close_val = round(float(live_row["close"]), 2)
    rsi_val = round(float(live_row["rsi"]), 1)
    macd_val = (
        "Bullish"
        if live_row["macd"] > live_row["macd_signal"]
        else "Bearish"
    )
    signal_val = status["label"]

    print("Canonical ID | Symbol | Venue | Latest Close | RSI (14) | MACD | Signal")
    print(
        f"{instrument.canonical_id} | {instrument.symbol} | "
        f"{instrument.venue} | {close_val} | {rsi_val} | {macd_val} | {signal_val}"
    )


def _run_equity_watchlist_list(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated, read-only equity watchlist listing mode."""
    _check_equity_conflicts(parser, args, "--equity-watchlist-list")

    from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

    try:
        store = WatchlistStore()
        entries = store.load()
    except WatchlistStoreError as exc:
        parser.error(f"could not load equity watchlist: {exc}")

    if not entries:
        print("Equity watchlist is empty.")
        return

    for cid in entries:
        print(cid)


def _run_equity_watchlist_add(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated equity watchlist addition mode."""
    canonical_id = args.equity_watchlist_add
    if not canonical_id.strip():
        parser.error("--equity-watchlist-add CANONICAL_ID must not be blank")

    _check_equity_conflicts(parser, args, "--equity-watchlist-add")

    try:
        instrument = instrument_from_canonical_id(canonical_id)
    except (ValueError, TypeError) as exc:
        parser.error(f"invalid canonical ID: {exc}")

    if (
        instrument.asset_class != AssetClass.EQUITY
        or instrument.venue not in ("XIST", "XNAS", "XNYS")
    ):
        parser.error(
            f"unsupported instrument {canonical_id}: "
            "--equity-watchlist-add supports only EQUITY instruments on XIST, XNAS, and XNYS"
        )

    from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

    try:
        store = WatchlistStore()
        store.add(instrument.canonical_id)
    except WatchlistStoreError as exc:
        parser.error(f"could not add {canonical_id} to equity watchlist: {exc}")

    print(f"Added {instrument.canonical_id} to the equity watchlist.")


def _run_equity_watchlist_remove(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated equity watchlist removal mode."""
    canonical_id = args.equity_watchlist_remove
    if not canonical_id.strip():
        parser.error("--equity-watchlist-remove CANONICAL_ID must not be blank")

    _check_equity_conflicts(parser, args, "--equity-watchlist-remove")

    from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

    try:
        store = WatchlistStore()
        store.remove(canonical_id)
    except WatchlistStoreError as exc:
        parser.error(f"could not remove {canonical_id} from equity watchlist: {exc}")

    print(f"Removed {canonical_id} from the equity watchlist.")


def _run_equity_watchlist_scan(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated, multi-instrument equity watchlist daily scan mode."""
    _check_equity_conflicts(parser, args, "--equity-watchlist-scan")

    source, api_key = _equity_source(parser, args, "--equity-watchlist-scan")

    from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

    try:
        store = WatchlistStore()
        entries = store.load()
    except WatchlistStoreError as exc:
        parser.error(f"could not load equity watchlist: {exc}")

    if not entries:
        print("Equity watchlist is empty.")
        return

    instruments = []
    for cid in entries:
        try:
            inst = instrument_from_canonical_id(cid)
            if inst.asset_class == AssetClass.EQUITY and inst.venue in (
                "XIST",
                "XNAS",
                "XNYS",
            ):
                instruments.append(inst)
            else:
                print(f"Skipping unsupported watchlist instrument: {cid}")
        except (ValueError, TypeError) as exc:
            print(f"Skipping invalid watchlist canonical ID {cid}: {exc}")

    if not instruments:
        print("No supported equity instruments found in watchlist.")
        return

    try:
        service = build_application_market_data_service(**source)
        data, errors = run_instrument_scan(
            instruments,
            Timeframe("1d"),
            DEFAULT_LIMIT,
            StrategyConfig(),
            service,
        )
    except (MarketDataError, ValueError, TypeError) as exc:
        parser.error(
            "equity watchlist scan failed: " + _sanitize_cli_error(exc, api_key)
        )

    from trade_tool.signals import (
        SignalGenerator,
        get_confirmed_row,
        get_live_row,
    )

    _explain_unserved_stocks(args, instruments, errors)
    print("Canonical ID | Symbol | Venue | Latest Close | RSI (14) | MACD | Signal")
    for instrument in instruments:
        cid = instrument.canonical_id
        if cid in errors:
            error_msg = _sanitize_cli_error(errors[cid], api_key)
            print(f"{cid} | Error: {error_msg}")
            continue

        df = data.get(cid)
        if df is None or df.empty:
            print(f"{cid} | Error: No data returned")
            continue

        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        status = SignalGenerator.evaluate(confirmed_row, None)

        close_val = round(float(live_row["close"]), 2)
        rsi_val = round(float(live_row["rsi"]), 1)
        macd_val = (
            "Bullish"
            if live_row["macd"] > live_row["macd_signal"]
            else "Bearish"
        )
        signal_val = status["label"]

        print(
            f"{instrument.canonical_id} | {instrument.symbol} | "
            f"{instrument.venue} | {close_val} | {rsi_val} | {macd_val} | {signal_val}"
        )

    from trade_tool.scanner import filter_and_rank_candidates

    candidates = filter_and_rank_candidates(data, top_n=10, use_confirmed=True)
    if candidates:
        print("\n=== Ranked Candidates (Top Setups) ===")
        print("Rank | Canonical ID | Signal | Score | Close | RSI | RVOL | ATR% | Reasons")
        for idx, cand in enumerate(candidates, start=1):
            reasons_str = ", ".join(cand.reasons) if cand.reasons else "None"
            rvol_str = f"{cand.rvol:.1f}x" if cand.rvol else "1.0x"
            atr_str = f"{cand.atr_pct:.1f}%" if cand.atr_pct else "0.0%"
            print(
                f"{idx} | {cand.canonical_id} | {cand.signal} | {cand.composite_score} | "
                f"{cand.close:.2f} | {cand.rsi:.1f} | {rvol_str} | {atr_str} | {reasons_str}"
            )


def _run_unified_daily_scan(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Run unified cross-asset daily scan (Binance Crypto + Saved Equity Watchlist)."""
    from trade_tool.pipeline import bound_scan_universe, default_crypto_instruments
    from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row
    from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

    _check_unified_conflicts(parser, args)

    crypto_instruments = default_crypto_instruments(args.symbols)

    equity_instruments: list[Instrument] = []
    try:
        watchlist_ids = WatchlistStore().load()
        for cid in watchlist_ids:
            try:
                inst = instrument_from_canonical_id(cid)
                if inst.asset_class is AssetClass.EQUITY and inst.venue in ("XIST", "XNAS", "XNYS"):
                    equity_instruments.append(inst)
            except ValueError:
                continue
    except WatchlistStoreError as exc:
        print(f"WARNING: could not load equity watchlist ({exc}); proceeding with crypto only.")

    all_instruments, excluded_count = bound_scan_universe(
        equity_instruments, crypto_instruments, max_instruments=100
    )
    if excluded_count > 0:
        print(
            f"NOTICE: unified scan limit is 100; {excluded_count} instrument(s) were excluded from this request."
        )

    if not all_instruments:
        parser.error("No valid instruments available for unified daily scan.")

    if args.equity_provider == "yahoo":
        source, api_key = _equity_source(parser, args, "--unified-daily-scan")
    else:
        api_key = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
        if equity_instruments and not api_key:
            print("NOTICE: TWELVE_DATA_API_KEY is not configured. Equity instruments will be unavailable; proceeding with crypto.")
        source = {"twelve_data_api_key": api_key if api_key else None}

    service = build_application_market_data_service(**source)
    cfg = StrategyConfig()

    data, errors = run_instrument_scan(
        all_instruments,
        timeframe=Timeframe("1d"),
        limit=args.limit if args.limit is not None else DEFAULT_LIMIT,
        cfg=cfg,
        service=service,
    )

    _explain_unserved_stocks(args, all_instruments, errors)
    print("Canonical ID | Asset Class | Venue | Symbol | Latest Close | RSI (14) | MACD | Signal")
    for instrument in all_instruments:
        cid = instrument.canonical_id
        if cid in errors:
            error_msg = _sanitize_cli_error(errors[cid], api_key)
            print(f"{cid} | Error: {error_msg}")
            continue

        df = data.get(cid)
        if df is None or df.empty:
            print(f"{cid} | Error: No data returned")
            continue

        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        status = SignalGenerator.evaluate(confirmed_row, None)

        close_val = round(float(live_row["close"]), 2)
        rsi_val = round(float(live_row["rsi"]), 1)
        macd_val = (
            "Bullish"
            if live_row["macd"] > live_row["macd_signal"]
            else "Bearish"
        )
        signal_val = status["label"]

        print(
            f"{instrument.canonical_id} | {instrument.asset_class.value} | "
            f"{instrument.venue} | {instrument.symbol} | {close_val} | {rsi_val} | {macd_val} | {signal_val}"
        )

    candidates = filter_and_rank_candidates(data, top_n=10, use_confirmed=True)
    if candidates:
        print("\n=== Unified Ranked Candidates (Top Setups) ===")
        print("Rank | Canonical ID | Asset Class | Venue | Symbol | Signal | Score | Close | RSI | RVOL | ATR% | Reasons")
        for idx, cand in enumerate(candidates, start=1):
            parts = cand.canonical_id.split(":")
            ac = parts[0] if parts else "UNKNOWN"
            venue = parts[1] if len(parts) > 1 else "UNKNOWN"
            reasons_str = ", ".join(cand.reasons) if cand.reasons else "None"
            rvol_str = f"{cand.rvol:.1f}x" if cand.rvol else "1.0x"
            atr_str = f"{cand.atr_pct:.1f}%" if cand.atr_pct else "0.0%"
            print(
                f"{idx} | {cand.canonical_id} | {ac} | {venue} | {cand.symbol} | {cand.signal} | {cand.composite_score} | "
                f"{cand.close:.2f} | {cand.rsi:.1f} | {rvol_str} | {atr_str} | {reasons_str}"
            )
    else:
        print("\nNo candidates met ranking criteria.")


def _require_state_dir(parser: argparse.ArgumentParser) -> None:
    """Exit with code 2 when the state folder is set but missing.

    Every mode that opens the ledger calls this first, before it opens it or
    uses the network.
    """
    error = state_dir_error()
    if error:
        parser.error(error)


def _check_ai_mode(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse --ai-mode shadow with a command that runs no crypto scan."""
    others = (("--report", "report"), ("--reset", "reset"), ("--risk-status", "risk_status"),
              *_ALL_EQUITY_FLAGS)
    conflicts = [flag for flag, attr in others if getattr(args, attr) not in (None, False)]
    if conflicts:
        parser.error("--ai-mode shadow cannot be combined with " + ", ".join(conflicts))


def _shadow_observer():
    """The observer of --ai-mode shadow: the shadow service with the offline mock.

    Imported here, so that a run without the option loads nothing of ``trade_tool.ai``.
    """
    from trade_tool.ai.audit import AIAuditStore, ai_audit_path
    from trade_tool.ai.loop import CycleObserver
    from trade_tool.ai.mock_provider import MockAIProvider
    from trade_tool.ai.schemas import AIMode
    from trade_tool.ai.service import AIShadowService, ShadowServiceConfig

    service = AIShadowService(ShadowServiceConfig(mode=AIMode.SHADOW), MockAIProvider())
    return CycleObserver(service, AIAuditStore(ai_audit_path(STORAGE_PATH)), "mock-v1")


def _run_risk_status(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Print current mark-to-market portfolio risk metrics and position stop levels."""
    from trade_tool.risk.models import OpenPositionRiskInput
    from trade_tool.risk.portfolio import evaluate_portfolio_risk_state
    from trade_tool.signals import get_live_row

    cfg = StrategyConfig()
    executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    service = MarketDataService(
        providers={"CCXT_BINANCE": CcxtCryptoProvider()},
        route_policy=DEFAULT_ROUTE_POLICY,
    )
    open_syms = list(executor.portfolio.active_positions.keys())
    live_prices = {}
    if open_syms:
        try:
            data, _ = run_scan(open_syms, DEFAULT_TIMEFRAME, 5, cfg, service=service)
            for s, df in data.items():
                row = get_live_row(df)
                if row is not None and "close" in row:
                    live_prices[s] = float(row["close"])
        except Exception:
            live_prices = {}

    missing_stops = any(pos.stop_loss_price is None for pos in executor.portfolio.active_positions.values())
    if missing_stops:
        risk_inputs = None
    else:
        risk_inputs = {
            sym: OpenPositionRiskInput(
                symbol=pos.symbol,
                side=pos.position_side,
                stop_loss_price=pos.stop_loss_price,
            )
            for sym, pos in executor.portfolio.active_positions.items()
        }

    state = evaluate_portfolio_risk_state(
        portfolio=executor.portfolio,
        current_prices=live_prices if live_prices else None,
        open_positions_risk=risk_inputs,
        starting_day_equity=executor.risk_runtime.starting_day_equity,
        realized_pnl_today=executor.realized_pnl_today(),
    )

    print("=" * 60)
    print("🛡️  PORTFOLIO RISK & EXPOSURE STATE")
    print("=" * 60)
    if state.valuation_complete:
        print(f"Total Equity:         ${state.total_equity:,.2f}")
    else:
        print("Total Equity:         N/A (Incomplete valuation)")
    print(f"Available Cash:       ${state.portfolio_cash:,.2f}")
    print(f"Open Positions:       {state.active_position_count}")
    if state.valuation_complete:
        print(f"Gross Exposure:       ${state.gross_exposure:,.2f} ({(state.gross_exposure / max(state.total_equity, 1e-9)) * 100.0:.1f}%)")
    else:
        print(f"Gross Exposure:       ${state.gross_exposure:,.2f} (N/A)")
    print(f"Net Exposure:         ${state.net_exposure:,.2f}")
    if state.open_risk_complete and state.open_risk_amount is not None:
        if state.valuation_complete:
            print(f"Open Stop Risk:       ${state.open_risk_amount:,.2f} ({state.open_risk_pct:.2f}%)")
        else:
            print(f"Open Stop Risk:       ${state.open_risk_amount:,.2f} (N/A %)")
    else:
        print("Open Stop Risk:       N/A (Missing stop metadata)")
    if not state.valuation_complete:
        print("Daily P/L:            N/A (Incomplete valuation)")
    else:
        daily_pnl_str = f"${state.daily_pnl:,.2f}" if state.daily_pnl is not None else "N/A (No start-of-day baseline)"
        print(f"Daily P/L:            {daily_pnl_str} ({state.daily_loss_pct:.2f}% loss)")
    print(
        f"Realized P/L Today:   ${state.daily_realized_pnl:,.2f} "
        f"({state.daily_realized_loss_pct:.2f}% realized loss; daily kill switch input)"
    )
    print(f"Valuation Complete:   {'YES' if state.valuation_complete else 'NO (Missing Prices)'}")
    print(f"Risk Data Complete:   {'YES' if state.open_risk_complete else 'NO'}")
    if executor.portfolio.active_positions:
        print("\n--- Active Positions ---")
        print("Symbol | Side | Amount | Margin | Entry Price | Stop Loss | Take Profit | Risk %")
        for sym, pos in executor.portfolio.active_positions.items():
            sl_str = f"${pos.stop_loss_price:,.2f}" if pos.stop_loss_price else "—"
            tp_str = f"${pos.take_profit_price:,.2f}" if pos.take_profit_price else "—"
            risk_str = f"{pos.risk_pct:.2f}%" if pos.risk_pct is not None else "—"
            print(f"{pos.symbol} | {pos.position_side} | {pos.amount:.6f} | ${pos.margin:,.2f} | ${pos.entry_price:,.2f} | {sl_str} | {tp_str} | {risk_str}")
    print("=" * 60)


def run_cli() -> None:
    from trade_tool.risk.config import RiskConfig
    from trade_tool.risk.engine import RiskEngine

    default_risk_cfg = RiskConfig()

    parser = argparse.ArgumentParser(description="Trade Tool — multi-asset long/short terminal mode")
    parser.add_argument("--symbols", nargs="+", default=WATCHLIST, help="Symbols to scan")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, choices=SUPPORTED_TIMEFRAMES)
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=(
            f"Candles per symbol (default {CRYPTO_DEFAULT_LIMIT} for crypto scans: the 1H strategy "
            f"needs {TREND_BREAKOUT.regime_min_history_bars} closed BTC candles; "
            f"{DEFAULT_LIMIT} for daily scans)"
        ),
    )
    parser.add_argument("--loop", action="store_true", help="Keep polling every 60s (run unattended)")
    parser.add_argument("--report", action="store_true", help="Print the End-of-Day report from trades.json and exit")
    parser.add_argument("--reset", action="store_true", help="Reset the simulated portfolio and exit")
    parser.add_argument("--no-sentiment", action="store_true", help="Disable the sentiment entry filter for this run")
    parser.add_argument(
        "--risk-status",
        action="store_true",
        help="Print current mark-to-market portfolio risk metrics and exit",
    )
    parser.add_argument(
        "--risk-max-per-trade-pct",
        type=float,
        default=default_risk_cfg.max_risk_per_trade_pct,
        help=f"Maximum portfolio equity risked per trade (default {default_risk_cfg.max_risk_per_trade_pct}%%)",
    )
    parser.add_argument(
        "--risk-max-daily-loss-pct",
        type=float,
        default=default_risk_cfg.max_daily_loss_pct,
        help=f"Maximum daily loss percentage before halting new entries (default {default_risk_cfg.max_daily_loss_pct}%%)",
    )
    parser.add_argument(
        "--risk-atr-multiplier",
        type=float,
        default=default_risk_cfg.atr_stop_multiplier,
        help=f"ATR multiplier for stop-loss distance (default {default_risk_cfg.atr_stop_multiplier})",
    )
    parser.add_argument(
        "--risk-tp-multiplier",
        type=float,
        default=default_risk_cfg.take_profit_risk_multiplier,
        help="Optional fixed take-profit at N x stop distance (default: none; exits by stop / trailing stop)",
    )
    parser.add_argument(
        "--risk-max-portfolio-risk-pct",
        type=float,
        default=default_risk_cfg.max_portfolio_risk_pct,
        help=f"Maximum total portfolio open stop risk (default {default_risk_cfg.max_portfolio_risk_pct}%%)",
    )
    parser.add_argument(
        "--risk-max-gross-exposure-pct",
        type=float,
        default=default_risk_cfg.max_gross_exposure_pct,
        help=f"Maximum total portfolio gross exposure percentage (default {default_risk_cfg.max_gross_exposure_pct}%%)",
    )
    parser.add_argument(
        "--risk-max-directional-exposure-pct",
        type=float,
        default=default_risk_cfg.max_directional_exposure_pct,
        help=f"Maximum net directional exposure percentage (default {default_risk_cfg.max_directional_exposure_pct}%%)",
    )

    parser.add_argument(
        "--equity-search",
        metavar="QUERY",
        help="Search supported equities and exit (requires TWELVE_DATA_API_KEY)",
    )
    parser.add_argument(
        "--equity-analyze",
        metavar="CANONICAL_ID",
        help="Analyze one equity instrument and exit (requires TWELVE_DATA_API_KEY, "
             "except with --equity-provider yahoo)",
    )
    parser.add_argument(
        "--equity-watchlist-list",
        action="store_true",
        help="List saved canonical equity IDs in the watchlist and exit",
    )
    parser.add_argument(
        "--equity-watchlist-add",
        metavar="CANONICAL_ID",
        help="Add one canonical equity ID to the watchlist and exit",
    )
    parser.add_argument(
        "--equity-watchlist-remove",
        metavar="CANONICAL_ID",
        help="Remove one canonical equity ID from the watchlist and exit",
    )
    parser.add_argument(
        "--equity-watchlist-scan",
        action="store_true",
        help="Scan and analyze all saved equity watchlist instruments (requires "
             "TWELVE_DATA_API_KEY, except with --equity-provider yahoo)",
    )
    parser.add_argument(
        "--unified-daily-scan",
        action="store_true",
        help="Run unified daily analysis across bounded crypto and saved equity watchlist instruments",
    )
    parser.add_argument(
        "--equity-provider",
        choices=("twelve-data", "yahoo"),
        help="Where --equity-analyze, --equity-watchlist-scan and --unified-daily-scan get "
             "stock prices (default twelve-data). yahoo needs no key and serves XIST only",
    )
    parser.add_argument(
        "--ai-mode",
        choices=("disabled", "shadow"),
        default="disabled",
        help="AI observation of the crypto scan (default disabled). shadow asks the offline "
             "mock, the only provider there is, about each cycle with an entry signal and "
             "records the answer in ai_audit.jsonl beside the ledger. Trades are not affected",
    )
    args = parser.parse_args()
    _check_equity_provider(parser, args)
    if args.ai_mode == "shadow":
        _check_ai_mode(parser, args)  # before anything is opened

    if args.risk_status:
        _require_state_dir(parser)
        _run_risk_status(parser, args)
        return

    if args.unified_daily_scan:
        _run_unified_daily_scan(parser, args)
        return

    if args.equity_search is not None:
        _run_equity_search(parser, args)
        return

    if args.equity_analyze is not None:
        _run_equity_analyze(parser, args)
        return

    if args.equity_watchlist_list:
        _run_equity_watchlist_list(parser, args)
        return

    if args.equity_watchlist_add is not None:
        _run_equity_watchlist_add(parser, args)
        return

    if args.equity_watchlist_remove is not None:
        _run_equity_watchlist_remove(parser, args)
        return

    if args.equity_watchlist_scan:
        _run_equity_watchlist_scan(parser, args)
        return

    _require_state_dir(parser)  # every mode from here on opens the ledger
    cfg = StrategyConfig()
    if args.no_sentiment:
        cfg.enable_sentiment_filter = False
    executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    analyzer = SentimentAnalyzer(cfg)

    # Phase 1: positions are sized by risk (0.5% per trade) and bounded by the
    # gross / directional / open-risk caps, not by the legacy fixed
    # allocation_per_trade margin (which only applies without a risk engine).
    # An entry that cash or a cap leaves too small is skipped.
    risk_cfg = RiskConfig(
        max_risk_per_trade_pct=args.risk_max_per_trade_pct,
        min_planned_risk_share=MIN_PLANNED_RISK_SHARE,
        max_daily_loss_pct=args.risk_max_daily_loss_pct,
        atr_stop_multiplier=args.risk_atr_multiplier,
        take_profit_risk_multiplier=args.risk_tp_multiplier,
        max_portfolio_risk_pct=args.risk_max_portfolio_risk_pct,
        max_gross_exposure_pct=args.risk_max_gross_exposure_pct,
        max_directional_exposure_pct=args.risk_max_directional_exposure_pct,
        max_allocation_per_trade=None,
    )
    risk_engine = RiskEngine(risk_cfg)


    if args.reset:
        try:
            executor.reset()
        except OSError as exc:
            parser.error(f"the portfolio was not reset: {exc}")
        print("Portfolio reset to initial state.")
        return

    # Single MarketDataService reused across scan iterations.
    # Constructed AFTER the reset early-return so reset mode does not
    # initialise market-data infrastructure.
    service = MarketDataService(
        providers={"CCXT_BINANCE": CcxtCryptoProvider()},
        route_policy=DEFAULT_ROUTE_POLICY,
    )

    limit = args.limit if args.limit is not None else CRYPTO_DEFAULT_LIMIT

    if args.report:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, limit,
                                    cfg, service=service)
            for sym, err in errors.items():
                print(f"WARNING: could not refresh {sym} for lookahead analysis: {err}")
        except RuntimeError as e:
            print(f"Could not refresh price data for lookahead analysis ({e}); "
                  f"generating report without post-exit price context.")
            data = {}
        print_eod_report_to_console(executor, data, cfg)
        return

    observer = _shadow_observer() if args.ai_mode == "shadow" else None
    while True:
        try:
            active_syms = list(executor.portfolio.active_positions.keys())
            scan_universe = list(dict.fromkeys(list(args.symbols) + active_syms))
            data, errors = run_scan(scan_universe, args.timeframe, limit,
                                    cfg, service=service)
            from trade_tool.market_data.freshness import classify_crypto_freshness

            freshness_now = datetime.now(timezone.utc)
            freshness_results = {
                sym: classify_crypto_freshness(
                    df, args.timeframe, now=lambda observed=freshness_now: observed
                )
                for sym, df in data.items()
            }


            freshness_by_symbol = {
                sym: result.state.value == "FRESH"
                for sym, result in freshness_results.items()
            }

            sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)
            evaluate_and_trade_all(
                data,
                executor,
                sentiment_data,
                risk_engine=risk_engine,
                timeframe=args.timeframe,
                freshness_by_symbol=freshness_by_symbol,
                trailing_stop=TREND_BREAKOUT,
                entries_enabled=CRYPTO_ENTRIES_ENABLED,
            )
            if not CRYPTO_ENTRIES_ENABLED:
                print(CRYPTO_ENTRIES_DISABLED_NOTICE)

            for sym, is_fresh in freshness_by_symbol.items():
                if not is_fresh:
                    print(
                        f"New entries disabled: {sym} -> "
                        f"{RiskReason.BLOCK_STALE_MARKET_DATA.value} "
                        "(retryable: YES)"
                    )

            # Display requested symbols radar
            display_data = {s: data[s] for s in args.symbols if s in data}
            display_errors = {s: errors[s] for s in args.symbols if s in errors}
            print_radar_summary(display_data, display_errors, executor, sentiment_data, fng)
            if executor.last_decision_plan is not None:
                print_decision_plan_summary(
                    executor.last_decision_plan,
                    audit_error=executor.last_decision_audit_error,
                )

            # Last of all: a slow provider then delays nothing but the next scan.
            if observer is not None:
                line = observer.observe(executor.last_cycle_audit)
                if line:
                    print(line)

        except Exception as e:  # noqa: BLE001 - keep the unattended loop alive

            print(f"ERROR during scan cycle: {e}")

        if not args.loop:
            break
        time.sleep(60)
