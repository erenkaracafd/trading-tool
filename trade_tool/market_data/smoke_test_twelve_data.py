"""Safe live smoke-test utility for Twelve Data market data (Gate A).

Provides a focused entry point to test real or mocked Twelve Data BIST (XIST)
market data before relying on Phase 3A analysis.

Pure analysis only: never connects to or executes any trading or portfolio paths.
The API key is transmitted exclusively to the configured Twelve Data HTTPS endpoint
via the provider's HTTP Authorization header; it is never printed, never logged,
never persisted to disk, never placed in URL query parameters, and never returned
in diagnostics or exception messages.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any, Sequence

from trade_tool.instruments import AdjustmentPolicy, AssetClass, Instrument, Timeframe
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.diagnostics import (
    EquityDailyFreshnessState,
    diagnose_equity_daily_freshness,
)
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

_APIKEY_HEADER_RE = re.compile(r"(?i)apikey\s+[A-Za-z0-9_\-]+")
_APIKEY_QUERY_RE = re.compile(r"(?i)apikey=[A-Za-z0-9_\-]+")
_AUTH_HEADER_RE = re.compile(r"(?i)Authorization:\s+[^\r\n]+")


def _sanitize_error_message(message: str, secret: str | None = None) -> str:
    """Ensure any inadvertent secret string or authorization header is redacted."""
    sanitized = message
    if secret and secret.strip() and secret in sanitized:
        sanitized = sanitized.replace(secret, "[REDACTED_API_KEY]")
    sanitized = _APIKEY_HEADER_RE.sub("apikey [REDACTED_API_KEY]", sanitized)
    sanitized = _APIKEY_QUERY_RE.sub("apikey=[REDACTED_API_KEY]", sanitized)
    sanitized = _AUTH_HEADER_RE.sub("Authorization: [REDACTED]", sanitized)
    return sanitized


def run_twelve_data_smoke_test(
    api_key: str,
    symbols: Sequence[str] = DEFAULT_SMOKE_SYMBOLS,
    *,
    session=None,
    limit: int = 30,
    now_utc: datetime | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Execute the Gate A Twelve Data BIST smoke test across representative symbols.

    Explicitly requests AdjustmentPolicy.SPLIT_ADJUSTED matching the application
    equity analysis path. Separately reports provider search verification, daily
    OHLCV fetch results, and conservative freshness status.

    Args:
        api_key: The non-blank Twelve Data API key.
        symbols: Sequence of ticker symbols on BIST (XIST) to evaluate.
        session: Optional injected requests-like session for offline/mock testing.
        limit: Number of daily candles to request (default 30).
        now_utc: Optional deterministic evaluation time for freshness diagnostics.
            Defaults to None (evaluates against current UTC time).

    Returns:
        A tuple of (all_passed: bool, results: list[dict[str, Any]]).
        all_passed is True only if ALL requested representative symbols achieve
        verified provider search, successful split-adjusted fetch, schema validation,
        and CURRENT freshness under the conservative template.
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("api_key must be a non-empty, non-whitespace string")

    # Build the application market-data service
    service: MarketDataService = build_application_market_data_service(
        twelve_data_api_key=api_key,
        twelve_data_session=session,
    )

    reports: list[dict[str, Any]] = []
    any_fatal_error = False

    for sym in symbols:
        sym_clean = sym.strip().upper()
        report: dict[str, Any] = {
            "query": sym_clean,
            "provider_configured": "YES",
            "search_status": "NOT_FOUND",
            "search_error_category": None,
            "search_error_details": None,
            "instrument": sym_clean,
            "canonical_id": f"EQUITY:XIST:{sym_clean}",
            "venue": "XIST",
            "provider_mapping": "TWELVE_DATA (unresolved)",
            "adjustment": "SPLIT_ADJUSTED",
            "fetch_mode": "DIRECT_CANONICAL_PROBE",
            "fetch_status": "PENDING",
            "candle_count": 0,
            "first_candle_time": "N/A",
            "latest_candle_time": "N/A",
            "latest_close": 0.0,
            "latest_volume": 0.0,
            "daily_data_status": "INVALID",
            "session_status": "N/A",
            "freshness_assessment": "UNKNOWN",
            "freshness_limitation": "N/A",
            "error_category": None,
            "error_details": None,
            "pass_status": "FAIL",
            "passed": False,
        }

        # 1. Search instrument explicitly via provider search
        resolved_instrument: Instrument | None = None
        try:
            search_results = service.search_instruments(
                sym_clean, AssetClass.EQUITY, limit=10
            )
            for res in search_results:
                if (
                    res.instrument.venue == "XIST"
                    and res.instrument.symbol.upper() == sym_clean
                ):
                    resolved_instrument = res.instrument
                    report["search_status"] = "VERIFIED"
                    break
            if resolved_instrument is None:
                report["search_status"] = "NOT_FOUND"
        except AuthenticationError as exc:
            report["search_status"] = "ERROR"
            report["search_error_category"] = "AuthenticationError"
            report["search_error_details"] = _sanitize_error_message(str(exc), api_key)
            any_fatal_error = True
        except RateLimitError as exc:
            report["search_status"] = "ERROR"
            report["search_error_category"] = "RateLimitError"
            report["search_error_details"] = _sanitize_error_message(str(exc), api_key)
            any_fatal_error = True
        except ProviderUnavailableError as exc:
            report["search_status"] = "ERROR"
            report["search_error_category"] = "ProviderUnavailableError"
            report["search_error_details"] = _sanitize_error_message(str(exc), api_key)
        except Exception as exc:
            report["search_status"] = "ERROR"
            report["search_error_category"] = type(exc).__name__
            report["search_error_details"] = _sanitize_error_message(str(exc), api_key)

        # 2. Select target instrument and fetch mode
        if report["search_status"] == "VERIFIED" and resolved_instrument is not None:
            target_instrument = resolved_instrument
            report["fetch_mode"] = "SEARCH_VERIFIED"
        else:
            # Direct canonical probe for diagnostic coverage (search unverified)
            target_instrument = Instrument.equity(venue="XIST", symbol=sym_clean)
            report["fetch_mode"] = "DIRECT_CANONICAL_PROBE"

        report["instrument"] = target_instrument.symbol
        report["canonical_id"] = target_instrument.canonical_id

        # 3. Resolve provider instrument mapping
        try:
            provider_inst = service.resolve_provider_instrument(target_instrument)
            report["provider_mapping"] = (
                f"{provider_inst.provider} "
                f"(symbol={provider_inst.provider_symbol}, venue_id={provider_inst.provider_venue_id})"
            )
        except Exception as map_err:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = type(map_err).__name__
            report["error_details"] = _sanitize_error_message(str(map_err), api_key)
            any_fatal_error = True
            reports.append(report)
            continue

        # 4. Fetch daily OHLCV with explicit SPLIT_ADJUSTED policy & validate
        try:
            market_result = service.fetch_ohlcv(
                target_instrument,
                Timeframe("1d"),
                limit=limit,
                adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
            )
            validate_daily_ohlcv(market_result.candles)

            df = market_result.candles
            report["fetch_status"] = "SUCCESS"
            report["daily_data_status"] = "VALID"
            report["candle_count"] = len(df)
            report["first_candle_time"] = str(df.index[0])
            report["latest_candle_time"] = str(df.index[-1])
            report["latest_close"] = float(df["close"].iloc[-1])
            report["latest_volume"] = float(df["volume"].iloc[-1])

            # 5. Conservative session and freshness diagnostics
            diag = diagnose_equity_daily_freshness(market_result, now_utc=now_utc)
            report["freshness_assessment"] = diag.freshness_state.value
            report["freshness_limitation"] = diag.limitations
            report["session_status"] = f"{diag.timezone} ({diag.session_status})"

            # Symbol PASS/FAIL semantics:
            # Full PASS requires:
            #   - search_status == VERIFIED
            #   - fetch_status == SUCCESS
            #   - daily_data_status == VALID
            #   - freshness_assessment == CURRENT
            is_search_verified = report["search_status"] == "VERIFIED"
            is_fresh_current = (
                report["freshness_assessment"] == EquityDailyFreshnessState.CURRENT.value
            )

            if is_search_verified and is_fresh_current:
                report["pass_status"] = "PASS"
                report["passed"] = True
            else:
                # Fetch and validation succeeded, but search unverified and/or freshness not CURRENT
                reasons: list[str] = []
                if not is_search_verified:
                    reasons.append("search unverified")
                if not is_fresh_current:
                    reasons.append(f"freshness {report['freshness_assessment']}")
                report["pass_status"] = f"PARTIAL ({', '.join(reasons)})"
                report["passed"] = False

        except AuthenticationError as exc:
            any_fatal_error = True
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "AuthenticationError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except RateLimitError as exc:
            any_fatal_error = True
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "RateLimitError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InstrumentNotFoundError as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "InstrumentNotFoundError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except ProviderUnavailableError as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "ProviderUnavailableError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except NetworkError as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "NetworkError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InvalidResponseError as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "InvalidResponseError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except InsufficientDataError as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = "InsufficientDataError"
            report["error_details"] = _sanitize_error_message(str(exc), api_key)
        except Exception as exc:
            report["fetch_status"] = "FAILURE"
            report["error_category"] = type(exc).__name__
            report["error_details"] = _sanitize_error_message(str(exc), api_key)

        reports.append(report)

    # Gate A overall verification assessment:
    # Requires every requested representative symbol to achieve full PASS.
    all_symbols_passed = bool(
        reports and all(r.get("passed") is True for r in reports)
    )
    return all_symbols_passed, reports


def format_smoke_test_report(
    reports: Sequence[dict[str, Any]], overall_passed: bool
) -> str:
    """Format diagnostic reports into the standard Gate A review template."""
    lines: list[str] = [
        "==================================================",
        "GATE A — TWELVE DATA BIST SMOKE TEST REPORT",
        "==================================================",
    ]

    has_fatal_failure = any(
        rep.get("fetch_status") != "SUCCESS"
        or rep.get("daily_data_status") != "VALID"
        or rep.get("search_error_category") in ("AuthenticationError", "RateLimitError")
        for rep in reports
    )

    for rep in reports:
        lines.append(f"Provider configured: {rep.get('provider_configured', 'UNKNOWN')}")
        lines.append(f"Query: {rep.get('query', 'UNKNOWN')}")
        lines.append(f"Search status: {rep.get('search_status')}")
        if rep.get("search_error_category"):
            lines.append(f"Search error category: {rep.get('search_error_category')}")
        lines.append(f"Instrument: {rep.get('instrument', 'UNKNOWN')}")
        lines.append(f"Canonical ID: {rep.get('canonical_id', 'N/A')}")
        lines.append(f"Venue: {rep.get('venue', 'N/A')}")
        lines.append(f"Provider mapping: {rep.get('provider_mapping')}")
        lines.append(f"Adjustment: {rep.get('adjustment', 'SPLIT_ADJUSTED')}")
        lines.append(f"Fetch mode: {rep.get('fetch_mode')}")
        lines.append(f"Fetch status: {rep.get('fetch_status')}")

        if rep.get("fetch_status") == "SUCCESS":
            lines.append(f"Candle count: {rep.get('candle_count')}")
            lines.append(f"First candle timestamp: {rep.get('first_candle_time')}")
            lines.append(f"Latest candle timestamp: {rep.get('latest_candle_time')}")
            lines.append(f"Latest close: {rep.get('latest_close')}")
            lines.append(f"Latest volume: {rep.get('latest_volume')}")
            lines.append(f"Daily-data status: {rep.get('daily_data_status')}")
            lines.append(f"Session status: {rep.get('session_status')}")
            lines.append(f"Freshness assessment: {rep.get('freshness_assessment')}")
            lines.append(f"Freshness limitation: {rep.get('freshness_limitation')}")
            lines.append("Error category: None")
        else:
            lines.append(f"Daily-data status: {rep.get('daily_data_status')}")
            lines.append(f"Error category: {rep.get('error_category')}")
            lines.append(f"Error details: {rep.get('error_details')}")

        lines.append(f"PASS/FAIL: {rep.get('pass_status')}")
        lines.append("--------------------------------------------------")

    if overall_passed:
        lines.append(
            "OVERALL GATE A ASSESSMENT: PASS "
            "(All requested representative symbols verified with split-adjusted daily data and CURRENT freshness)"
        )
    elif not has_fatal_failure and reports:
        lines.append(
            "OVERALL GATE A ASSESSMENT: PARTIAL "
            "(Data fetched, but one or more symbols lack search verification or CURRENT freshness - review required)"
        )
    else:
        lines.append(
            "OVERALL GATE A ASSESSMENT: FAIL "
            "(One or more symbols failed data fetch, validation, or authentication)"
        )
    lines.append("==================================================")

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

    output = format_smoke_test_report(reports, all_passed)
    print(output)

    if all_passed:
        print("\nSUCCESS: Gate A BIST market data smoke test PASSED.")
        return 0
    else:
        # Check if partial or fatal fail
        has_fatal_failure = any(
            rep.get("fetch_status") != "SUCCESS"
            or rep.get("daily_data_status") != "VALID"
            or rep.get("search_error_category") in ("AuthenticationError", "RateLimitError")
            for rep in reports
        )
        if not has_fatal_failure and reports:
            print(
                "\nNOTICE: Gate A BIST smoke test completed with PARTIAL status (review required).",
                file=sys.stderr,
            )
        else:
            print(
                "\nFAILURE: Gate A BIST smoke test FAILED.",
                file=sys.stderr,
            )
        return 1


if __name__ == "__main__":
    sys.exit(main())
