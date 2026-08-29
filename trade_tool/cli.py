"""Terminal / CLI mode — argument parsing and unattended loop orchestration."""

from __future__ import annotations

import argparse
import os
import time

from trade_tool.config import (
    DEFAULT_LIMIT,
    DEFAULT_TIMEFRAME,
    STORAGE_PATH,
    SUPPORTED_TIMEFRAMES,
    WATCHLIST,
    StrategyConfig,
)
from trade_tool.display import print_eod_report_to_console, print_radar_summary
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
    if args.limit != DEFAULT_LIMIT:
        conflicts.append("--limit")
    if conflicts:
        parser.error(
            f"{active_flag} cannot be combined with " + ", ".join(conflicts)
        )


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

    api_key = os.environ.get("TWELVE_DATA_API_KEY", "")
    if not api_key.strip():
        parser.error(
            "--equity-analyze requires a nonblank TWELVE_DATA_API_KEY "
            "environment variable"
        )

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
        service = build_application_market_data_service(
            twelve_data_api_key=api_key,
        )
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

    api_key = os.environ.get("TWELVE_DATA_API_KEY", "")
    if not api_key.strip():
        parser.error(
            "--equity-watchlist-scan requires a nonblank TWELVE_DATA_API_KEY "
            "environment variable"
        )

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
        service = build_application_market_data_service(
            twelve_data_api_key=api_key,
        )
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

    api_key = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
    if equity_instruments and not api_key:
        print("NOTICE: TWELVE_DATA_API_KEY is not configured. Equity instruments will be unavailable; proceeding with crypto.")

    service = build_application_market_data_service(
        twelve_data_api_key=api_key if api_key else None
    )
    cfg = StrategyConfig()

    data, errors = run_instrument_scan(
        all_instruments,
        timeframe=Timeframe("1d"),
        limit=args.limit,
        cfg=cfg,
        service=service,
    )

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


def run_cli() -> None:
    parser = argparse.ArgumentParser(description="Trade Tool — multi-asset long/short terminal mode")
    parser.add_argument("--symbols", nargs="+", default=WATCHLIST, help="Symbols to scan")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, choices=SUPPORTED_TIMEFRAMES)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--loop", action="store_true", help="Keep polling every 60s (run unattended)")
    parser.add_argument("--report", action="store_true", help="Print the End-of-Day report from trades.json and exit")
    parser.add_argument("--reset", action="store_true", help="Reset the simulated portfolio and exit")
    parser.add_argument("--no-sentiment", action="store_true", help="Disable the sentiment entry filter for this run")
    parser.add_argument(
        "--equity-search",
        metavar="QUERY",
        help="Search supported equities and exit (requires TWELVE_DATA_API_KEY)",
    )
    parser.add_argument(
        "--equity-analyze",
        metavar="CANONICAL_ID",
        help="Analyze one equity instrument and exit (requires TWELVE_DATA_API_KEY)",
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
        help="Scan and analyze all saved equity watchlist instruments (requires TWELVE_DATA_API_KEY)",
    )
    parser.add_argument(
        "--unified-daily-scan",
        action="store_true",
        help="Run unified daily analysis across bounded crypto and saved equity watchlist instruments",
    )
    args = parser.parse_args()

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

    cfg = StrategyConfig()
    if args.no_sentiment:
        cfg.enable_sentiment_filter = False
    executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    analyzer = SentimentAnalyzer(cfg)

    if args.reset:
        executor.reset()
        print("Portfolio reset to initial state.")
        return

    # Single MarketDataService reused across scan iterations.
    # Constructed AFTER the reset early-return so reset mode does not
    # initialise market-data infrastructure.
    service = MarketDataService(
        providers={"CCXT_BINANCE": CcxtCryptoProvider()},
        route_policy=DEFAULT_ROUTE_POLICY,
    )

    if args.report:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit,
                                    cfg, service=service)
            for sym, err in errors.items():
                print(f"WARNING: could not refresh {sym} for lookahead analysis: {err}")
        except RuntimeError as e:
            print(f"Could not refresh price data for lookahead analysis ({e}); "
                  f"generating report without post-exit price context.")
            data = {}
        print_eod_report_to_console(executor, data, cfg)
        return

    while True:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit,
                                    cfg, service=service)
            sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)
            evaluate_and_trade_all(data, executor, sentiment_data)
            print_radar_summary(data, errors, executor, sentiment_data, fng)
        except Exception as e:  # noqa: BLE001 - keep the unattended loop alive
            print(f"ERROR during scan cycle: {e}")

        if not args.loop:
            break
        time.sleep(60)
