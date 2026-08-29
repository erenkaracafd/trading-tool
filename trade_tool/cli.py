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
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment


def _sanitize_cli_error(error: object, api_key: str) -> str:
    """Return a visible error message without exposing the configured key."""
    message = str(error)
    for secret_value in (api_key, api_key.strip()):
        if secret_value:
            message = message.replace(secret_value, "[REDACTED]")
    return message


def _run_equity_search(parser: argparse.ArgumentParser, args) -> None:
    """Run the isolated, read-only equity discovery mode."""
    query = args.equity_search
    if not query.strip():
        parser.error("--equity-search QUERY must not be blank")

    conflicts = []
    if getattr(args, "equity_analyze", None) is not None:
        conflicts.append("--equity-analyze")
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
            "--equity-search cannot be combined with " + ", ".join(conflicts)
        )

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

    conflicts = []
    if getattr(args, "equity_search", None) is not None:
        conflicts.append("--equity-search")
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
            "--equity-analyze cannot be combined with " + ", ".join(conflicts)
        )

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
    args = parser.parse_args()

    if args.equity_search is not None:
        _run_equity_search(parser, args)
        return

    if args.equity_analyze is not None:
        _run_equity_analyze(parser, args)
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
