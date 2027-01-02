"""The state of the market on the panel (issue #270). No test reaches the network."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from trade_tool.instruments import AdjustmentPolicy, Instrument, MarketType, Timeframe
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InsufficientDataError,
    NetworkError,
)
from trade_tool.panel.market_state import closes_state, market_state
from trade_tool.panel.prices import closed_candles, market_service
from trade_tool.panel.settings import WATCHLIST_PATH
from trade_tool.watchlists import WatchlistStore

ROOT = Path(__file__).resolve().parents[1]
END = date(2026, 12, 31)
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)  # "today" of the page
BTC = Instrument.crypto(
    venue="BINANCE", symbol="BTC", base_currency="BTC", quote_currency="USDT",
    market_type=MarketType.SPOT,
)
SPY = Instrument.etf(venue="ARCX", symbol="SPY")
THYAO = Instrument.equity(venue="XIST", symbol="THYAO")
NOT_NOW = 'Fiyat şu an alınamadı. Biraz sonra "Fiyatları yenile" düğmesine bas.'


def candles(closes, spread=1.0, end: date = END) -> pd.DataFrame:
    """Made-up daily candles, the last one on *end*, high and low *spread* around the close."""
    closes = np.asarray(closes, dtype=float)
    spread = np.broadcast_to(spread, closes.shape)
    return pd.DataFrame(
        {"open": closes, "high": closes + spread, "low": closes - spread,
         "close": closes, "volume": 1.0},
        index=pd.date_range(end=end, periods=len(closes), freq="D", tz="UTC"),
    )


RISING = candles([100] * 300 + [120])
FALLING = candles(range(500, 200, -1))  # 500 down to 201


# -- the words ---------------------------------------------------------------------


def test_a_jump_above_a_quiet_history():
    frame = candles([100] * 300 + [120])
    before = frame.copy()

    state = market_state(frame, year=365)

    assert (state.day, state.close, state.rising) == (END, 120, True)
    assert state.distance_pct == pytest.approx(19.880, abs=0.0005)
    assert state.volatility_pct == pytest.approx(2.798, abs=0.0005)
    assert state.volatility == "restless"
    assert (state.peak_day, state.fall_pct) == (END, 0)
    pd.testing.assert_frame_equal(frame, before)


def test_a_falling_market():
    state = market_state(FALLING, year=252)

    assert state.rising is False
    assert state.distance_pct == pytest.approx(-33.11, abs=0.005)
    assert state.peak_day == date(2026, 3, 7)
    assert state.fall_pct == pytest.approx(-59.8)


@pytest.mark.parametrize("days, rising", [(199, None), (200, True)])
def test_the_direction_needs_200_closes(days, rising):
    state = market_state(candles(range(1, days + 1)), year=252)

    assert state.rising is rising
    assert (state.distance_pct is None) is (rising is None)


def both_kinds(closes) -> tuple:
    """The state from candles and from closes only, of the same made-up closes."""
    return market_state(candles(closes), year=252), closes_state(by_day(closes), year=252)


@pytest.mark.parametrize("last, change", [(101, 1), (98, -2), (100, 0)], ids=["up", "down", "none"])
def test_the_change_is_the_last_close_against_the_one_before(last, change):
    for state in both_kinds([120] * 50 + [100, last]):
        assert state.change_pct == pytest.approx(change)


def test_one_close_has_no_change_and_no_turn():
    for state in both_kinds([100]):
        assert (state.change_pct, state.turned) == (None, False)


# The 200 closes move on by a day: the first close leaves them and the last one comes in.
@pytest.mark.parametrize("closes, rising, turned", [
    ([300] + [100] * 198 + [100.5, 101], True, True),  # below its own average, then above
    ([20] + [100] * 198 + [99.7, 99], False, True),  # above its own average, then below
    (list(range(1, 302)), True, False),
    (list(range(500, 199, -1)), False, False),
    ([100] * 198 + [99, 101, 100], False, True),  # at the average is not above it
    ([100] * 201, False, False),
    ([100] * 199 + [120], True, False),  # the first day with a direction
], ids=["turned-up", "turned-down", "still-up", "still-down", "down-to-the-average",
        "at-the-average", "first-direction"])
def test_a_turn_is_the_other_side_of_the_average_than_the_day_before(closes, rising, turned):
    for state in both_kinds(closes):
        assert (state.rising, state.turned) == (rising, turned)


@pytest.mark.parametrize("spreads, word", [
    ([5] * 280 + [0.5] * 20, "calm"),
    ([1] * 150 + [3] * 80 + [2] * 70, "normal"),  # back down, between quiet and wild
    ([1] * 300, "normal"),  # all equal: neither below nor above
    ([1] * 280 + [5] * 20, "restless"),
], ids=["calm", "in-between", "all-equal", "restless"])
def test_the_movement_word_compares_the_last_value_with_its_own_year(spreads, word):
    state = market_state(candles([100] * len(spreads), spread=spreads), year=252)

    assert state.volatility == word


@pytest.mark.parametrize("days, year, word", [  # the values count from the 14th day on
    (138, 252, None), (139, 252, "normal"), (195, 365, None), (196, 365, "normal"),
])
def test_the_movement_word_needs_half_a_year_of_values(days, year, word):
    assert market_state(candles([100] * days), year=year).volatility == word


@pytest.mark.parametrize("days, pct", [(1, None), (13, None), (14, 2)])
def test_the_movement_of_candles_needs_14_days(days, pct):
    assert market_state(candles([100] * days), year=252).volatility_pct == pct


def test_the_thirds_are_not_taken_from_the_first_13_values(monkeypatch):
    values = pd.Series([9.0] * 13 + [1.0] * 85 + [2.0] * 40 + [1.9])  # ATR14 from day 14 on
    monkeypatch.setattr(
        "trade_tool.panel.market_state.TechnicalIndicators.atr_pct", lambda frame: values)

    state = market_state(candles([100] * len(values)), year=252)

    assert state.volatility == "restless"  # with the first 13 among them it is "normal"


@pytest.mark.parametrize("days_ago, peak", [(364, 200), (365, 150)],
                         ids=["52-weeks-ago-counts", "a-day-older-does-not"])
def test_only_the_peak_of_the_last_52_weeks_counts(days_ago, peak):
    closes = [100] * 400
    closes[-1 - days_ago] = 200
    closes[-50] = 150

    state = market_state(candles(closes), year=365)

    assert state.fall_pct == pytest.approx((100 / peak - 1) * 100)


def test_of_equal_peaks_the_latest_counts():
    closes = [100] * 300
    closes[-100] = closes[-30] = 150

    assert market_state(candles(closes), year=252).peak_day == END - timedelta(days=29)


# -- closes only (#277) ------------------------------------------------------------


def by_day(closes) -> pd.Series:
    """Made-up closes by day as ``turkey`` gives them (its days are dates), ending on END."""
    days = [END - timedelta(days=ago) for ago in range(len(closes) - 1, -1, -1)]
    return pd.Series(closes, index=days, dtype=float)


def test_with_closes_only_the_movement_is_the_average_daily_change():
    closes = [100.0]
    for number in range(299):
        closes.append(closes[-1] * (1.01 if number % 2 == 0 else 0.99))
    series = by_day(closes + [closes[-1] * 1.05])
    before = series.copy()

    state = closes_state(series, year=252)

    assert state.volatility_pct == pytest.approx((13 * 1 + 5) / 14)
    assert (state.volatility, state.volatility_measure) == ("restless", "daily_change")
    assert state.day == END
    pd.testing.assert_series_equal(series, before)


def test_with_closes_only_the_rest_is_as_with_candles():
    of_candles = market_state(FALLING, year=252)
    of_closes = closes_state(FALLING["close"], year=252)

    for name in ("day", "close", "distance_pct", "rising", "peak_day", "fall_pct"):
        assert getattr(of_closes, name) == getattr(of_candles, name), name
    assert of_candles.volatility_measure == "atr"


@pytest.mark.parametrize("days, pct, word", [
    (14, None, None),  # 13 changes: no average of 14 yet
    (15, 0, None),
    (139, 0, None),  # 125 averages, half a year of them are 126
    (140, 0, "normal"),
])
def test_with_closes_only_a_short_history_has_no_word(days, pct, word):
    state = closes_state(by_day([100] * days), year=252)

    assert (state.volatility_pct, state.volatility) == (pct, word)


# -- the prices --------------------------------------------------------------------


class FakeService:
    """Stands in for the data layer: candles or an error for each symbol."""

    def __init__(self, **answers):
        self.answers = answers
        self.asked = []

    def fetch_ohlcv(self, instrument, timeframe, limit, adjustment):
        self.asked.append((instrument, timeframe, limit, adjustment))
        answer = self.answers[instrument.symbol]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(candles=answer, last_candle_complete=True)


def test_the_unfinished_day_of_crypto_is_left_out():
    asked = []

    def fetch_ohlcv(symbol, timeframe, limit):
        asked.append((symbol, timeframe, limit))
        return candles([100, 101, 102], end=datetime.now(timezone.utc).date())

    service = build_application_market_data_service(
        ccxt_fetcher=SimpleNamespace(fetch_ohlcv=fetch_ohlcv))

    closed = closed_candles(service, BTC, now=datetime.now(timezone.utc))

    assert list(closed["close"]) == [100, 101]
    assert asked == [("BTC/USDT", "1d", 400)]


def test_spy_is_asked_for_300_split_adjusted_days():
    service = FakeService(SPY=FALLING)

    closed = closed_candles(service, SPY, now=datetime.now(timezone.utc))

    assert len(closed) == len(FALLING)
    assert service.asked == [(SPY, Timeframe("1d"), 300, AdjustmentPolicy.SPLIT_ADJUSTED)]


@pytest.mark.parametrize("environ, served", [
    ({"APCA_API_KEY_ID": "id", "APCA_API_SECRET_KEY": "secret"}, True),
    ({"APCA_API_KEY_ID": "id"}, False),
    ({"APCA_API_KEY_ID": "id", "APCA_API_SECRET_KEY": "  "}, False),
    ({}, False),
], ids=["both", "one", "one-blank", "none"])
def test_spy_is_served_only_with_both_keys(environ, served):
    service = market_service(environ, yahoo=False)

    assert service.resolve_provider_instrument(BTC).provider == "CCXT_BINANCE"
    if served:
        assert service.resolve_provider_instrument(SPY).provider == "ALPACA"
    else:
        with pytest.raises(InstrumentNotFoundError):
            service.resolve_provider_instrument(SPY)


@pytest.mark.parametrize("instrument, complete", [(BTC, False), (THYAO, True)],
                         ids=["binance-says-it-runs", "istanbul-before-half-past-six"])
def test_a_history_without_a_closed_day_is_too_short(instrument, complete):
    one_day = SimpleNamespace(
        candles=candles([100], end=NOW.date()), last_candle_complete=complete)
    service = SimpleNamespace(fetch_ohlcv=lambda *args, **kwargs: one_day)

    with pytest.raises(InsufficientDataError):
        closed_candles(service, instrument, now=NOW)


def test_yahoo_gives_the_panel_every_day_since_a_purchase_also_after_2027(monkeypatch):
    """The real composition over a made-up yfinance: fewer days than are asked for."""
    days = pd.bdate_range("2024-03-01", "2028-01-31", tz="Europe/Istanbul")
    history = pd.DataFrame(
        dict.fromkeys(["Open", "High", "Low", "Close", "Volume"], 10.0), index=days)
    errors = ("YFDataException", "YFRateLimitError", "YFPricesMissingError", "YFTzMissingError")
    monkeypatch.setitem(sys.modules, "yfinance", SimpleNamespace(
        config=SimpleNamespace(debug=SimpleNamespace(hide_exceptions=True)),
        exceptions=SimpleNamespace(**{name: type(name, (Exception,), {}) for name in errors}),
        Ticker=lambda symbol: SimpleNamespace(history=lambda **options: history),
    ))

    closed = closed_candles(
        market_service({}, yahoo=True), THYAO, since=date(2024, 3, 1),
        now=datetime(2028, 2, 1, 12, tzinfo=timezone.utc),
    )

    assert len(closed) == len(days)


# -- the page ----------------------------------------------------------------------


@pytest.fixture
def show(tmp_path, monkeypatch):
    """Run the page with made-up prices; gives the page and the stand-in service."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APCA_API_KEY_ID", "made-up-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "made-up-secret")
    monkeypatch.delenv("EVDS_API_KEY", raising=False)  # the BIST box asks no real bank
    monkeypatch.setattr("trade_tool.panel.market_section._now", lambda: NOW)
    st.cache_data.clear()
    st.cache_resource.clear()  # the page keeps one service

    def run(**answers):
        service = FakeService(**answers)
        monkeypatch.setattr(
            "trade_tool.panel.market_section.market_service", lambda environ, *, yahoo: service)
        return AppTest.from_file(str(ROOT / "panel.py"), default_timeout=60).run(), service

    yield run
    st.cache_data.clear()
    st.cache_resource.clear()


def type_a_purchase(app):
    for key, text in (("capital", "100.000"), ("entry", "50"), ("stop", "47")):
        app.text_input(key=key).set_value(text)
    app.run()


def test_the_page_shows_the_state_of_both_markets(show):
    app, _ = show(BTC=RISING, SPY=FALLING)

    assert [(metric.label, metric.value) for metric in app.metric] == [
        ("Genel yön", "Yükselişte"), ("Hareket", "Oynak"), ("Zirveden uzaklık", "Zirvede"),
        ("Genel yön", "Düşüşte"), ("Hareket", "Oynak"), ("Zirveden uzaklık", "%59,8 aşağıda"),
    ]
    assert [caption.value for caption in app.caption][:6] == [
        "200 günlük ortalamasının %19,9 üstünde, önceki kapanışta altındaydı",
        "Günde ortalama %2,8 oynuyor",
        "Son bir yılın zirvesi: 31 Aralık",
        "200 günlük ortalamasının %33,1 altında",
        "Günde ortalama %1,0 oynuyor",
        "Son bir yılın zirvesi: 7 Mart",
    ]
    written = [element.value for element in app.markdown]
    assert r"31 Aralık kapanışı: 120,00 \$ (öncekine göre %20,0 yükseldi)" in written
    assert r"31 Aralık kapanışı: 201,00 \$ (öncekine göre %0,5 düştü)" in written


@pytest.mark.parametrize("closes, line, under", [
    ([200] * 300 + [198], r"198,00 \$ (öncekine göre %1,0 düştü)",
     "200 günlük ortalamasının %1,0 altında"),
    ([200] * 300 + [199.96], r"199,96 \$ (öncekiyle aynı)",
     "200 günlük ortalamasının %0,0 altında"),
    ([200] * 300 + [202], r"202,00 \$ (öncekine göre %1,0 yükseldi)",
     "200 günlük ortalamasının %1,0 üstünde, önceki kapanışta altındaydı"),
    ([200] * 199 + [240, 160], r"160,00 \$ (öncekine göre %33,3 düştü)",
     "200 günlük ortalamasının %20,0 altında, önceki kapanışta üstündeydi"),
    ([200], r"200,00 \$", "Yeterli geçmiş fiyat yok"),
], ids=["down", "none", "turned-up", "turned-down", "one-close"])
def test_a_box_says_how_the_last_day_went(show, closes, line, under):
    app, _ = show(BTC=candles(closes), SPY=FALLING)

    written = [element.value for element in app.markdown]
    assert f"31 Aralık kapanışı: {line}" in written
    assert app.caption[0].value == under
    assert ('Genel yön: Fiyat son 200 günün ortalamasının üstündeyse "yükselişte", altındaysa '
            '"düşüşte" yazar. Bir günlük iniş çıkış onu çoğu zaman değiştirmez.') in written


def test_a_short_history_says_that_it_does_not_know(show):
    app, _ = show(BTC=candles([100] * 50), SPY=FALLING)

    assert [metric.value for metric in app.metric][:2] == ["Belli değil", "Belli değil"]
    assert [caption.value for caption in app.caption][:2] == ["Yeterli geçmiş fiyat yok"] * 2


@pytest.mark.parametrize("spy, keys, message", [
    (FALLING, False, "Fiyat için ücretsiz Alpaca anahtarı gerekiyor."),
    (AuthenticationError("refused"), True, "Alpaca anahtarı kabul edilmedi."),
    (NetworkError("no connection"), True, NOT_NOW),
    (KeyError("close"), True, NOT_NOW),
], ids=["no-keys", "refused", "no-connection", "an-error-of-another-kind"])
def test_a_market_without_prices_says_why(show, monkeypatch, spy, keys, message):
    if not keys:
        monkeypatch.delenv("APCA_API_SECRET_KEY")

    app, service = show(BTC=RISING, SPY=spy)

    assert [element.value for element in app.markdown].count(message) == 1
    assert len(app.exception) == 0
    assert len(app.metric) == 3  # Bitcoin is not stopped by it
    assert [asked[0].symbol for asked in service.asked] == (["BTC", "SPY"] if keys else ["BTC"])


def test_the_calculator_works_when_every_price_fails(show):
    app, _ = show(BTC=NetworkError("down"), SPY=NetworkError("down"))

    type_a_purchase(app)

    assert app.metric[0].value == "166"
    assert len(app.exception) == 0


def test_a_failed_market_is_asked_again_only_with_the_button(show):
    app, service = show(BTC=NetworkError("down"), SPY=NetworkError("down"))

    type_a_purchase(app)  # typing runs the page again
    assert len(service.asked) == 2

    next(button for button in app.button if button.label == "Fiyatları yenile").click().run()
    assert len(service.asked) == 4


# -- the pictures (#289) -----------------------------------------------------------


def pictures(app):
    """The figures on the page, as the browser gets them."""
    return [json.loads(chart.proto.spec) for chart in app.get("plotly_chart")]


def switches(app):
    return [toggle for toggle in app.toggle if toggle.label == "Grafiği göster"]


def test_a_picture_is_asked_for_only_while_its_switch_is_on(show):
    app, service = show(BTC=RISING, SPY=FALLING)

    assert [switch.value for switch in switches(app)] == [False, False]
    assert not pictures(app) and len(service.asked) == 2

    switches(app)[0].set_value(True).run()

    assert service.asked[2:] == [(BTC, Timeframe("1d"), 731, AdjustmentPolicy.RAW)]  # 730 days
    [chart] = app.get("plotly_chart")
    assert json.loads(chart.proto.config) == {"displayModeBar": False}  # no tool bar


def test_the_picture_of_a_market_ends_where_its_box_does(show):
    app, _ = show(BTC=RISING, SPY=FALLING)

    app.toggle(key=f"chart {BTC.canonical_id}").set_value(True).run()

    [figure] = pictures(app)
    price, average = figure["data"]
    state = market_state(RISING, year=365)
    assert (price["name"], price["y"][-1]) == ("Fiyat", state.close)
    assert average["name"] == "200 günlük ortalama"
    assert average["y"][-1] == pytest.approx(state.close / (1 + state.distance_pct / 100))
    assert price["customdata"][-1] == "120,00 $"


def test_without_closes_the_sentence_stands_where_the_picture_would(show):
    app, service = show(BTC=RISING, SPY=FALLING)
    service.answers["BTC"] = NetworkError("down")  # the box keeps its state for 15 minutes

    app.toggle(key=f"chart {BTC.canonical_id}").set_value(True).run()

    assert [element.value for element in app.markdown].count(NOT_NOW) == 1
    assert not pictures(app) and len(app.exception) == 0
    assert len(app.metric) == 6  # both boxes stay


def test_a_market_that_is_in_the_list_too_has_a_switch_in_each_box(show):
    WATCHLIST_PATH.parent.mkdir(parents=True)
    WatchlistStore(str(WATCHLIST_PATH)).add(BTC.canonical_id)
    app, _ = show(BTC=RISING, SPY=FALLING)
    fixed, in_list = f"chart {BTC.canonical_id}", f"chart list {BTC.canonical_id}"

    app.toggle(key=in_list).set_value(True).run()
    assert len(pictures(app)) == 1 and not app.toggle(key=fixed).value

    app.toggle(key=fixed).set_value(True).run()
    assert len(pictures(app)) == 2 and len(app.exception) == 0


def test_the_picture_of_an_entry_stands_in_its_line(show):
    eth = "CRYPTO:BINANCE:SPOT:ETH-USDT"
    WATCHLIST_PATH.parent.mkdir(parents=True)
    WatchlistStore(str(WATCHLIST_PATH)).add(eth)
    app, _ = show(BTC=RISING, SPY=RISING, ETH=FALLING)

    app.toggle(key=f"chart list {eth}").set_value(True).run()

    [line] = [each for each in app.expander if each.label.startswith("**ETH**")]
    [figure] = line.get("plotly_chart")
    assert json.loads(figure.proto.spec)["data"][0]["y"][-1] == 201  # FALLING ends there
