"""Offline unit and integration tests for Gate A BIST market data preparation (Issue #132).

Zero live network calls, zero real API keys. Tests all validation, conservative session
diagnostics, error translation, secret protection, keyless behavior, and smoke-test utilities.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime, time as dt_time, timedelta, timezone
from unittest.mock import MagicMock
import numpy as np
import pandas as pd
import pytest
import requests

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data import (
    EquityDailyDiagnostics,
    EquityDailyFreshnessState,
    ProviderHealthStatus,
    diagnose_equity_daily_freshness,
    run_twelve_data_smoke_test,
    validate_daily_ohlcv,
)
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InsufficientDataError,
    InvalidResponseError,
    MarketDataResult,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
)
from trade_tool.market_data.providers.twelve_data import TwelveDataProvider
from trade_tool.market_data.smoke_test_twelve_data import (
    _sanitize_error_message,
    format_smoke_test_report,
    main,
)


# ===========================================================================
# Helpers for building valid/invalid test DataFrames
# ===========================================================================

def _make_valid_daily_df(n: int = 10, start_date: str = "2026-08-01") -> pd.DataFrame:
    """Construct a strictly valid normalized daily OHLCV DataFrame."""
    dates = pd.date_range(start=start_date, periods=n, freq="D", tz="UTC")
    data = {
        "open": [100.0 + i for i in range(n)],
        "high": [105.0 + i for i in range(n)],
        "low": [98.0 + i for i in range(n)],
        "close": [102.0 + i for i in range(n)],
        "volume": [1000.0 * (i + 1) for i in range(n)],
    }
    return pd.DataFrame(data, index=dates)


def _make_mock_response(status_code: int = 200, json_data: dict | list | None = None) -> MagicMock:
    """Construct a mock requests.Response."""
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else {}
    if status_code >= 400:
        http_err = requests.exceptions.HTTPError(f"HTTP {status_code}")
        resp.raise_for_status.side_effect = http_err
    else:
        resp.raise_for_status.return_value = None
    return resp


# ===========================================================================
# 1-3. Secret Handling & Keyless Mode
# ===========================================================================

class TestSecretManagementAndKeylessMode:
    def test_missing_api_key_builds_valid_crypto_only_service(self):
        service = build_application_market_data_service(twelve_data_api_key=None)
        assert "CCXT_BINANCE" in service._providers
        assert "TWELVE_DATA" not in service._providers

        # Crypto instrument resolves normally
        crypto_inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC", base_currency="BTC", quote_currency="USDT", market_type=MarketType.SPOT
        )
        pi = service.resolve_provider_instrument(crypto_inst)
        assert pi.provider == "CCXT_BINANCE"

        # Equity instrument fails closed (no route)
        equity_inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(InstrumentNotFoundError, match="(?i)no route for instrument"):
            service.resolve_provider_instrument(equity_inst)

    def test_blank_api_key_yields_crypto_only_service(self):
        for blank in ("", "   ", "\t\n"):
            service = build_application_market_data_service(twelve_data_api_key=blank)
            assert "TWELVE_DATA" not in service._providers

    def test_provider_rejects_missing_or_blank_key_at_construction(self):
        with pytest.raises(ValueError, match="api_key must be a non-empty, non-whitespace string"):
            TwelveDataProvider("")
        with pytest.raises(ValueError, match="api_key must be a non-empty, non-whitespace string"):
            TwelveDataProvider("   ")

    def test_key_never_exposed_in_repr_or_error_messages(self):
        secret = "secret-twelve-data-key-99999"
        provider = TwelveDataProvider(secret)

        # Repr does not contain secret
        assert secret not in repr(provider)

        # Mock 401 error response
        session = MagicMock()
        session.get.return_value = _make_mock_response(401, {"code": 401, "message": "Invalid API key"})
        provider._session = session

        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        pi = ProviderInstrument(
            instrument=inst,
            provider="TWELVE_DATA",
            provider_symbol="THYAO",
            provider_venue_id="BIST",
        )

        with pytest.raises(AuthenticationError) as exc_info:
            provider.fetch_ohlcv(pi, Timeframe("1d"))

        # Secret not in exception text
        assert secret not in str(exc_info.value)
        assert "Twelve Data rejected the API key" in str(exc_info.value)

    def test_smoke_test_rejects_missing_key_cleanly(self):
        with pytest.raises(ValueError, match="api_key must be a non-empty, non-whitespace string"):
            run_twelve_data_smoke_test("")

    def test_documented_module_command_is_warning_free_when_unconfigured(self):
        env = os.environ.copy()
        env.pop("TWELVE_DATA_API_KEY", None)

        result = subprocess.run(
            [sys.executable, "-m", "trade_tool.market_data.smoke_test_twelve_data"],
            capture_output=True,
            check=False,
            env=env,
            text=True,
        )

        assert result.returncode == 1
        assert "TWELVE_DATA_API_KEY is not set or is blank" in result.stderr
        assert "RuntimeWarning" not in result.stderr


# ===========================================================================
# 4-6. Provider Resolution & Search Normalization (XIST)
# ===========================================================================

class TestProviderResolutionAndSearch:
    def test_configured_path_registers_twelve_data(self):
        service = build_application_market_data_service(twelve_data_api_key="valid-dummy-key")
        assert "TWELVE_DATA" in service._providers
        assert "CCXT_BINANCE" in service._providers

        # XIST equity resolves to TWELVE_DATA
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        pi = service.resolve_provider_instrument(inst)
        assert pi.provider == "TWELVE_DATA"
        assert pi.provider_symbol == "THYAO"
        assert pi.provider_venue_id == "BIST"

    def test_representative_xist_search_normalization(self):
        session = MagicMock()
        search_data = {
            "status": "ok",
            "data": [
                {
                    "symbol": "THYAO",
                    "instrument_name": "Turk Hava Yollari",
                    "exchange": "BIST",
                    "mic_code": "XIST",
                    "currency": "TRY",
                    "instrument_type": "Common Stock",
                },
                {
                    "symbol": "ASELS",
                    "instrument_name": "Aselsan Elektronik",
                    "exchange": "BIST",
                    "mic_code": "XIST",
                    "currency": "TRY",
                    "instrument_type": "Common Stock",
                },
                {
                    # Non-common stock or non-supported venue should be filtered out
                    "symbol": "FAKE",
                    "instrument_name": "Fake ETF",
                    "exchange": "BIST",
                    "mic_code": "XIST",
                    "instrument_type": "ETF",
                },
            ],
        }
        session.get.return_value = _make_mock_response(200, search_data)
        service = build_application_market_data_service(
            twelve_data_api_key="valid-dummy-key",
            twelve_data_session=session,
        )

        results = service.search_instruments("THYAO", AssetClass.EQUITY)
        assert len(results) == 2
        symbols = [r.instrument.symbol for r in results]
        assert "THYAO" in symbols
        assert "ASELS" in symbols
        assert "FAKE" not in symbols

        # Canonical identity verified
        for r in results:
            assert r.instrument.asset_class == AssetClass.EQUITY
            assert r.instrument.venue == "XIST"
            assert r.instrument.canonical_id.startswith("EQUITY:XIST:")


# ===========================================================================
# 7-13. Daily OHLCV Validation
# ===========================================================================

class TestDailyOHLCVValidation:
    def test_valid_daily_df_passes(self):
        df = _make_valid_daily_df(15)
        # Should execute without error
        validate_daily_ohlcv(df)

    def test_empty_dataframe_rejected(self):
        empty_df = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        with pytest.raises(ValueError, match="candles DataFrame must not be empty"):
            validate_daily_ohlcv(empty_df)

    def test_missing_column_rejected(self):
        df = _make_valid_daily_df(5).drop(columns=["volume"])
        with pytest.raises(ValueError, match="candles missing required columns:.*volume"):
            validate_daily_ohlcv(df)

    def test_naive_index_rejected(self):
        df = _make_valid_daily_df(5)
        df.index = df.index.tz_localize(None)
        with pytest.raises(ValueError, match="candles index must be a timezone-aware UTC DatetimeIndex"):
            validate_daily_ohlcv(df)

    def test_unordered_timestamps_rejected(self):
        df = _make_valid_daily_df(5)
        shuffled_index = [df.index[1], df.index[0], df.index[2], df.index[3], df.index[4]]
        df.index = pd.DatetimeIndex(shuffled_index)
        with pytest.raises(ValueError, match="candles index must be sorted ascending by timestamp"):
            validate_daily_ohlcv(df)

    def test_duplicate_timestamps_rejected(self):
        df = _make_valid_daily_df(5)
        duplicated_index = [df.index[0], df.index[0], df.index[2], df.index[3], df.index[4]]
        df.index = pd.DatetimeIndex(duplicated_index)
        with pytest.raises(ValueError, match="candles index must not contain duplicate timestamps"):
            validate_daily_ohlcv(df)

    def test_nan_values_rejected(self):
        df = _make_valid_daily_df(5)
        df.iloc[2, df.columns.get_loc("close")] = np.nan
        with pytest.raises(ValueError, match="Column 'close' contains NaN or missing values"):
            validate_daily_ohlcv(df)

    def test_inf_values_rejected(self):
        df = _make_valid_daily_df(5)
        df.iloc[1, df.columns.get_loc("high")] = np.inf
        with pytest.raises(ValueError, match="Column 'high' contains infinite values"):
            validate_daily_ohlcv(df)

    def test_negative_or_zero_price_rejected(self):
        df_zero = _make_valid_daily_df(5)
        df_zero.iloc[0, df_zero.columns.get_loc("low")] = 0.0
        with pytest.raises(ValueError, match="prices must be strictly positive"):
            validate_daily_ohlcv(df_zero)

        df_neg = _make_valid_daily_df(5)
        df_neg.iloc[0, df_neg.columns.get_loc("open")] = -5.0
        with pytest.raises(ValueError, match="prices must be strictly positive"):
            validate_daily_ohlcv(df_neg)

    def test_negative_volume_rejected(self):
        df = _make_valid_daily_df(5)
        df.iloc[3, df.columns.get_loc("volume")] = -100.0
        with pytest.raises(ValueError, match="Volume must be non-negative"):
            validate_daily_ohlcv(df)

    def test_ohlc_invariants_rejected(self):
        # High lower than Open
        df = _make_valid_daily_df(5)
        df.iloc[0, df.columns.get_loc("high")] = 90.0
        with pytest.raises(ValueError, match="OHLC invariant violation"):
            validate_daily_ohlcv(df)

        # Low higher than Close
        df2 = _make_valid_daily_df(5)
        df2.iloc[0, df2.columns.get_loc("low")] = 110.0
        with pytest.raises(ValueError, match="OHLC invariant violation"):
            validate_daily_ohlcv(df2)


# ===========================================================================
# 14-18. Error Mapping & Fail-Closed Behavior
# ===========================================================================

class TestErrorMappingAndFailClosed:
    def _create_service_with_error(self, status_code: int, payload: dict):
        session = MagicMock()
        session.get.return_value = _make_mock_response(status_code, payload)
        return build_application_market_data_service(
            twelve_data_api_key="test-key",
            twelve_data_session=session,
        )

    def test_authentication_error_mapping(self):
        service = self._create_service_with_error(401, {"code": 401, "message": "Invalid API key"})
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(AuthenticationError, match="Twelve Data rejected the API key"):
            service.fetch_ohlcv(inst, Timeframe("1d"))

    def test_plan_access_forbidden_403_mapping(self):
        service = self._create_service_with_error(403, {"code": 403, "message": "Plan does not include BIST"})
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(ProviderUnavailableError, match="plan does not grant access"):
            service.fetch_ohlcv(inst, Timeframe("1d"))

    def test_rate_limit_error_mapping_429_and_400_credits(self):
        # 429
        service_429 = self._create_service_with_error(429, {"code": 429, "message": "Rate limit reached"})
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(RateLimitError, match="rate limit exceeded"):
            service_429.fetch_ohlcv(inst, Timeframe("1d"))

        # 400 credit exhaustion
        service_400 = self._create_service_with_error(400, {"code": 400, "message": "You have run out of API credits"})
        with pytest.raises(RateLimitError, match="credits are exhausted"):
            service_400.fetch_ohlcv(inst, Timeframe("1d"))

    def test_instrument_not_found_404_mapping(self):
        service = self._create_service_with_error(404, {"code": 404, "message": "Symbol not found"})
        inst = Instrument.equity(venue="XIST", symbol="UNKNOWNSYMBOL")
        with pytest.raises(InstrumentNotFoundError, match="could not find the requested instrument"):
            service.fetch_ohlcv(inst, Timeframe("1d"))

    def test_network_error_mapping(self):
        session = MagicMock()
        session.get.side_effect = requests.exceptions.ConnectionError("Connection refused")
        service = build_application_market_data_service(
            twelve_data_api_key="test-key",
            twelve_data_session=session,
        )
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(NetworkError, match="Failed to reach the Twelve Data API"):
            service.fetch_ohlcv(inst, Timeframe("1d"))

    def test_no_silent_fallback_to_crypto_provider(self):
        service = self._create_service_with_error(500, {"code": 500, "message": "Internal error"})
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        with pytest.raises(ProviderUnavailableError):
            service.fetch_ohlcv(inst, Timeframe("1d"))


# ===========================================================================
# 19-20. Crypto Path Unaffected & No Execution Side Effects
# ===========================================================================

class TestCryptoIndependenceAndNoSideEffects:
    def test_crypto_path_unaffected_when_twelve_data_is_configured(self):
        fetcher = MagicMock()
        idx = pd.date_range("2026-08-01", periods=2, freq="1h", tz="UTC")
        fetcher.fetch_ohlcv.return_value = pd.DataFrame(
            {
                "open": [10000.0, 10050.0],
                "high": [10100.0, 10150.0],
                "low": [9900.0, 10000.0],
                "close": [10050.0, 10100.0],
                "volume": [150.0, 120.0],
            },
            index=idx,
        )
        service = build_application_market_data_service(
            twelve_data_api_key="test-key",
            ccxt_fetcher=fetcher,
        )
        crypto_inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC", base_currency="BTC", quote_currency="USDT", market_type=MarketType.SPOT
        )
        result = service.fetch_ohlcv(crypto_inst, Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"
        assert len(result.candles) == 2

    def test_smoke_test_has_zero_execution_side_effects(self, tmp_path, monkeypatch):
        trades_file = tmp_path / "trades.json"
        monkeypatch.setenv("STORAGE_PATH", str(trades_file))

        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        candle_date_str = "2026-09-02"
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": candle_date_str, "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert len(reports) == 1
        assert not trades_file.exists()


# ===========================================================================
# 21. Smoke-Test Output Redacts Secrets & No Credential Leakage
# ===========================================================================

class TestSmokeTestSecretRedaction:
    def test_smoke_test_error_redacts_api_key(self):
        secret_key = "super-secret-key-12345"
        session = MagicMock()
        session.get.return_value = _make_mock_response(
            400, {"code": 400, "message": f"Bad request for key {secret_key}"}
        )

        passed, reports = run_twelve_data_smoke_test(
            api_key=secret_key,
            symbols=["THYAO"],
            session=session,
        )

        assert passed is False
        report = reports[0]
        details = str(report.get("error_details"))
        assert secret_key not in details
        if "Bad request" in details:
            assert "[REDACTED_API_KEY]" in details

    def test_formatted_report_does_not_contain_api_key_or_auth_headers(self):
        secret_key = "sensitive-api-token-888"
        reports = [
            {
                "provider_configured": "YES",
                "query": "THYAO",
                "search_status": "ERROR",
                "search_error_category": "NetworkError",
                "search_error_details": f"Failed request with apikey {secret_key} and Authorization: apikey {secret_key}",
                "instrument": "THYAO",
                "canonical_id": "EQUITY:XIST:THYAO",
                "venue": "XIST",
                "provider_mapping": "TWELVE_DATA (symbol=THYAO, venue_id=BIST)",
                "adjustment": "SPLIT_ADJUSTED",
                "fetch_mode": "DIRECT_CANONICAL_PROBE",
                "fetch_status": "FAILURE",
                "daily_data_status": "INVALID",
                "error_category": "NetworkError",
                "error_details": _sanitize_error_message(f"apikey={secret_key}", secret_key),
                "pass_status": "FAIL",
                "passed": False,
            }
        ]

        formatted = format_smoke_test_report(reports, overall_passed=False)
        assert secret_key not in formatted
        assert "Authorization: apikey" not in formatted
        assert f"apikey={secret_key}" not in formatted
        assert "[REDACTED" in formatted


# ===========================================================================
# 22. Session / Freshness Diagnostics Deterministic Tests
# ===========================================================================

class TestSessionAndFreshnessDiagnostics:
    def _create_mock_result(self, last_candle_date: str, venue: str = "XIST") -> MarketDataResult:
        inst = Instrument.equity(venue=venue, symbol="THYAO")
        dates = pd.date_range(start="2026-08-01", end=last_candle_date, freq="D", tz="UTC")
        n = len(dates)
        df = pd.DataFrame(
            {
                "open": [100.0] * n,
                "high": [105.0] * n,
                "low": [95.0] * n,
                "close": [102.0] * n,
                "volume": [1000.0] * n,
            },
            index=dates,
        )
        return MarketDataResult(
            instrument=inst,
            timeframe=Timeframe("1d"),
            candles=df,
            source="TWELVE_DATA",
            requested_at=datetime(2026, 9, 2, 12, 0, 0, tzinfo=timezone.utc),
            received_at=datetime(2026, 9, 2, 12, 0, 1, tzinfo=timezone.utc),
            last_candle_time=dates[-1].to_pydatetime(),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )

    def test_monday_during_session_with_friday_candle_is_current(self):
        result = self._create_mock_result("2026-08-28", venue="XIST")
        monday_session_now = datetime(2026, 8, 31, 11, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=monday_session_now)
        assert diag.is_session_open is True
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT
        assert "matches previous completed trading session" in diag.freshness_reason

    def test_tuesday_during_session_with_monday_candle_is_current(self):
        result = self._create_mock_result("2026-08-31", venue="XIST")
        tuesday_session_now = datetime(2026, 9, 1, 11, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=tuesday_session_now)
        assert diag.is_session_open is True
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT
        assert "matches previous completed trading session" in diag.freshness_reason

    def test_wednesday_during_session_with_tuesday_candle_is_current(self):
        result = self._create_mock_result("2026-09-01", venue="XIST")
        wednesday_session_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=wednesday_session_now)
        assert diag.is_session_open is True
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT
        assert "matches previous completed trading session" in diag.freshness_reason

    def test_pre_market_hours_uses_previous_trading_day(self):
        result = self._create_mock_result("2026-09-01", venue="XIST")
        pre_market_now = datetime(2026, 9, 2, 5, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=pre_market_now)
        assert diag.is_session_open is False
        assert "Pre-market" in diag.session_status
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT

    def test_weekend_with_friday_candle_is_current(self):
        result = self._create_mock_result("2026-08-28", venue="XIST")
        sunday_now = datetime(2026, 8, 30, 12, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=sunday_now)
        assert diag.is_session_open is False
        assert "Weekend" in diag.session_status
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT
        assert "matches last completed weekday session" in diag.freshness_reason

    def test_after_close_with_previous_session_candle_is_current(self):
        result = self._create_mock_result("2026-08-31", venue="XIST")
        post_market_now = datetime(2026, 9, 1, 17, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=post_market_now)
        assert diag.is_session_open is False
        assert "Post-market" in diag.session_status
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT
        assert "provider EOD candle publication may be pending" in diag.freshness_reason

    def test_multiple_expected_sessions_behind_is_possibly_stale(self):
        result = self._create_mock_result("2026-08-27", venue="XIST")
        wednesday_session_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)

        diag = diagnose_equity_daily_freshness(result, now_utc=wednesday_session_now)
        assert diag.freshness_state == EquityDailyFreshnessState.POSSIBLY_STALE
        assert "expected weekday session(s) behind" in diag.freshness_reason

    def test_limitations_explicitly_acknowledges_holidays_and_templates(self):
        result = self._create_mock_result("2026-08-28", venue="XIST")
        diag = diagnose_equity_daily_freshness(
            result, now_utc=datetime(2026, 8, 28, 12, 0, 0, tzinfo=timezone.utc)
        )
        assert "Exchange holidays, half-days, exceptional closures" in diag.limitations
        assert "not exchange-calendar authoritative" in diag.limitations

    def test_utc_to_istanbul_date_boundary_regression(self):
        # Sunday 2026-09-06 22:30:00 UTC is Monday 2026-09-07 01:30:00 in Europe/Istanbul.
        # In Istanbul local time, it is Monday Pre-market. The expected completed trading session is Friday 2026-09-04.
        now_utc = datetime(2026, 9, 6, 22, 30, 0, tzinfo=timezone.utc)
        result_friday = self._create_mock_result("2026-09-04", venue="XIST")
        diag = diagnose_equity_daily_freshness(result_friday, now_utc=now_utc)
        assert diag.timezone == "Europe/Istanbul"
        assert "2026-09-07" in diag.venue_local_time
        assert "Pre-market" in diag.session_status
        assert diag.expected_completed_session_date == "2026-09-04"
        assert diag.freshness_state == EquityDailyFreshnessState.CURRENT

    def test_unknown_venue_session_yields_unknown_state(self):
        inst = Instrument.equity(venue="UNKNOWNVENUE", symbol="XYZ")
        dates = pd.date_range("2026-08-01", periods=2, freq="D", tz="UTC")
        df = pd.DataFrame(
            {"open": [10.0, 11.0], "high": [12.0, 13.0], "low": [9.0, 10.0], "close": [11.0, 12.0], "volume": [100.0, 200.0]},
            index=dates,
        )
        res = MarketDataResult(
            instrument=inst,
            timeframe=Timeframe("1d"),
            candles=df,
            source="TEST",
            requested_at=datetime(2026, 9, 2, 12, 0, 0, tzinfo=timezone.utc),
            received_at=datetime(2026, 9, 2, 12, 0, 1, tzinfo=timezone.utc),
            last_candle_time=dates[-1].to_pydatetime(),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )
        diag = diagnose_equity_daily_freshness(res)
        assert diag.freshness_state == EquityDailyFreshnessState.UNKNOWN
        assert "No session template found" in diag.freshness_reason


# ===========================================================================
# 23. Smoke Test Split-Adjusted Policy & Truthful Assessment
# ===========================================================================

class TestSmokeTestSplitAdjustedAndFreshnessRules:
    def test_smoke_test_explicitly_requests_split_adjusted(self):
        captured_params = {}
        session = MagicMock()
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                params = kwargs.get("params", {})
                captured_params.update(params)
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert captured_params.get("adjust") == "splits"
        assert reports[0]["adjustment"] == "SPLIT_ADJUSTED"

    def test_no_silent_raw_fallback_when_split_adjusted_fails(self):
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                # Twelve data rejects split adjustment on user's plan
                return _make_mock_response(400, {
                    "code": 400,
                    "message": "Parameter 'adjust=splits' is not supported on your plan for exchange BIST",
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
        )

        assert passed is False
        assert reports[0]["fetch_status"] == "FAILURE"
        assert reports[0]["pass_status"] == "FAIL"
        assert reports[0]["error_category"] == "InvalidResponseError"
        assert "Twelve Data rejected the request parameters" in reports[0]["error_details"]

    def test_verified_success_valid_current_yields_pass(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is True
        assert reports[0]["search_status"] == "VERIFIED"
        assert reports[0]["fetch_status"] == "SUCCESS"
        assert reports[0]["daily_data_status"] == "VALID"
        assert reports[0]["freshness_assessment"] == "CURRENT"
        assert reports[0]["pass_status"] == "PASS"
        assert reports[0]["passed"] is True

    def test_verified_success_valid_possibly_stale_yields_partial(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        stale_str = "2026-08-20"
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": stale_str, "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert reports[0]["search_status"] == "VERIFIED"
        assert reports[0]["fetch_status"] == "SUCCESS"
        assert reports[0]["daily_data_status"] == "VALID"
        assert reports[0]["freshness_assessment"] == "POSSIBLY_STALE"
        assert "PARTIAL" in reports[0]["pass_status"]
        assert reports[0]["passed"] is False

    def test_verified_success_valid_unknown_freshness_yields_partial(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        future_str = "2026-09-10"
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": future_str, "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert reports[0]["search_status"] == "VERIFIED"
        assert reports[0]["freshness_assessment"] == "UNKNOWN"
        assert "PARTIAL" in reports[0]["pass_status"]
        assert reports[0]["passed"] is False

    def test_verified_success_invalid_ohlcv_yields_fail(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                # High (90.0) is lower than Open (100.0) -> OHLC violation
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "90.0", "low": "85.0", "close": "95.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert reports[0]["fetch_status"] == "FAILURE"
        assert reports[0]["daily_data_status"] == "INVALID"
        assert reports[0]["pass_status"] == "FAIL"
        assert reports[0]["error_category"] == "ValueError"

    def test_all_pass_yields_overall_pass(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                # Return match for whatever symbol is queried
                params = kwargs.get("params", {})
                sym = params.get("symbol", "THYAO")
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": sym,
                            "instrument_name": f"{sym} Corp",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO", "ASELS", "TUPRS"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is True
        assert len(reports) == 3
        assert all(r["pass_status"] == "PASS" for r in reports)
        report_text = format_smoke_test_report(reports, overall_passed=passed)
        assert "OVERALL GATE A ASSESSMENT: PASS" in report_text

    def test_mixed_pass_and_partial_yields_overall_partial(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                params = kwargs.get("params", {})
                sym = params.get("symbol", "")
                if sym == "ASELS":
                    # ASELS search fails
                    return _make_mock_response(200, {"status": "ok", "data": []})
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": sym,
                            "instrument_name": f"{sym} Corp",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO", "ASELS", "TUPRS"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert reports[0]["pass_status"] == "PASS"
        assert "PARTIAL" in reports[1]["pass_status"]
        assert reports[2]["pass_status"] == "PASS"

        report_text = format_smoke_test_report(reports, overall_passed=passed)
        assert "OVERALL GATE A ASSESSMENT: PARTIAL" in report_text

    def test_mixed_pass_and_fail_yields_overall_fail(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                params = kwargs.get("params", {})
                sym = params.get("symbol", "")
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": sym,
                            "instrument_name": f"{sym} Corp",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                params = kwargs.get("params", {})
                sym = params.get("symbol", "")
                if sym == "ASELS":
                    return _make_mock_response(500, {"code": 500, "message": "Server error"})
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO", "ASELS", "TUPRS"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert reports[0]["pass_status"] == "PASS"
        assert reports[1]["pass_status"] == "FAIL"
        assert reports[2]["pass_status"] == "PASS"

        report_text = format_smoke_test_report(reports, overall_passed=passed)
        assert "OVERALL GATE A ASSESSMENT: FAIL" in report_text

    def test_all_partial_yields_overall_partial(self):
        fixed_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                # Search returns not found for all
                return _make_mock_response(200, {"status": "ok", "data": []})
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO", "ASELS", "TUPRS"],
            session=session,
            now_utc=fixed_now,
        )

        assert passed is False
        assert all("PARTIAL" in r["pass_status"] for r in reports)

        report_text = format_smoke_test_report(reports, overall_passed=passed)
        assert "OVERALL GATE A ASSESSMENT: PARTIAL" in report_text

    def test_smoke_test_accepts_injected_now_utc_and_reaches_diagnostics(self):
        injected_now = datetime(2026, 9, 2, 11, 0, 0, tzinfo=timezone.utc)
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-09-02", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=injected_now,
        )

        assert passed is True
        assert "Open" in reports[0]["session_status"]
        assert reports[0]["freshness_assessment"] == "CURRENT"

    def test_smoke_test_default_now_utc_none_uses_runtime_clock(self):
        session = MagicMock()
        def _get_dispatch(url, *args, **kwargs):
            if "/symbol_search" in url:
                return _make_mock_response(200, {
                    "status": "ok",
                    "data": [
                        {
                            "symbol": "THYAO",
                            "instrument_name": "Turk Hava Yollari",
                            "exchange": "BIST",
                            "mic_code": "XIST",
                            "currency": "TRY",
                            "instrument_type": "Common Stock",
                        }
                    ],
                })
            else:
                return _make_mock_response(200, {
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-08-01", "open": "100.0", "high": "105.0", "low": "95.0", "close": "102.0", "volume": "5000"},
                    ],
                })

        session.get.side_effect = _get_dispatch

        passed, reports = run_twelve_data_smoke_test(
            api_key="test-secret-key-xyz",
            symbols=["THYAO"],
            session=session,
            now_utc=None,
        )

        assert len(reports) == 1
        assert reports[0]["fetch_status"] == "SUCCESS"

    def test_cli_returns_non_zero_for_partial(self, monkeypatch):
        monkeypatch.setenv("TWELVE_DATA_API_KEY", "dummy-key")
        # Return reports where fetch succeeds but search was unverified (PARTIAL)
        mock_reports = [
            {
                "provider_configured": "YES",
                "query": "THYAO",
                "search_status": "NOT_FOUND",
                "instrument": "THYAO",
                "canonical_id": "EQUITY:XIST:THYAO",
                "venue": "XIST",
                "provider_mapping": "TWELVE_DATA",
                "adjustment": "SPLIT_ADJUSTED",
                "fetch_mode": "DIRECT_CANONICAL_PROBE",
                "fetch_status": "SUCCESS",
                "daily_data_status": "VALID",
                "candle_count": 30,
                "first_candle_time": "2026-08-01",
                "latest_candle_time": "2026-09-02",
                "latest_close": 310.0,
                "latest_volume": 1000.0,
                "session_status": "Closed",
                "freshness_assessment": "CURRENT",
                "freshness_limitation": "Static template",
                "pass_status": "PARTIAL (search unverified)",
                "passed": False,
            }
        ]

        with monkeypatch.context() as m:
            m.setattr(
                "trade_tool.market_data.smoke_test_twelve_data.run_twelve_data_smoke_test",
                lambda *args, **kwargs: (False, mock_reports),
            )
            exit_code = main(["--symbols", "THYAO"])
            # Exit code must be non-zero (1)
            assert exit_code == 1
