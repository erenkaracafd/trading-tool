"""The list of the panel and its prices in the calculator (issue #273). Made-up prices
only: no test reaches the network, and every file is written in a folder of its own."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from trade_tool.instruments import Instrument
from trade_tool.market_data.provider import (
    InstrumentNotFoundError,
    InsufficientDataError,
    NetworkError,
)
from trade_tool.panel.market_section import WATCHLIST_PATH
from trade_tool.panel.prices import closed_candles, instrument_for
from trade_tool.panel.settings import DEFAULT_PATH as SETTINGS_PATH
from trade_tool.panel.settings import load_yahoo, save_yahoo
from trade_tool.watchlists import WatchlistStore

ROOT = Path(__file__).resolve().parents[1]
THYAO, AAPL = "EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"
ETH = "CRYPTO:BINANCE:SPOT:ETH-USDT"
NOT_FILLED = "Fiyat şu an alınamadı, fiyatları kendin yaz."


def candles(close=120.0, spread=1.6785, end=date(2026, 12, 31)) -> pd.DataFrame:
    """A year of days that end at *close*, high and low *spread* around it: ATR14 is
    twice the spread."""
    return pd.DataFrame(
        {"open": close, "high": close + spread, "low": close - spread, "close": close,
         "volume": 1.0},
        index=pd.date_range(end=end, periods=300, freq="D", tz="UTC"),
    )


class FakeService:
    """Stands in for the data layer: candles or an error for each symbol."""

    def __init__(self):
        self.answers = {name: candles() for name in ("BTC", "SPY", "ETH", "THYAO", "AAPL")}
        self.asked = []

    def fetch_ohlcv(self, instrument, timeframe, limit, adjustment):
        self.asked.append(instrument.symbol)
        answer = self.answers.get(instrument.symbol, InstrumentNotFoundError("no such code"))
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(candles=answer, last_candle_complete=True)


class FakeAlpaca:
    """Stands in for Alpaca's lookup of a ticker."""

    def __init__(self, key_id, secret_key):
        pass

    def instrument_for(self, symbol):
        if symbol == "XXXX":
            raise InstrumentNotFoundError("no trade")
        return Instrument.equity(venue="XNAS", symbol=symbol)


def clear_caches():
    st.cache_data.clear()
    st.cache_resource.clear()


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """The page with made-up sources in an empty folder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APCA_API_KEY_ID", "made-up-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "made-up-secret")
    service, built = FakeService(), []

    def market_service(environ, *, yahoo):
        built.append(yahoo)
        return service

    monkeypatch.setattr("trade_tool.panel.market_section.market_service", market_service)
    monkeypatch.setattr("trade_tool.panel.prices.AlpacaProvider", FakeAlpaca)

    def run():
        clear_caches()  # as a restart of the panel does
        app = AppTest.from_file(str(ROOT / "panel.py"), default_timeout=60).run()
        assert len(app.exception) == 0
        return app

    yield SimpleNamespace(run=run, service=service, built=built)
    clear_caches()


def keep(*entries):
    WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    WatchlistStore(str(WATCHLIST_PATH)).save(list(entries))


def kept():
    return WatchlistStore(str(WATCHLIST_PATH)).load()


def button(app, label):
    return next(button for button in app.button if button.label == label)


def add(app, place, code):
    app.radio(key="place").set_value(place).run()
    app.text_input(key="code").set_value(code)
    button(app, "Ekle").click().run()
    assert len(app.exception) == 0
    return [text.value for text in app.text]


def names(app):
    return [element.value.strip("*") for element in app.markdown
            if element.value.startswith("**")]


def written(app):
    return [element.value for element in app.markdown]


# -- the code and the day ----------------------------------------------------------


@pytest.mark.parametrize("market, typed, expected", [
    ("XIST", " thyao ", THYAO),
    ("XIST", "ısctr", "EQUITY:XIST:ISCTR"),
    ("XIST", "İsctr", "EQUITY:XIST:ISCTR"),
    ("CRYPTO", "eth", ETH),
    ("US", "aapl", AAPL),
])
def test_a_typed_code_becomes_an_instrument(monkeypatch, market, typed, expected):
    monkeypatch.setattr("trade_tool.panel.prices.AlpacaProvider", FakeAlpaca)
    keys = {"APCA_API_KEY_ID": "id", "APCA_API_SECRET_KEY": "secret"}

    assert instrument_for(keys, market, typed).canonical_id == expected


@pytest.mark.parametrize("typed", ["", "BTC/USDT", "THY AO", "**X**", "ÇAY", "1INCH"])
def test_other_characters_are_no_code(typed):
    with pytest.raises(InstrumentNotFoundError):
        instrument_for({}, "CRYPTO", typed)


@pytest.mark.parametrize("utc, days", [((15, 29), 299), ((15, 30), 300)],
                         ids=["18:29-in-Istanbul", "18:30-in-Istanbul"])
def test_the_day_of_borsa_istanbul_counts_from_half_past_six(utc, days):
    service = FakeService()
    service.answers["THYAO"] = candles(end=date(2027, 1, 4))
    now = datetime(2027, 1, 4, *utc, tzinfo=timezone.utc)

    closed = closed_candles(service, Instrument.equity(venue="XIST", symbol="THYAO"), now=now)

    assert len(closed) == days


# -- adding and removing -----------------------------------------------------------


@pytest.mark.parametrize("place, typed, sentence, entry", [
    ("Kripto", "eth", "ETH listeye eklendi.", ETH),
    ("Borsa İstanbul", "thyao", "THYAO listeye eklendi.", THYAO),
    ("ABD borsası", "aapl", "AAPL listeye eklendi.", AAPL),
])
def test_a_code_of_each_market_is_added(panel, place, typed, sentence, entry):
    save_yahoo(True)
    app = panel.run()

    assert add(app, place, typed) == [sentence]
    assert kept() == (entry,)
    assert names(app)[-1] == entry.split(":")[-1].split("-")[0]


@pytest.mark.parametrize("place, typed, fault, sentence", [
    ("Kripto", "qwe", None, "QWE diye bir kod bulamadım. Yazımı kontrol et."),
    ("ABD borsası", "xxxx", None, "XXXX diye bir kod bulamadım. Yazımı kontrol et."),
    ("Kripto", "**eth**", None, "**eth** diye bir kod bulamadım. Yazımı kontrol et."),
    ("Kripto", "eth", NetworkError("down"),
     "Fiyat şu an alınamadı, eklemedim. Biraz sonra yine dene."),
    ("Kripto", "eth", InsufficientDataError("two days"), "Fiyat geçmişi çok kısa."),
    ("Borsa İstanbul", "thyao", None, "Önce aşağıdaki Yahoo seçeneğini açman gerekiyor."),
], ids=["unknown-coin", "unknown-ticker", "not-a-code", "no-connection", "too-short",
        "yahoo-off"])
def test_what_cannot_be_added_says_why_and_writes_nothing(panel, place, typed, fault, sentence):
    if fault:
        panel.service.answers["ETH"] = fault
    app = panel.run()

    assert add(app, place, typed) == [sentence]
    assert not Path("storage").exists()


def test_a_us_code_needs_the_keys(panel, monkeypatch):
    monkeypatch.delenv("APCA_API_SECRET_KEY")

    assert add(panel.run(), "ABD borsası", "aapl") == [
        "ABD hisseleri için ücretsiz Alpaca anahtarı gerekiyor."]
    assert not Path("storage").exists()


def test_a_code_that_is_there_is_not_added_twice(panel):
    keep(ETH)

    assert add(panel.run(), "Kripto", "ETH") == ["ETH zaten listende."]
    assert kept() == (ETH,)


def test_adding_again_asks_again(panel):
    panel.service.answers["ETH"] = NetworkError("down")
    app = panel.run()
    add(app, "Kripto", "eth")
    panel.service.answers["ETH"] = candles()

    assert add(app, "Kripto", "eth") == ["ETH listeye eklendi."]


def test_the_list_keeps_its_order_after_a_restart(panel):
    save_yahoo(True)
    app = panel.run()
    for place, code in (("Kripto", "eth"), ("Borsa İstanbul", "thyao"), ("ABD borsası", "aapl")):
        add(app, place, code)

    app = panel.run()

    assert names(app) == ["Bitcoin", "ABD borsası (SPY)", "ETH", "THYAO", "AAPL"]
    assert app.selectbox(key="choice").options == [
        "Kendim yazacağım", "Bitcoin", "ETH", "THYAO", "AAPL"]
    assert r"31 Aralık kapanışı: 120,00 \$" in written(app)
    assert "31 Aralık kapanışı: 120,00 TL" in written(app)


def test_an_entry_is_removed_also_when_the_calculator_has_chosen_it(panel):
    keep(ETH, AAPL)
    app = panel.run()
    app.selectbox(key="choice").set_value(ETH).run()

    app.button(key=f"remove {ETH}").click().run()

    assert len(app.exception) == 0
    assert kept() == (AAPL,)
    assert names(app) == ["Bitcoin", "ABD borsası (SPY)", "AAPL"]
    assert app.selectbox(key="choice").value == ""
    assert app.text_input(key="entry").value == "120,00"  # what was written stays


def test_a_price_below_1_is_shown_with_6_decimals(panel):
    keep(ETH)
    panel.service.answers["ETH"] = candles(0.25, 0.005)

    assert r"31 Aralık kapanışı: 0,250000 \$" in written(panel.run())


# -- the files and the switch ------------------------------------------------------


def test_nothing_is_written_before_the_first_entry(panel):
    app = panel.run()
    app.selectbox(key="choice").set_value("CRYPTO:BINANCE:SPOT:BTC-USDT").run()
    assert not Path("storage").exists()

    add(app, "Kripto", "eth")

    assert kept() == (ETH,)
    assert not SETTINGS_PATH.exists()


def test_a_broken_list_is_left_alone(panel):
    WATCHLIST_PATH.parent.mkdir(parents=True)
    WATCHLIST_PATH.write_text("{broken", encoding="utf-8")

    app = panel.run()

    assert "Listen okunamadı, dosyaya dokunmadım." in written(app)
    assert button(app, "Ekle").disabled
    assert not [each for each in app.button if each.label == "Listeden çıkar"]
    assert app.selectbox(key="choice").options == ["Kendim yazacağım", "Bitcoin"]
    assert len(app.metric) == 6  # the fixed markets are shown as before
    assert WATCHLIST_PATH.read_text(encoding="utf-8") == "{broken"


def test_the_switch_of_yahoo_is_off_at_first_and_stays_as_it_was_set(panel):
    keep(THYAO)
    closed = 'Fiyat kapalı. Görmek için "Listeme ekle" bölümündeki Yahoo seçeneğini aç.'
    def sources(app):
        return next(caption.value for caption in app.caption
                    if caption.value.startswith("Fiyatlar son kapanıştandır"))

    app = panel.run()
    assert not app.toggle(key="yahoo").value
    assert closed in written(app)
    assert sources(app).endswith("Kaynak: Binance ve Alpaca.")
    assert "THYAO" not in panel.service.asked
    assert not SETTINGS_PATH.exists()

    app.toggle(key="yahoo").set_value(True).run()
    assert closed not in written(app)
    assert sources(app).endswith("Kaynak: Binance, Alpaca ve Yahoo Finance.")
    assert "THYAO" in panel.service.asked

    app = panel.run()
    assert app.toggle(key="yahoo").value and load_yahoo() is True
    assert closed not in written(app)


def test_broken_settings_count_as_off_and_are_not_overwritten(panel):
    keep(THYAO)
    SETTINGS_PATH.write_text("[]", encoding="utf-8")

    app = panel.run()

    assert not app.toggle(key="yahoo").value and app.toggle(key="yahoo").disabled
    assert "THYAO" not in panel.service.asked
    with pytest.raises(ValueError):
        save_yahoo(True)
    assert SETTINGS_PATH.read_text(encoding="utf-8") == "[]"


def test_one_service_serves_every_market(panel):
    keep(ETH, AAPL)

    panel.run()

    assert panel.built == [False]
    assert sorted(panel.service.asked) == ["AAPL", "BTC", "ETH", "SPY"]


# -- the calculator ----------------------------------------------------------------


def choose(app, entry):
    app.selectbox(key="choice").set_value(entry).run()
    assert len(app.exception) == 0
    return (app.radio(key="currency").value, app.radio(key="kind").value,
            app.text_input(key="entry").value, app.text_input(key="stop").value)


@pytest.mark.parametrize("entry, history, filled", [
    (THYAO, candles(), ("TL", "Hisse (tam adet)", "120,00", "113,29")),
    (AAPL, candles(), ("Dolar", "Hisse (tam adet)", "120,00", "113,29")),
    (ETH, candles(0.25, 0.005),
     ("Dolar", "Kripto (küsuratlı)", "0,250000", "0,230000")),
    (ETH, candles(10, 3), ("Dolar", "Kripto (küsuratlı)", "10,00", "")),
], ids=["lira-stock", "us-stock", "coin-below-1", "stop-below-0"])
def test_a_choice_fills_the_calculator(panel, entry, history, filled):
    save_yahoo(True)
    keep(entry)
    panel.service.answers[entry.split(":")[-1].split("-")[0]] = history

    assert choose(panel.run(), entry) == filled


def test_the_filled_numbers_give_a_quantity_and_can_be_typed_over(panel):
    keep(AAPL)
    app = panel.run()
    choose(app, AAPL)
    app.text_input(key="capital").set_value("100.000").run()
    assert app.metric[-5].value == "74"  # 500 at risk, 6,71 for each share

    app.text_input(key="entry").set_value("125").run()
    app.radio(key="currency").set_value("TL").run()

    assert app.text_input(key="entry").value == "125"
    assert app.text_input(key="stop").value == "113,29"


def test_writing_by_hand_again_changes_no_field(panel):
    app = panel.run()
    choose(app, "CRYPTO:BINANCE:SPOT:BTC-USDT")
    assert any(caption.value.startswith("Alış fiyatına son kapanışı") for caption in app.caption)

    assert choose(app, "") == ("Dolar", "Kripto (küsuratlı)", "120,00", "113,29")
    assert not any(caption.value.startswith("Alış fiyatına") for caption in app.caption)


def test_a_choice_without_a_price_empties_the_price_fields(panel):
    keep(ETH)
    panel.service.answers["ETH"] = NetworkError("down")
    app = panel.run()
    choose(app, "CRYPTO:BINANCE:SPOT:BTC-USDT")

    assert choose(app, ETH)[2:] == ("", "")
    assert NOT_FILLED in [caption.value for caption in app.caption]
