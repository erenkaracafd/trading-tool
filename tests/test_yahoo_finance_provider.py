"""Offline contract tests for the optional Yahoo daily XIST adapter."""
import importlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from trade_tool.instruments import AdjustmentPolicy, AssetClass, Instrument, Timeframe
from trade_tool.market_data.provider import (
    InsufficientDataError, InstrumentNotFoundError, InvalidResponseError,
    NetworkError, ProviderUnavailableError, RateLimitError, UnsupportedTimeframeError,
)


def frame(n=4):
    return pd.DataFrame({"Open": [10.] * n, "High": [12.] * n,
                         "Low": [9.] * n, "Close": [11.] * n,
                         "Adj Close": [5.] * n, "Volume": [100.] * n},
                        index=pd.date_range("2026-09-15", periods=n, tz="Europe/Istanbul"))


@pytest.fixture
def yf(monkeypatch):
    base_error = type("YFException", (Exception,), {})
    data_error = type("YFDataException", (base_error,), {})
    exceptions = SimpleNamespace(YFDataException=data_error)
    for name in ("YFRateLimitError", "YFPricesMissingError", "YFTzMissingError"):
        setattr(exceptions, name, type(name, (base_error,), {}))
    module = SimpleNamespace(config=SimpleNamespace(debug=SimpleNamespace(hide_exceptions=True)),
                             exceptions=exceptions, Ticker=Mock())
    monkeypatch.setitem(sys.modules, "yfinance", module)
    return module


def adapter(factory=None):
    cls = importlib.import_module("trade_tool.market_data.providers.yahoo_finance").YahooFinanceProvider
    return cls(ticker_factory=factory)


def fetch(provider, **kwargs):
    pi = provider.resolve_instrument(Instrument.equity(venue="XIST", symbol="THYAO"))
    return provider.fetch_ohlcv(pi, Timeframe("1d"), limit=kwargs.pop("limit", 3),
                              adjustment=kwargs.pop("adjustment", AdjustmentPolicy.SPLIT_ADJUSTED), **kwargs)


def test_capabilities_mapping_and_search():
    p = adapter(Mock())
    assert p.provider_id == "YAHOO_FINANCE"
    assert p.capabilities.asset_classes == frozenset({AssetClass.EQUITY})
    assert p.capabilities.supported_timeframes == frozenset({Timeframe("1d")})
    assert p.capabilities.max_lookback_candles == 5000
    assert p.capabilities.supports_adjusted_ohlcv
    assert not p.capabilities.supports_search
    assert not p.capabilities.supports_intraday
    for symbol in ("THYAO", "ASELS", "TUPRS"):
        pi = p.resolve_instrument(Instrument.equity(venue="XIST", symbol=symbol))
        assert (pi.provider, pi.provider_symbol, pi.provider_venue_id) == ("YAHOO_FINANCE", symbol + ".IS", "IST")
        assert p.supported_timeframes(pi) == frozenset({Timeframe("1d")})
    assert p.resolve_instrument(Instrument.equity(venue="XNAS", symbol="AAPL")) is None
    assert p.resolve_instrument(Instrument.index(venue="XIST", symbol="XU100")) is None
    with pytest.raises(NotImplementedError):
        p.search_instruments("THYAO")


@pytest.mark.parametrize("limit", [1, 3, 20, 5000])
def test_history_parameters_normalization_exact_tail_and_restore(yf, limit):
    raw = frame(max(4, limit + 1))
    raw = pd.concat([raw.iloc[::-1], raw.iloc[[0]]])
    factory = Mock(return_value=SimpleNamespace(history=Mock(return_value=raw)))
    result = fetch(adapter(factory), limit=limit)
    factory.assert_called_once_with("THYAO.IS")
    factory.return_value.history.assert_called_once_with(
        interval="1d", period=f"{max(30, limit * 2)}d", start=None, end=None,
        prepost=False, actions=False, auto_adjust=False, back_adjust=False,
        repair=False, keepna=False, rounding=False, timeout=10.0)
    assert len(result.candles) == limit
    assert list(result.candles.columns) == ["open", "high", "low", "close", "volume"]
    assert result.candles.index.is_unique and result.candles.index.is_monotonic_increasing
    assert str(result.candles.index.tz) == "UTC"
    assert result.candles.index[-1].date() == raw.index.max().date()
    assert result.candles.index[-1].hour == 0
    assert (result.candles.close == 11).all()
    assert result.adjustment == AdjustmentPolicy.SPLIT_ADJUSTED
    assert result.source == "YAHOO_FINANCE"
    assert yf.config.debug.hide_exceptions is True


@pytest.mark.parametrize("limit", [0, -1, 5001, True, 1.5, "3", None])
def test_invalid_limit_before_call(limit):
    factory = Mock()
    with pytest.raises(ValueError):
        fetch(adapter(factory), limit=limit)
    factory.assert_not_called()


@pytest.mark.parametrize("adjustment", [AdjustmentPolicy.RAW, AdjustmentPolicy.TOTAL_RETURN, "split_adjusted"])
def test_adjustment_before_call(adjustment):
    factory = Mock()
    with pytest.raises((NotImplementedError, TypeError)):
        fetch(adapter(factory), adjustment=adjustment)
    factory.assert_not_called()


@pytest.mark.parametrize("change", [{"provider": "OTHER"}, {"provider_symbol": "ASELS.IS"},
    {"provider_venue_id": "OTHER"}, {"instrument": Instrument.equity(venue="XNAS", symbol="AAPL")},
    {"instrument": Instrument.index(venue="XIST", symbol="XU100")}])
def test_invalid_mapping_before_call(change):
    factory = Mock()
    p = adapter(factory)
    pi = p.resolve_instrument(Instrument.equity(venue="XIST", symbol="THYAO"))
    with pytest.raises(InvalidResponseError):
        p.fetch_ohlcv(replace(pi, **change), Timeframe("1d"), adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
    factory.assert_not_called()


def test_timeframe_before_call():
    factory = Mock()
    p = adapter(factory)
    pi = p.resolve_instrument(Instrument.equity(venue="XIST", symbol="THYAO"))
    with pytest.raises(UnsupportedTimeframeError):
        p.fetch_ohlcv(pi, Timeframe("1h"))
    factory.assert_not_called()


@pytest.mark.parametrize("kind", ["missing", "nonnumeric", "nan", "inf", "negative", "zero", "ohlc", "index", "nat", "duplicate_columns", "not_frame"])
def test_malformed_response(yf, kind):
    raw = frame()
    if kind == "missing": raw = raw.drop(columns="Open")
    elif kind == "nonnumeric": raw["Open"] = "bad"
    elif kind == "nan": raw["Volume"] = float("nan")
    elif kind == "inf": raw["Close"] = float("inf")
    elif kind == "negative": raw["Volume"] = -1
    elif kind == "zero": raw["Low"] = 0
    elif kind == "ohlc": raw["High"] = 1
    elif kind == "index": raw.index = range(len(raw))
    elif kind == "nat": raw.index = pd.DatetimeIndex([pd.NaT] * len(raw))
    elif kind == "duplicate_columns": raw = pd.concat([raw, raw[["Open"]]], axis=1)
    else: raw = None
    with pytest.raises(InvalidResponseError):
        fetch(adapter(Mock(return_value=SimpleNamespace(history=lambda **kw: raw))))


@pytest.mark.parametrize("n, error", [(0, InstrumentNotFoundError), (2, InsufficientDataError)])
def test_empty_and_short(yf, n, error):
    with pytest.raises(error):
        fetch(adapter(Mock(return_value=SimpleNamespace(history=lambda **kw: frame(n)))))


def short_history(n):
    """The adapter with ``short_history`` over a source that has *n* candles."""
    cls = importlib.import_module("trade_tool.market_data.providers.yahoo_finance").YahooFinanceProvider
    factory = Mock(return_value=SimpleNamespace(history=lambda **kw: frame(n)))
    return cls(ticker_factory=factory, short_history=True)


@pytest.mark.parametrize("n, limit, given", [(2, 300, 2), (1, 300, 1), (4, 3, 3)])
def test_short_history_gives_the_candles_that_there_are(yf, n, limit, given):
    result = fetch(short_history(n), limit=limit)

    assert len(result.candles) == given
    assert result.last_candle_time == result.candles.index[-1].to_pydatetime()


def test_short_history_without_a_candle_stays_not_found(yf):
    with pytest.raises(InstrumentNotFoundError):
        fetch(short_history(0), limit=300)


@pytest.mark.parametrize("name, expected", [("YFRateLimitError", RateLimitError),
    ("YFPricesMissingError", InstrumentNotFoundError), ("YFTzMissingError", InstrumentNotFoundError),
    ("YFDataException", ProviderUnavailableError)])
@pytest.mark.parametrize("at_factory", [False, True])
def test_yahoo_exception_mapping_and_restore(yf, name, expected, at_factory):
    error = getattr(yf.exceptions, name)("provider failure")
    factory = Mock(side_effect=error) if at_factory else Mock(return_value=SimpleNamespace(history=Mock(side_effect=error)))
    with pytest.raises(expected): fetch(adapter(factory))
    assert yf.config.debug.hide_exceptions is True


@pytest.mark.parametrize("error, expected", [(requests.ConnectionError(), NetworkError),
    (requests.Timeout(), NetworkError), (requests.RequestException(), NetworkError),
    (json.JSONDecodeError("bad", "x", 0), InvalidResponseError),
    (requests.exceptions.JSONDecodeError("bad", "x", 0), InvalidResponseError),
    (RuntimeError("bug"), RuntimeError), (ValueError("bug"), ValueError)])
def test_transport_decoding_and_unknown_errors(yf, error, expected):
    with pytest.raises(expected): fetch(adapter(Mock(side_effect=error)))
    assert yf.config.debug.hide_exceptions is True


def test_optional_dependency_absent_injection_still_works(monkeypatch):
    monkeypatch.setitem(sys.modules, "yfinance", None)
    with pytest.raises(ProviderUnavailableError): fetch(adapter())
    assert len(fetch(adapter(lambda symbol: SimpleNamespace(history=lambda **kw: frame()))).candles) == 3


def test_config_covers_factory_and_preserves_false(yf):
    yf.config.debug.hide_exceptions = False
    def factory(symbol):
        assert yf.config.debug.hide_exceptions is False
        return SimpleNamespace(history=lambda **kw: frame())
    fetch(adapter(factory))
    assert yf.config.debug.hide_exceptions is False


def test_concurrent_calls_serialized_and_restored(yf):
    entered, release, second_started, second_entered = Event(), Event(), Event(), Event()
    def first(symbol):
        assert yf.config.debug.hide_exceptions is False
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(history=lambda **kw: frame())
    def second(symbol):
        second_entered.set()
        assert yf.config.debug.hide_exceptions is False
        return SimpleNamespace(history=lambda **kw: frame())
    def run_second():
        second_started.set()
        return fetch(adapter(second))
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(fetch, adapter(first))
        assert entered.wait(5)
        b = pool.submit(run_second)
        assert second_started.wait(5)
        try: assert not second_entered.wait(0.1)
        finally: release.set()
        assert len(a.result().candles) == len(b.result().candles) == 3
    assert yf.config.debug.hide_exceptions is True


@pytest.mark.parametrize("kind", ["connection", "timeout", "request", "decode"])
def test_curl_compatible_exception_mapping(yf, monkeypatch, kind):
    request_error = type("RequestException", (Exception,), {})
    connection_error = type("ConnectionError", (request_error,), {})
    timeout_error = type("Timeout", (request_error,), {})
    decode_error = type("JSONDecodeError", (json.JSONDecodeError,), {})
    errors = SimpleNamespace(RequestException=request_error, ConnectionError=connection_error,
                             Timeout=timeout_error, JSONDecodeError=decode_error)
    monkeypatch.setitem(sys.modules, "curl_cffi.requests.exceptions", errors)
    error = {"connection": connection_error(), "timeout": timeout_error(),
             "request": request_error(), "decode": decode_error("bad", "x", 0)}[kind]
    with pytest.raises(InvalidResponseError if kind == "decode" else NetworkError):
        fetch(adapter(Mock(side_effect=error)))
    assert yf.config.debug.hide_exceptions is True


def test_default_factory_is_lazy_and_used_with_exceptions_visible(yf):
    p = adapter()
    yf.Ticker.assert_not_called()
    def history(**kwargs):
        assert yf.config.debug.hide_exceptions is False
        return frame()
    yf.Ticker.return_value = SimpleNamespace(history=history)
    assert len(fetch(p).candles) == 3
    yf.Ticker.assert_called_once_with("THYAO.IS")
    assert yf.config.debug.hide_exceptions is True


def test_naive_calendar_dates_preserved(yf):
    raw = frame()
    raw.index = raw.index.tz_localize(None)
    result = fetch(adapter(lambda symbol: SimpleNamespace(history=lambda **kw: raw)))
    assert result.candles.index[0] == pd.Timestamp("2026-09-16", tz="UTC")


def test_deduplication_retains_last_response_row(yf):
    raw = frame()
    duplicate = raw.iloc[[1]].copy()
    duplicate["Close"] = 10.5
    raw = pd.concat([raw.iloc[::-1], duplicate])
    result = fetch(adapter(lambda symbol: SimpleNamespace(history=lambda **kw: raw)))
    assert result.candles.loc["2026-09-16", "close"] == 10.5


def test_validation_does_not_hide_invalid_rows_outside_tail(yf):
    raw = frame()
    raw.iloc[0, raw.columns.get_loc("Low")] = -1
    with pytest.raises(InvalidResponseError):
        fetch(adapter(lambda symbol: SimpleNamespace(history=lambda **kw: raw)), limit=1)


@pytest.mark.parametrize("value", [1 + 2j, True])
def test_non_real_price_values_are_not_silently_coerced(yf, value):
    raw = frame()
    raw["Low"] = value
    with pytest.raises(InvalidResponseError):
        fetch(adapter(lambda symbol: SimpleNamespace(history=lambda **kw: raw)))
