"""Terminal / CLI mode — argument parsing and unattended loop orchestration."""

from __future__ import annotations

import argparse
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
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider
from trade_tool.market_data.service import DEFAULT_ROUTE_POLICY, MarketDataService
from trade_tool.pipeline import evaluate_and_trade_all, run_scan
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment


def run_cli() -> None:
    parser = argparse.ArgumentParser(description="Trade Tool — multi-asset long/short terminal mode")
    parser.add_argument("--symbols", nargs="+", default=WATCHLIST, help="Symbols to scan")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, choices=SUPPORTED_TIMEFRAMES)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--loop", action="store_true", help="Keep polling every 60s (run unattended)")
    parser.add_argument("--report", action="store_true", help="Print the End-of-Day report from trades.json and exit")
    parser.add_argument("--reset", action="store_true", help="Reset the simulated portfolio and exit")
    parser.add_argument("--no-sentiment", action="store_true", help="Disable the sentiment entry filter for this run")
    args = parser.parse_args()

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
