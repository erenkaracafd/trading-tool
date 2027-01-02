"""The list of the panel and its prices in the calculator (issue #273). Made-up prices
only: no test reaches the network, and every file is written in a folder of its own."""

from __future__ import annotations

import json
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
from trade_tool.panel.market_section import NO_PRICE, WATCHLIST_PATH
from trade_tool.panel.prices import closed_candles, instrument_for
from trade_tool.panel.settings import DEFAULT_PATH as SETTINGS_PATH
from trade_tool.panel.settings import CALCULATOR_PATH, load_yahoo, save_yahoo
from trade_tool.panel.turkish_numbers import read_number
from trade_tool.watchlists import WatchlistStore

ROOT = Path(__file__).resolve().parents[1]
THYAO, AAPL = "EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"
ETH = "CRYPTO:BINANCE:SPOT:ETH-USDT"
NOT_FILLED = "Fiyat şu an alınamadı, fiyatları kendin yaz."
ASK_DOLLARS = "Toplam paranı dolar olarak yaz."
TOO_OLD = "Son fiyat çok eski, artık işlem görmüyor olabilir."
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)  # "today" of the page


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
    monkeypatch.delenv("EVDS_API_KEY", raising=False)  # the BIST box asks no real bank
    service, built = FakeService(), []

    def market_service(environ, *, yahoo):
        built.append(yahoo)
        return service

    monkeypatch.setattr("trade_tool.panel.market_section.market_service", market_service)
    monkeypatch.setattr("trade_tool.panel.prices.AlpacaProvider", FakeAlpaca)
    monkeypatch.setattr("trade_tool.panel.market_section._now", lambda: NOW)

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
    """The names over the boxes, then the codes that begin the lines of the list."""
    boxes = [element.value.strip("*") for element in app.markdown
             if element.value.startswith("**") and element.value != "**Listen**"]
    return boxes + [line.split("**")[1] for line in lines(app)]


def entries(app):
    """The entries of the list: the lines that open."""
    return [each for each in app.expander if each.label.startswith("**")]


def lines(app):
    return [each.label for each in entries(app)]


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
    ("Kripto", "eth", candles(end=date(2026, 12, 17)),
     "ETH eklenmedi: son fiyatı çok eski, artık işlem görmüyor olabilir."),
], ids=["unknown-coin", "unknown-ticker", "not-a-code", "no-connection", "too-short",
        "yahoo-off", "too-old"])
def test_what_cannot_be_added_says_why_and_writes_nothing(panel, place, typed, fault, sentence):
    if fault is not None:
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

    assert names(app) == ["Bitcoin", "ABD borsası (SPY)", "BIST 100", "ETH", "THYAO", "AAPL"]
    assert app.selectbox(key="choice").options == [
        "Kendim yazacağım", "Bitcoin", "ETH", "THYAO", "AAPL"]
    assert r"31 Aralık kapanışı: 120,00 \$ (öncekiyle aynı)" in written(app)
    assert "31 Aralık kapanışı: 120,00 TL (öncekiyle aynı)" in written(app)


def test_an_entry_is_removed_also_when_the_calculator_has_chosen_it(panel):
    keep(ETH, AAPL)
    app = panel.run()
    app.selectbox(key="choice").set_value(ETH).run()

    app.button(key=f"remove {ETH}").click().run()

    assert len(app.exception) == 0
    assert kept() == (AAPL,)
    assert names(app) == ["Bitcoin", "ABD borsası (SPY)", "BIST 100", "AAPL"]
    assert app.selectbox(key="choice").value == ""
    assert app.text_input(key="entry").value == "120,00"  # what was written stays


@pytest.mark.parametrize("last_day, boxes", [
    (date(2026, 12, 18), 0), (date(2026, 12, 17), 5),
], ids=["14-days", "15-days"])
def test_a_close_more_than_14_days_old_is_no_price(panel, last_day, boxes):
    save_yahoo(True)
    keep(THYAO, AAPL, ETH)
    for symbol in panel.service.answers:  # these three, Bitcoin and SPY
        panel.service.answers[symbol] = candles(end=last_day)

    assert written(panel.run()).count(TOO_OLD) == boxes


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


def only_a_running_day(service, symbol):
    """*service* has one candle of *symbol*, and says that its day still runs."""
    usual = service.fetch_ohlcv

    def fetch_ohlcv(instrument, timeframe, limit, adjustment):
        answer = usual(instrument, timeframe, limit, adjustment)
        if instrument.symbol == symbol:
            answer = SimpleNamespace(
                candles=answer.candles.iloc[-1:], last_candle_complete=False)
        return answer

    service.fetch_ohlcv = fetch_ohlcv


def test_a_young_stock_shows_what_a_short_history_can_tell(panel):
    save_yahoo(True)
    keep(THYAO)
    month = candles().iloc[-30:].copy()
    month.iloc[10, month.columns.get_loc("close")] = 150  # its peak, a fifth above today
    panel.service.answers["THYAO"] = month

    app = panel.run()

    assert "31 Aralık kapanışı: 120,00 TL (öncekiyle aynı)" in written(app)
    assert [metric.value for metric in app.metric][-3:] == [
        "Belli değil", "Belli değil", "%20,0 aşağıda"]


def test_a_coin_with_only_a_running_day_has_too_short_a_history(panel):
    only_a_running_day(panel.service, "ETH")
    app = panel.run()

    assert add(app, "Kripto", "eth") == ["Fiyat geçmişi çok kısa."]
    assert not WATCHLIST_PATH.exists()
    keep(ETH)  # one that was listed before
    assert "Fiyat geçmişi çok kısa." in written(panel.run())


# -- the calculator ----------------------------------------------------------------


def choose(app, entry):
    app.selectbox(key="choice").set_value(entry).run()
    assert len(app.exception) == 0
    return (app.radio(key="currency").value, app.radio(key="kind").value,
            app.text_input(key="entry").value, app.text_input(key="stop").value)


@pytest.mark.parametrize("entry, close, spread, currency, kind, price, stop", [
    (THYAO, 120, 1.6785, "TL", "Hisse (tam adet)", "120,00", "113,29"),
    (AAPL, 3.42, 0.04, "Dolar", "Hisse (tam adet)", "3,42", "3,26"),
    (AAPL, 0.85, 0.012, "Dolar", "Hisse (tam adet)", "0,8500", "0,8020"),
    (ETH, 1599.62, 10, "Dolar", "Kripto (küsuratlı)", "1.599,62", "1.559,62"),
    (ETH, 1.8712, 0.0501, "Dolar", "Kripto (küsuratlı)", "1,8712", "1,6708"),
    (ETH, 0.25, 0.005, "Dolar", "Kripto (küsuratlı)", "0,250000", "0,230000"),
    (ETH, 0.00000712, 0.00000031, "Dolar", "Kripto (küsuratlı)",
     "0,000007120", "0,000005880"),
    (ETH, 10, 3, "Dolar", "Kripto (küsuratlı)", "10,0000", ""),
], ids=["lira-stock", "us-stock", "stock-below-1", "coin-above-100", "coin-above-1",
        "coin-below-1", "cheapest-coin", "stop-below-0"])
def test_a_choice_fills_the_calculator(
    panel, entry, close, spread, currency, kind, price, stop,
):
    save_yahoo(True)
    keep(entry)
    panel.service.answers[entry.split(":")[-1].split("-")[0]] = candles(close, spread)
    app = panel.run()
    sign = "TL" if entry == THYAO else r"\$"

    assert f"31 Aralık kapanışı: {price} {sign} (öncekiyle aynı)" in written(app)  # the box
    assert choose(app, entry) == (currency, kind, price, stop)
    if stop:  # two times ATR14, which is twice the spread, within 1%
        distance = float(read_number(price) - read_number(stop))
        assert distance == pytest.approx(4 * spread, rel=0.01)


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


FILLED_WITH_A_STOP = (
    "Alış fiyatına son kapanışı, zararı kesme fiyatına da bundan günlük ortalama "
    "oynamanın 2 katı kadar aşağısını yazdım. İkisini de değiştirebilirsin."
)
FILLED_WITHOUT_ONE = (
    "Alış fiyatına son kapanışı yazdım. Zararı kesme fiyatı için uygun bir sayı çıkmadı, "
    "onu kendin yaz."
)


@pytest.mark.parametrize("history, price, stop, sentence", [
    (candles().iloc[-13:], "120,00", "", FILLED_WITHOUT_ONE),
    (candles().iloc[-14:], "120,00", "113,29", FILLED_WITH_A_STOP),
    (candles(10, 3), "10,00", "", FILLED_WITHOUT_ONE),  # a stop that would be below 0
], ids=["13-days", "14-days", "stop-below-0"])
def test_without_a_usable_stop_the_calculator_says_so(panel, history, price, stop, sentence):
    keep(AAPL)
    panel.service.answers["AAPL"] = history
    app = panel.run()

    assert choose(app, AAPL)[2:] == (price, stop)
    assert f"{sentence} {ASK_DOLLARS}" in [caption.value for caption in app.caption]


def test_writing_by_hand_again_changes_no_field(panel):
    app = panel.run()
    choose(app, "CRYPTO:BINANCE:SPOT:BTC-USDT")
    assert any(caption.value.startswith("Alış fiyatına son kapanışı") for caption in app.caption)

    assert choose(app, "") == ("Dolar", "Kripto (küsuratlı)", "120,00", "113,29")
    assert not any(caption.value.startswith("Alış fiyatına") for caption in app.caption)


@pytest.mark.parametrize("answer", [
    NetworkError("down"), candles(end=date(2026, 12, 17)),
], ids=["no-connection", "too-old"])
def test_a_choice_without_a_price_empties_the_price_fields(panel, answer):
    keep(ETH)
    panel.service.answers["ETH"] = answer
    app = panel.run()
    choose(app, "CRYPTO:BINANCE:SPOT:BTC-USDT")

    assert choose(app, ETH)[2:] == ("", "")
    assert f"{NOT_FILLED} {ASK_DOLLARS}" in [caption.value for caption in app.caption]


# -- the lines of the list (#295) ----------------------------------------------------


def closing(closes) -> pd.DataFrame:
    """Made-up days with these closes, the last one on 31 December."""
    frame = candles().iloc[-len(closes):].copy()
    frame["open"] = frame["close"] = closes
    frame["high"], frame["low"] = frame["close"] * 1.01, frame["close"] * 0.99
    return frame


@pytest.mark.parametrize("entry, answer, line", [
    (THYAO, closing([500] * 298 + [414.54, 409.57]),
     "**THYAO** · 409,57 TL · son gün %1,2 düştü · genel yönü düşüşte"),
    (AAPL, closing([200] * 298 + [296.47, 297.36]),
     r"**AAPL** · 297,36 \$ · son gün %0,3 yükseldi · genel yönü yükselişte"),
    (THYAO, closing([12.4] * 30),
     "**THYAO** · 12,40 TL · son gün değişmedi · genel yönü belli değil"),
    (ETH, closing([200]), r"**ETH** · 200,00 \$ · genel yönü belli değil"),
    (ETH, closing([0.000007] * 299 + [0.00000712]),
     r"**ETH** · 0,000007120 \$ · son gün %1,7 yükseldi · genel yönü yükselişte"),
    (ETH, NetworkError("down"), "**ETH** · fiyat yok"),
], ids=["falling", "rising", "young", "one-close", "small-price", "no-price"])
def test_a_closed_line_says_the_most_important(panel, entry, answer, line):
    save_yahoo(True)
    keep(entry)
    panel.service.answers[entry.split(":")[-1].split("-")[0]] = answer

    app = panel.run()

    assert lines(app) == [line]
    assert "**Listen**" in written(app)


def test_an_opened_line_holds_what_a_box_holds(panel):
    keep(AAPL)

    [entry] = entries(panel.run())

    assert not entry.proto.expanded  # closed at the start
    assert [each.value for each in entry.markdown] == [
        r"31 Aralık kapanışı: 120,00 \$ (öncekiyle aynı)"]
    assert [each.label for each in entry.metric] == ["Genel yön", "Hareket", "Zirveden uzaklık"]
    assert len(entry.caption) == 3
    assert [each.label for each in entry.toggle] == ["Grafiği göster"]
    assert [each.label for each in entry.button] == ["Listeden çıkar"]


def test_an_opened_line_without_a_price_says_why(panel):
    keep(THYAO)  # Yahoo is off

    [entry] = entries(panel.run())

    assert [each.value for each in entry.markdown] == [NO_PRICE["yahoo_off"]]
    assert [each.label for each in entry.button] == ["Listeden çıkar"]
    assert not entry.metric and not entry.toggle


def test_a_list_without_an_entry_shows_nothing_of_itself(panel):
    app = panel.run()

    assert "**Listen**" not in written(app) and not lines(app)


def test_a_line_goes_with_the_entry_that_is_taken_out(panel):
    keep(ETH, AAPL)
    app = panel.run()

    app.button(key=f"remove {ETH}").click().run()
    assert lines(app) == [r"**AAPL** · 120,00 \$ · son gün değişmedi · genel yönü düşüşte"]
    assert "**Listen**" in written(app)

    app.button(key=f"remove {AAPL}").click().run()
    assert "**Listen**" not in written(app) and not lines(app)


# -- lira and dollars (#305) -------------------------------------------------------


def money(app):
    """The money field as it stands: its label and what it holds."""
    field = app.text_input(key="capital")
    return field.label, field.value


def note(app):
    """The note under the fields of a chosen entry."""
    [said] = [caption.value for caption in app.caption
              if caption.value.startswith(("Alış fiyatına", NOT_FILLED))]
    return said


def type_into(app, key, text):
    app.text_input(key=key).set_value(text).run()
    assert len(app.exception) == 0


@pytest.mark.parametrize("together, answer", [
    (False, None), (True, None), (False, NetworkError("down")),
], ids=["one-after-the-other", "typed-and-chosen-at-once", "no-price"])
def test_typed_lira_do_not_count_as_dollars(panel, together, answer):
    keep(THYAO, AAPL)
    if answer:
        panel.service.answers["AAPL"] = answer
    app = panel.run()
    app.text_input(key="capital").set_value("100.000")
    app.text_input(key="open_risk").set_value("1.000")
    if not together:
        app.run()

    choose(app, AAPL)

    assert money(app) == ("Toplam paran (dolar)", "")
    assert app.text_input(key="open_risk").value == "0"  # that of Karnem again
    assert note(app).endswith(f" {ASK_DOLLARS}")
    assert "Alabileceğin adet" not in [metric.label for metric in app.metric]
    choose(app, THYAO)
    assert money(app) == ("Toplam paran (TL)", "100.000")


def test_each_money_keeps_the_amount_that_was_typed_in_it(panel):
    save_yahoo(True)  # a price for each, so that the note is the same
    panel.service.answers["THYAO"] = candles()
    keep(THYAO, AAPL)
    app = panel.run()
    choose(app, THYAO)
    assert note(app) == FILLED_WITH_A_STOP  # lira before it: nothing to ask
    choose(app, AAPL)
    type_into(app, "capital", "3.000")
    assert note(app) == FILLED_WITH_A_STOP

    choose(app, THYAO)
    assert money(app) == ("Toplam paran (TL)", "")
    assert note(app) == f"{FILLED_WITH_A_STOP} Toplam paranı TL olarak yaz."
    type_into(app, "capital", "100.000")
    choose(app, "")  # writing by hand in between changes no field
    assert money(app) == ("Toplam paran (TL)", "100.000")

    choose(app, AAPL)
    assert money(app) == ("Toplam paran (dolar)", "3.000")
    type_into(app, "capital", "")  # an emptied field stays empty
    choose(app, THYAO)
    assert money(app)[1] == "100.000"
    choose(app, AAPL)
    assert money(app)[1] == ""


def test_a_choice_in_the_currency_of_the_field_leaves_every_text(panel):
    keep(THYAO, AAPL)
    app = panel.run()
    type_into(app, "capital", "100.000")  # lira
    app.radio(key="currency").set_value("Dolar").run()
    type_into(app, "capital", "3.000")
    type_into(app, "open_risk", "1.000")

    choose(app, AAPL)  # in dollars: no change of currency
    assert money(app) == ("Toplam paran (dolar)", "3.000")
    assert app.text_input(key="open_risk").value == "1.000"
    assert note(app) == FILLED_WITH_A_STOP

    choose(app, THYAO)
    assert money(app)[1] == "100.000"  # typed as lira
    choose(app, AAPL)
    assert money(app)[1] == "3.000"  # typed as dollars


# -- the money of the visit before (#312) --------------------------------------------


def amounts_in_the_file():
    return json.loads(CALCULATOR_PATH.read_bytes())


def test_the_next_visit_has_the_amount_of_each_money(panel):
    keep(THYAO, AAPL)
    app = panel.run()
    type_into(app, "capital", "100.000")
    choose(app, AAPL)
    type_into(app, "capital", "3.000")
    assert amounts_in_the_file() == {"version": 1, "money": {"TL": "100.000", "Dolar": "3.000"}}

    app = panel.run()

    assert money(app) == ("Toplam paran (TL)", "100.000")
    choose(app, AAPL)
    assert money(app) == ("Toplam paran (dolar)", "3.000")


@pytest.mark.parametrize("emptied", ["", "  "], ids=["empty", "blank"])
def test_an_emptied_field_takes_the_amount_of_its_money_out(panel, emptied):
    keep(THYAO, AAPL)
    app = panel.run()
    choose(app, AAPL)
    type_into(app, "capital", "3.000")
    choose(app, THYAO)
    type_into(app, "capital", "100.000")

    type_into(app, "capital", emptied)

    assert amounts_in_the_file() == {"version": 1, "money": {"Dolar": "3.000"}}
    assert money(panel.run()) == ("Toplam paran (TL)", "")


@pytest.mark.parametrize("typed", ["abc", "0", "-5"])
def test_what_is_no_amount_leaves_the_kept_one(panel, typed):
    app = panel.run()
    type_into(app, "capital", "100.000")

    type_into(app, "capital", typed)

    assert money(panel.run()) == ("Toplam paran (TL)", "100.000")


def test_nothing_is_written_without_a_new_amount(panel):
    keep(THYAO, AAPL)
    app = panel.run()
    type_into(app, "capital", "100.000")
    CALCULATOR_PATH.unlink()  # a run that writes would bring it back

    app.run()
    type_into(app, "entry", "50")
    choose(app, AAPL)  # brings the dollars: there are none
    choose(app, THYAO)  # brings the lira back

    assert money(app)[1] == "100.000" and not CALCULATOR_PATH.exists()
    type_into(app, "capital", "")  # the file holds nothing to take out
    assert not CALCULATOR_PATH.exists()


@pytest.mark.parametrize("content", [
    b"{broken", b'{"version": 2, "money": {}}', b'{"version": 1, "money": {"TL": 100000}}',
], ids=["not-json", "another-version", "not-a-text"])
def test_a_money_file_that_cannot_be_read_stays_and_the_page_works(panel, content):
    CALCULATOR_PATH.parent.mkdir(parents=True)
    CALCULATOR_PATH.write_bytes(content)
    app = panel.run()
    assert money(app)[1] == ""

    for key, text in (("capital", "100.000"), ("entry", "50"), ("stop", "47")):
        app.text_input(key=key).set_value(text)
    app.run()

    assert len(app.exception) == 0
    assert "Alabileceğin adet" in [metric.label for metric in app.metric]
    assert CALCULATOR_PATH.read_bytes() == content


def test_a_money_file_that_cannot_be_written_costs_only_the_memory(panel, monkeypatch, caplog):
    def full_disk(path, data):
        raise OSError("No space left on device")

    monkeypatch.setattr("trade_tool.panel.settings._replace", full_disk)
    keep(THYAO, AAPL)
    app = panel.run()

    type_into(app, "capital", "100.000")

    assert not CALCULATOR_PATH.exists() and not app.error and not app.warning
    assert "The amount is not kept (OSError)" in caplog.text
    choose(app, AAPL)
    choose(app, THYAO)
    assert money(app)[1] == "100.000"  # this visit still has it


def test_the_first_steps_stay_when_only_an_amount_was_typed(panel):
    type_into(panel.run(), "capital", "100.000")

    app = panel.run()

    assert money(app)[1] == "100.000"
    assert any(box.value.startswith("Nereden başlayacaksın?") for box in app.info)


# -- a click on the currency (#315) --------------------------------------------------

ASK_LIRA = "Toplam paranı TL olarak yaz."


def click(app, currency):
    app.radio(key="currency").set_value(currency).run()
    assert len(app.exception) == 0


def said(app):
    return [caption.value for caption in app.caption]


def test_a_click_on_dollars_leaves_the_kept_lira_behind(panel):
    type_into(panel.run(), "capital", "100.000")
    app = panel.run()  # a new visit starts with the kept lira
    type_into(app, "entry", "50")
    type_into(app, "stop", "47")
    assert "Alabileceğin adet" in [metric.label for metric in app.metric]

    click(app, "Dolar")

    assert money(app) == ("Toplam paran (dolar)", "")
    assert "Alabileceğin adet" not in [metric.label for metric in app.metric]
    assert ASK_DOLLARS in said(app)


def test_a_click_back_brings_the_lira_back(panel):
    app = panel.run()
    type_into(app, "capital", "100.000")
    click(app, "Dolar")

    click(app, "TL")

    assert money(app) == ("Toplam paran (TL)", "100.000")
    assert ASK_LIRA not in said(app)


def test_dollars_of_an_earlier_visit_come_with_the_click(panel):
    app = panel.run()
    click(app, "Dolar")
    type_into(app, "capital", "3.000")
    app = panel.run()

    click(app, "Dolar")
    assert money(app) == ("Toplam paran (dolar)", "3.000")

    click(app, "TL")
    assert money(app)[1] == "" and ASK_LIRA in said(app)  # no lira was ever typed


def test_after_a_click_the_note_of_a_choice_ends_with_the_line(panel):
    keep(AAPL)
    app = panel.run()
    choose(app, AAPL)
    type_into(app, "capital", "3.000")

    click(app, "TL")

    assert note(app) == f"{FILLED_WITH_A_STOP} {ASK_LIRA}"


def test_a_click_leaves_the_price_and_the_stop(panel):
    app = panel.run()
    type_into(app, "entry", "50")
    type_into(app, "stop", "47")

    click(app, "Dolar")

    assert (app.text_input(key="entry").value, app.text_input(key="stop").value) == ("50", "47")


def test_a_click_takes_a_typed_open_risk_away(panel):
    app = panel.run()
    type_into(app, "open_risk", "1.000")

    click(app, "Dolar")

    assert app.text_input(key="open_risk").value == "0"  # that of Karnem: nothing is bought


def test_an_amount_typed_and_clicked_away_at_once_is_lira(panel):
    app = panel.run()
    app.text_input(key="capital").set_value("100.000")

    click(app, "Dolar")  # one run with both

    assert money(app)[1] == ""
    assert amounts_in_the_file()["money"] == {"TL": "100.000"}
    click(app, "TL")
    assert money(app)[1] == "100.000"


def test_a_click_writes_nothing(panel):
    app = panel.run()
    type_into(app, "capital", "100.000")
    CALCULATOR_PATH.unlink()  # a click that writes would bring it back

    click(app, "Dolar")
    click(app, "TL")

    assert money(app)[1] == "100.000" and not CALCULATOR_PATH.exists()
