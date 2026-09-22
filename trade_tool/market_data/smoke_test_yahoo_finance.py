"""Bounded, analysis-only Yahoo XIST live evidence; never clears Gate A."""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from typing import Any, Sequence

from trade_tool.instruments import AdjustmentPolicy, Timeframe, instrument_from_canonical_id
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.diagnostics import (
    EquityDailyFreshnessState, diagnose_equity_daily_freshness,
)
from trade_tool.market_data.provider import InvalidResponseError, MarketDataError
from trade_tool.market_data.validation import validate_daily_ohlcv


_CANONICAL_IDS = ("EQUITY:XIST:THYAO", "EQUITY:XIST:ASELS", "EQUITY:XIST:TUPRS")


def run_yahoo_finance_smoke_test(*, ticker_factory=None, limit: int = 300,
                                now_utc: datetime | None = None
                                ) -> tuple[bool, list[dict[str, Any]]]:
    """Require all three symbols, exactly 300 validated candles and CURRENT diagnostics.

    Classified provider failures are reported per symbol. Programming errors
    propagate. Freshness uses the existing conservative weekday session template,
    which is not an authoritative exchange holiday/half-day calendar.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit != 300:
        raise ValueError("This representative smoke test requires limit=300")
    service = build_application_market_data_service(
        xist_equity_provider="YAHOO_FINANCE", yahoo_ticker_factory=ticker_factory,
    )
    reports = []
    for canonical_id in _CANONICAL_IDS:
        instrument = instrument_from_canonical_id(canonical_id)
        report = {
            "canonical_id": canonical_id, "provider": "YAHOO_FINANCE",
            "adjustment": "SPLIT_ADJUSTED", "timeframe": "1d", "requested_limit": limit,
            "fetch_status": "FAILURE", "daily_data_status": "INVALID",
            "candle_count": 0, "freshness_assessment": "UNKNOWN",
            "error_category": None, "error_details": None, "passed": False,
        }
        try:
            pi = service.resolve_provider_instrument(instrument)
            report["provider_symbol"] = pi.provider_symbol
            report["provider_venue_id"] = pi.provider_venue_id
            result = service.fetch_ohlcv(instrument, Timeframe("1d"), limit=limit,
                                        adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
            try:
                validate_daily_ohlcv(result.candles)
            except (ValueError, TypeError) as exc:
                raise InvalidResponseError("Smoke received invalid daily OHLCV") from exc
            if len(result.candles) != limit:
                raise InvalidResponseError("Smoke requires exactly 300 daily candles")
            diag = diagnose_equity_daily_freshness(result, now_utc=now_utc)
            report.update(
                fetch_status="SUCCESS", daily_data_status="VALID",
                candle_count=len(result.candles), first_candle_time=str(result.candles.index[0]),
                latest_candle_time=str(result.candles.index[-1]),
                latest_close=float(result.candles.close.iloc[-1]),
                latest_volume=float(result.candles.volume.iloc[-1]),
                freshness_assessment=diag.freshness_state.value,
                session_diagnostics=diag.to_dict(),
                passed=diag.freshness_state == EquityDailyFreshnessState.CURRENT,
            )
            if not report["passed"]:
                report["error_category"] = "FreshnessError"
                report["error_details"] = diag.freshness_reason
        except MarketDataError as exc:
            report["error_category"] = type(exc).__name__
            report["error_details"] = str(exc)
        reports.append(report)
    return all(report["passed"] for report in reports), reports


def format_smoke_test_report(reports: Sequence[dict[str, Any]], overall_passed: bool) -> str:
    return "\n".join([
        "YAHOO FINANCE XIST SMOKE TEST", json.dumps(list(reports), indent=2),
        f"OVERALL: {'PASS' if overall_passed else 'FAIL'}",
        "Gate A NOT CLEARED; #132 owns final representative-universe disposition.",
    ])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yahoo XIST 300-candle representative live smoke")
    parser.add_argument("--limit", type=int, choices=(300,), default=300)
    args = parser.parse_args(argv)
    passed, reports = run_yahoo_finance_smoke_test(limit=args.limit)
    print(format_smoke_test_report(reports, passed))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
