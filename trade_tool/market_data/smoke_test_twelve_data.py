"""Safe live smoke-test utility for Twelve Data market data (Gate A).

Provides a focused entry point to test real or mocked Twelve Data BIST (XIST)
market data before relying on Phase 3A analysis.

Pure analysis only: never connects to or executes any trading or portfolio paths.
Never prints, logs, persists, or transmits secrets.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Sequence

from trade_tool.instruments import AssetClass, Instrument, Timeframe
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.diagnostics import diagnose_equity_daily_freshness
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InsufficientDataError,
    InvalidResponseError,
    MarketDataError,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.service import MarketDataService
from trade_tool.market_data.validation import validate_daily_ohlcv


DEFAULT_SMOKE_SYMBOLS: tuple[str, ...] = ("THYAO", "ASELS", "TUPRS")


def _sanitize_error_message(message: str, secret: str | None = None) -> str:
    """Ensure any inadvertent secret string is redacted from diagnostic messages."""
    sanitized = message
    if secret and secret.strip() and secret in sanitized:
        sanitized = sanitized.replace(secret, "[REDACTED_API_KEY]")
    return sanitized


def run_twelve_data_smoke_test(
    api_key: str,
    symbols: Sequence[str] = DEFAULT_SMOKE_SYMBOLS,
    *,
    session=None,
    limit: int = 30,
) -> tuple[bool, list[dict[str, Any]]]:
    """Execute the Gate A Twelve Data BIST smoke test across representative symbols.

    Args:
        api_key: The non-blank Twelve Data API key.
        symbols: Sequence of ticker symbols on BIST (XIST) to evaluate.
        session: Optional injected requests-like session for offline/mock testing.
        limit: Number of daily candles to request (default 30).

    Returns:
        A tuple of (all_passed: bool, results: list[dict[str, Any]]).
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("api_key must be a non-empty, non-whitespace string")

    # Build the official application market-data service
    service: MarketDataService = build_application_market_data_service(
        twelve_data_api_key=api_key,
        twelve_data_session=session,
    )

    all_passed = True
    reports: list[dict[str, Any]] = []

    for sym in symbols:
        sym_clean = sym.strip().upper()
        report: dict[str, Any] = {
            "query": sym_clean,
            "provider_configured": "YES",
            "venue": "XIST",
            "passed": False,
            "error_category": None,
            "error_details": None,
        }

        try:
            # 1. Search / Resolve instrument
            resolved_instrument: Instrument | None = None
            try:
                search_results = service.search_instruments(
                    sym_clean, AssetClass.EQUITY, limit=10
                )
                for res in search_results:
                    if res.instrument.venue == "XIST" and res.instrument.symbol.upper() == sym_clean:
                        resolved_instrument = res.instrument
                        break
            except Exception as search_err:
                # If search endpoint fails or is limited on plan, fall back to direct canonical resolution
                report["search_note"] = f"Search lookup notice: {_sanitize_error_message(str(search_err), api_key)}"

            if resolved_instrument is None:
                # Direct canonical construction for XIST
                resolved_instrument = Instrument.equity(venue="XIST", symbol=sym_clean)

            report["instrument"] = resolved_instrument.symbol
            report["canonical_id"] = resolved_instrument.canonical_id

            # 2. Resolve provider mapping
            provider_inst = service.resolve_provider_instrument(resolved_instrument)
            report["provider_symbol"] = provider_inst.provider_symbol
            report["provider_venue_id"] = provider_inst.provider_venue_id

            # 3. Fetch normalized daily OHLCV
            market_result = service.fetch_ohlcv(
                resolved_instrument, Timeframe("1d"), limit=limit
            )

            # 4. Strict OHLCV schema and price validation
            validate_daily_ohlcv(market_result.candles)

            df = market_result.candles
            report["candle_count"] = len(df)
            report["first_candle_time"] = str(df.index[0])
            report["latest_candle_time"] = str(df.index[-1])
            report["latest_close"] = float(df["close"].iloc[-1])
            report["latest_volume"] = float(df["volume"].iloc[-1])

            # 5. Session and Freshness Diagnostics
            diag = diagnose_equity_daily_freshness(market_result)
            report["freshness"] = diag.freshness
            report["freshness_reason"] = diag.freshness_reason
            report["session_status"] = f"{diag.timezone} ({diag.session_status})"
            report["passed"] = True

        except AuthenticationError as exc:
            all_passed = False
            report["error_category"] = "AuthenticationError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except RateLimitError as exc:
            all_passed = False
            report["error_category"] = "RateLimitError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InstrumentNotFoundError as exc:
            all_passed = False
            report["error_category"] = "InstrumentNotFoundError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except ProviderUnavailableError as exc:
            all_passed = False
            report["error_category"] = "ProviderUnavailableError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except NetworkError as exc:
            all_passed = False
            report["error_category"] = "NetworkError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InvalidResponseError as exc:
            all_passed = False
            report["error_category"] = "InvalidResponseError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InsufficientDataError as exc:
            all_passed = False
            report["error_category"] = "InsufficientDataError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except MarketDataError as exc:
            all_passed = False
            report["error_category"] = type(exc).__name__
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except Exception as exc:
            all_passed = False
            report["error_category"] = type(exc).__name__
            report["error_details"] = _sanitize_error_message(str(exc), api_key)

        reports.append(report)

    return all_passed, reports


def format_smoke_test_report(reports: Sequence[dict[str, Any]]) -> str:
    """Format diagnostic reports into the standard Gate A review template."""
    lines: list[str] = [
        "==================================================",
        "GATE A — TWELVE DATA BIST SMOKE TEST REPORT",
        "==================================================",
    ]

    for rep in reports:
        lines.append(f"Provider configured: {rep.get('provider_configured', 'UNKNOWN')}")
        lines.append(f"Instrument: {rep.get('instrument', rep.get('query', 'UNKNOWN'))}")
        lines.append(f"Canonical ID: {rep.get('canonical_id', 'N/A')}")
        lines.append(f"Venue: {rep.get('venue', 'N/A')}")

        if rep.get("passed"):
            lines.append(f"Candle count: {rep.get('candle_count')}")
            lines.append(f"Latest candle timestamp: {rep.get('latest_candle_time')}")
            lines.append(f"Latest close: {rep.get('latest_close')}")
            lines.append(f"Latest volume: {rep.get('latest_volume')}")
            lines.append(f"Freshness: {rep.get('freshness')}")
            lines.append(f"Session/timezone: {rep.get('session_status')}")
            lines.append("Error category: None")
            lines.append("PASS/FAIL: PASS")
        else:
            lines.append(f"Error category: {rep.get('error_category')}")
            lines.append(f"Error details: {rep.get('error_details')}")
            lines.append("PASS/FAIL: FAIL")

        lines.append("--------------------------------------------------")

    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for running the Twelve Data BIST smoke test."""
    parser = argparse.ArgumentParser(
        description="Gate A smoke test for Twelve Data real BIST equity market data."
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=",".join(DEFAULT_SMOKE_SYMBOLS),
        help="Comma-separated ticker symbols to test on XIST (default: THYAO,ASELS,TUPRS).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=30,
        help="Number of daily candles to request per instrument (default: 30).",
    )
    args = parser.parse_args(argv)

    api_key = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
    if not api_key:
        print(
            "ERROR: TWELVE_DATA_API_KEY is not set or is blank.\n"
            "Please configure the environment variable locally before running this smoke test.\n"
            "Example (PowerShell):\n"
            '    $env:TWELVE_DATA_API_KEY = "YOUR_ACTUAL_KEY"\n'
            "    python -m trade_tool.market_data.smoke_test_twelve_data\n",
            file=sys.stderr,
        )
        return 1

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        print("ERROR: No valid symbols specified.", file=sys.stderr)
        return 1

    print(f"Running Twelve Data smoke test for BIST symbols: {', '.join(symbols)}...")
    all_passed, reports = run_twelve_data_smoke_test(
        api_key=api_key,
        symbols=symbols,
        limit=args.limit,
    )

    output = format_smoke_test_report(reports)
    print(output)

    if all_passed:
        print("\nSUCCESS: All BIST smoke test validations PASSED.")
        return 0
    else:
        print("\nFAILURE: One or more BIST smoke test validations FAILED.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
