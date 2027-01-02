"""``Karnem`` on the page, the box of the BIST 100 and the open risk in the calculator (issue
#278). Made-up sources and keys only: no test reaches the network, "today" is fixed and every
file is written in a folder of its own."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from trade_tool.instruments import AdjustmentPolicy, Instrument, instrument_from_canonical_id
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    NetworkError,
)
from trade_tool.panel.portfolio_section import _compared, _on, read_day
from trade_tool.panel.positions import DEFAULT_PATH, PositionFile
from trade_tool.panel.prices import BITCOIN, closed_candles
from trade_tool.panel.settings import DEFAULT_PATH as SETTINGS_PATH
from trade_tool.panel.settings import WATCHLIST_PATH, save_yahoo
from trade_tool.watchlists import WatchlistStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)  # "today" of the page
THYAO, AAPL = "EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"
ETH = "CRYPTO:BINANCE:SPOT:ETH-USDT"

# The example of issue #272: closes of the purchases, the dollar rate and the indices.
CLOSES = {
    "THYAO": {"2026-06-01": 300, "2026-09-01": 300, "2026-12-31": 360},
    "AAPL": {"2026-09-01": 200, "2026-12-31": 230},
    "SPY": {"2026-06-01": 600, "2026-09-01": 630, "2026-12-31": 660},
    "ETH": {"2026-12-30": 100, "2026-12-31": 100},
    "BTC": {"2026-12-30": 100, "2026-12-31": 100},
}
RATE = {"2026-06-01": 40, "2026-09-01": 45, "2026-12-31": 50}
BIST_TOTAL = {"2026-06-01": 10_000, "2026-09-01": 12_000, "2026-12-31": 13_000}
BOUGHT = ((THYAO, "100", "300", date(2026, 6, 1)), (AAPL, "2", "200", date(2026, 9, 1)))


def candles(values: dict) -> pd.DataFrame:
    close = [float(value) for value in values.values()]
    return pd.DataFrame(
        {"open": close, "high": close, "low": close, "close": close, "volume": 1.0},
        index=pd.to_datetime(list(values), utc=True),
    )


def by_day(values: dict) -> pd.Series:
    """A series of the central bank: by day."""
    return pd.Series({date.fromisoformat(day): float(value) for day, value in values.items()})


# A year of the BIST 100 that ends at 11.234,56, which only its box reads.
BIST_PRICE = pd.Series(
    [11_000.0] * 299 + [11_234.56],
    index=pd.date_range(end="2026-12-31", periods=300, freq="D").date,
)


class FakeService:
    """Stands in for the data layer: candles or an error for each symbol."""

    def __init__(self):
        self.answers = {name: candles(values) for name, values in CLOSES.items()}
        self.asked = []  # symbol, number of days, adjustment

    def fetch_ohlcv(self, instrument, timeframe, limit, adjustment):
        self.asked.append((instrument.symbol, limit, adjustment))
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
        if symbol == "DOWN":
            raise NetworkError("no connection")
        return Instrument.equity(venue="XNAS", symbol=symbol)


class FakeBank:
    """Stands in for ``turkey``: the BIST 100, its return index and the dollar rate."""

    def __init__(self):
        self.calls = []  # first and last day
        self.answer = (BIST_PRICE, by_day(BIST_TOTAL), by_day(RATE))

    def __call__(self, key, first, last):
        self.calls.append((first, last))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def clear_caches():
    st.cache_data.clear()
    st.cache_resource.clear()


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """The page with made-up sources and keys in an empty folder, Yahoo switched on."""
    monkeypatch.chdir(tmp_path)
    for name in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "EVDS_API_KEY"):
        monkeypatch.setenv(name, "made-up")
    save_yahoo(True, SETTINGS_PATH)
    service, bank = FakeService(), FakeBank()
    monkeypatch.setattr(
        "trade_tool.panel.market_section.market_service", lambda environ, *, yahoo: service)
    monkeypatch.setattr("trade_tool.panel.prices.AlpacaProvider", FakeAlpaca)
    monkeypatch.setattr("trade_tool.panel.market_section._now", lambda: NOW)
    monkeypatch.setattr("trade_tool.panel.market_section.turkey", bank)

    def run():
        clear_caches()  # as a restart of the panel does
        app = AppTest.from_file(str(ROOT / "panel.py"), default_timeout=60).run()
        assert len(app.exception) == 0
        return app

    yield SimpleNamespace(run=run, service=service, bank=bank)
    clear_caches()


def keep(instrument, quantity, price, day, stop=None, sold=None):
    sold_price, sold_day = sold or (None, None)
    return PositionFile().add(
        instrument=instrument, quantity=Decimal(quantity), price=Decimal(price), day=day,
        stop=Decimal(stop) if stop else None,
        sold_price=Decimal(sold_price) if sold else None, sold_day=sold_day,
    )


def keep_the_example(**stops):
    return [keep(*each, stop=stops.get(each[0].split(":")[-1])) for each in BOUGHT]


def buy(app, place="Borsa İstanbul", code="THYAO", quantity="100", price="300",
        day="01.06.2026", stop=""):
    app.radio(key="bought_place").set_value(place)
    for key, text in (("bought_code", code), ("bought_quantity", quantity),
                      ("bought_price", price), ("bought_day", day), ("bought_stop", stop)):
        app.text_input(key=key).set_value(text)
    app.button(key="save_purchase").click().run()
    assert len(app.exception) == 0


def press(app, key):
    app.button(key=key).click().run()
    assert len(app.exception) == 0


def metric(app, label):
    return [element.value for element in app.metric if element.label == label]


def written(app):
    return [element.value for element in app.markdown]


def titles(app):
    return [value for value in written(app) if value.endswith(" adet")]


def captions(app):
    return [element.value for element in app.caption]


def compared(spy, bist, verb="kazanırdın"):
    return (f"Aynı parayı aynı günlerde SPY'ye koysaydın %{spy}, BIST 100'e koysaydın "
            f"%{bist} {verb} (dolar olarak, temettüler dahil).")


# -- what is shown ------------------------------------------------------------------


def test_the_example_shows_its_figures(panel):
    keep_the_example()

    app = panel.run()

    assert (metric(app, "Değeri (TL)"), metric(app, "Değeri (dolar)")) == (
        ["59.000,00 TL"], [r"1.180,00 \$"])
    assert metric(app, "Kazanç (TL)") == ["%22,9", "%27,8", "%20,0"]  # all, AAPL, THYAO
    assert metric(app, "Kazanç (dolar)") == ["%2,6", "%15,0", "-%4,0"]
    assert compared("8,2", "1,7") in written(app)
    assert titles(app) == ["**AAPL** · 2 adet", "**THYAO** · 100 adet"]  # newest first
    assert "1 Haziran 2026'da tanesini 300,00 TL'den aldın, 31 Aralık 2026 kapanışı 360,00 " \
        "TL." in written(app)  # the year, as today is in the next one
    assert ("SPY", 300, AdjustmentPolicy.TOTAL_RETURN) in panel.service.asked
    assert not app.warning


@pytest.mark.parametrize("gains, sentence", [
    ((8.18, 1.74), compared("8,2", "1,7")),
    ((-8.18, -1.74), compared("8,2", "1,7", "kaybederdin")),
    ((8.18, -1.74), "Aynı parayı aynı günlerde SPY'ye koysaydın %8,2 kazanırdın, BIST 100'e "
     "koysaydın %1,7 kaybederdin (dolar olarak, temettüler dahil)."),
    ((None, 1.74), "Aynı parayı aynı günlerde BIST 100'e koysaydın %1,7 kazanırdın (dolar "
     "olarak, temettüler dahil). SPY kıyası: Belli değil."),
    ((None, None), "SPY ve BIST 100 kıyası: Belli değil."),
])
def test_the_sentence_about_the_indices(gains, sentence):
    assert _compared(dict(zip(("SPY", "BIST100"), gains))) == sentence


@pytest.mark.parametrize("day, said", [
    (date(2027, 6, 1), "1 Haziran'da"),
    (date(2027, 12, 31), "31 Aralık'ta"),
    (date(2025, 12, 15), "15 Aralık 2025'te"),
    (date(2026, 3, 4), "4 Mart 2026'da"),
    (date(2020, 1, 1), "1 Ocak 2020'de"),
])
def test_the_ending_after_a_day(monkeypatch, day, said):
    monkeypatch.setattr("trade_tool.panel.portfolio_section.today", lambda: date(2027, 1, 1))

    assert _on(day) == said


@pytest.mark.parametrize("typed, day", [
    ("15.12.2026", date(2026, 12, 15)), ("15/12/2026", date(2026, 12, 15)),
    ("15.12.26", date(2026, 12, 15)), ("1.2.2026", date(2026, 2, 1)),
    ("31.02.2026", None), ("15.12/2026", None), ("15-12-2026", None), ("15.12.1899", None),
])
def test_how_a_day_is_read(typed, day):
    assert read_day(typed) == day


def test_a_price_far_from_its_day_is_asked_about_and_stays(panel):
    keep(THYAO, "100", "150", date(2026, 6, 1))

    app = panel.run()

    assert [warning.value for warning in app.warning] == [
        "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış yazmış olabilirsin ya da "
        "hisse bölünmüş olabilir. Bölündüyse Değiştir'e bas, yeni adedi ve fiyatı yaz."
    ]
    assert len(PositionFile().load()) == 1


def test_a_purchase_of_today_waits_for_its_first_close(panel):
    keep(THYAO, "100", "360", date(2027, 1, 1))

    app = panel.run()

    assert "Henüz kapanış yok." in written(app)
    assert "1 Ocak'ta tanesini 360,00 TL'den aldın." in written(app)
    assert metric(app, "Kazanç (TL)") == ["%0,0", "%0,0"]


# -- what is missing ----------------------------------------------------------------


def no_bank(panel, monkeypatch):
    monkeypatch.delenv("EVDS_API_KEY")


def no_yahoo(panel, monkeypatch):
    save_yahoo(False, SETTINGS_PATH)


def no_alpaca(panel, monkeypatch):
    monkeypatch.delenv("APCA_API_KEY_ID")


def refused_bank(panel, monkeypatch):
    panel.bank.answer = AuthenticationError("refused")


def old_closes(panel, monkeypatch):
    panel.service.answers["THYAO"] = candles({"2026-06-01": 300, "2026-12-10": 360})


@pytest.mark.parametrize("missing, why, values, gains_lira, gains_dollar", [
    (no_bank, "TL ile dolar arasındaki çeviri ve BIST 100 kıyası için Merkez Bankası'nın "
     "ücretsiz anahtarı gerekiyor.", ("Belli değil", "Belli değil"), ["Belli değil", "Belli değil", "%20,0"],
     ["Belli değil", "%15,0", "Belli değil"]),
    (refused_bank, "Merkez Bankası anahtarı kabul edilmedi.", ("Belli değil", "Belli değil"),
     ["Belli değil", "Belli değil", "%20,0"], ["Belli değil", "%15,0", "Belli değil"]),
    (no_yahoo, 'Borsa İstanbul fiyatları kapalı. Görmek için "Listeme ekle" bölümündeki Yahoo '
     "seçeneğini aç.", ("23.000,00 TL", r"460,00 \$"),
     ["%27,8", "%27,8", "Belli değil"], ["%15,0", "%15,0", "Belli değil"]),
    (no_alpaca, "Fiyat için ücretsiz Alpaca anahtarı gerekiyor.", ("36.000,00 TL", r"720,00 \$"),
     ["%20,0", "Belli değil", "%20,0"], ["-%4,0", "Belli değil", "-%4,0"]),
    (old_closes, "THYAO: Son fiyat çok eski, artık işlem görmüyor olabilir.",
     ("23.000,00 TL", r"460,00 \$"), ["%27,8", "%27,8", "Belli değil"],
     ["%15,0", "%15,0", "Belli değil"]),
])
def test_what_cannot_be_told_says_so_and_why(
    panel, monkeypatch, missing, why, values, gains_lira, gains_dollar,
):
    keep_the_example()
    missing(panel, monkeypatch)

    app = panel.run()

    assert why in captions(app)
    assert (metric(app, "Değeri (TL)")[0], metric(app, "Değeri (dolar)")[0]) == values
    assert (metric(app, "Kazanç (TL)"), metric(app, "Kazanç (dolar)")) == (
        gains_lira, gains_dollar)


def total(app):
    """The name line of the box of the open purchases together."""
    [line] = [value for value in written(app) if value.startswith("**Hepsi birlikte**")]
    return line


def test_a_purchase_without_a_price_is_left_out_of_the_totals_and_named(panel, monkeypatch):
    keep_the_example()
    no_yahoo(panel, monkeypatch)  # no price for THYAO

    app = panel.run()

    assert total(app) == "**Hepsi birlikte** (THYAO hariç)"
    assert (metric(app, "Değeri (TL)"), metric(app, "Değeri (dolar)")) == (
        ["23.000,00 TL"], [r"460,00 \$"])  # what AAPL is worth
    assert (metric(app, "Kazanç (TL)")[0], metric(app, "Kazanç (dolar)")[0]) == (
        "%27,8", "%15,0")
    assert metric(app, "En büyük düşüş")[0] == "%0,0"
    assert ("Aynı parayı aynı günlerde SPY'ye koysaydın %4,8 kazanırdın, BIST 100'e koysaydın "
            "%2,5 kaybederdin (dolar olarak, temettüler dahil).") in written(app)
    assert "chart portfolio" in [toggle.key for toggle in app.toggle]


def test_each_code_that_is_left_out_is_named_once_in_the_order_of_the_boxes(panel, monkeypatch):
    for instrument, day in ((THYAO, date(2026, 6, 1)), ("EQUITY:XIST:ASELS", date(2026, 9, 1)),
                            (THYAO, date(2026, 10, 1)), (AAPL, date(2026, 9, 1))):
        keep(instrument, "1", "200", day)
    no_yahoo(panel, monkeypatch)

    app = panel.run()

    assert total(app) == "**Hepsi birlikte** (THYAO, ASELS hariç)"


def test_without_any_price_the_totals_tell_nothing_and_name_nothing(panel, monkeypatch):
    keep(THYAO, "100", "300", date(2026, 6, 1))
    keep(AAPL, "2", "200", date(2026, 9, 1), sold=("230", date(2026, 12, 31)))
    no_yahoo(panel, monkeypatch)

    app = panel.run()

    assert total(app) == "**Hepsi birlikte**"
    assert [metric(app, label)[0] for label in (
        "Değeri (TL)", "Değeri (dolar)", "Kazanç (TL)", "Kazanç (dolar)", "En büyük düşüş",
    )] == ["Belli değil"] * 5
    assert "SPY ve BIST 100 kıyası: Belli değil." in written(app)
    assert "chart portfolio" not in [toggle.key for toggle in app.toggle]


def test_the_open_risk_is_not_told_with_a_purchase_without_a_price(panel, monkeypatch):
    keep_the_example(THYAO="250", AAPL="210")
    no_yahoo(panel, monkeypatch)
    app = panel.run()

    plan(app)

    assert (risk(app), total_risk(app)) == ("", ["Belli değil"])
    app.radio(key="currency").set_value("Dolar").run()
    assert risk(app) == ""


def test_the_fall_is_not_told_without_the_closes_of_a_sold_purchase(panel, monkeypatch):
    keep(AAPL, "2", "200", date(2026, 9, 1))
    keep(THYAO, "100", "300", date(2026, 6, 1), sold=("330", date(2026, 9, 1)))
    no_yahoo(panel, monkeypatch)

    app = panel.run()

    assert metric(app, "Değeri (dolar)") == [r"460,00 \$"]  # what is held can be told
    assert metric(app, "En büyük düşüş") == ["Belli değil", "%0,0"]


def test_a_fall_that_the_closes_do_not_reach_says_why(panel):
    keep(ETH, "1", "100", date(2026, 6, 1))  # its closes begin in December

    app = panel.run()

    assert "ETH: Fiyat geçmişi alış gününe kadar gitmiyor, en büyük düşüşü hesaplanamadı." \
        in captions(app)
    assert metric(app, "En büyük düşüş") == ["Belli değil", "Belli değil"]
    assert metric(app, "Değeri (dolar)") == [r"100,00 \$"]  # the value stays


def test_an_unreadable_file_is_left_alone(panel):
    DEFAULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_PATH.write_bytes(b"not a list")

    app = panel.run()

    assert "Karnen okunamadı, dosyaya dokunmadım." in written(app)
    assert app.button(key="save_purchase").disabled
    assert app.text_input(key="open_risk").value == ""
    assert DEFAULT_PATH.read_bytes() == b"not a list"


# -- entering and changing ------------------------------------------------------------


def test_nothing_is_written_before_the_first_entry(panel):
    app = panel.run()

    assert "Henüz alış girmedin. Aldıklarını yazarsan ne kazandırdığını burada görürsün." \
        in written(app)
    assert not DEFAULT_PATH.exists()


@pytest.mark.parametrize("place, code, entered", [
    ("Borsa İstanbul", "thyao", THYAO), ("ABD borsası", "AAPL", AAPL), ("Kripto", "eth", ETH),
])
def test_a_purchase_is_entered_in_each_market(panel, place, code, entered):
    app = panel.run()

    buy(app, place, code, quantity="1.000", price="2,50", stop="2")

    [one] = PositionFile().load()
    assert (one.instrument, one.quantity, one.price, one.day, one.stop) == (
        entered, Decimal(1000), Decimal("2.50"), date(2026, 6, 1), Decimal(2))
    assert app.text_input(key="bought_code").value == ""  # the form is empty again
    assert app.text_input(key="bought_quantity").value == ""


@pytest.mark.parametrize("change, error", [
    ({"code": ""}, "Kodu: bu alanı doldur."),
    ({"quantity": "on"}, "Kaç adet aldın: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da "
     "2.500,50"),
    ({"price": "0"}, "Tanesini kaç TL'ye aldın: 0'dan büyük olmalı."),
    ({"day": "31.02.2026"}, "Ne zaman aldın: bunu tarih olarak okuyamadım. Örnek: 15.12.2026"),
    ({"day": "02.01.2027"}, "Ne zaman aldın: bugünden sonra olamaz."),
    ({"stop": "0"}, "Zararı kesme fiyatı (TL, varsa): 0'dan büyük olmalı."),
])
def test_a_wrong_field_is_named_and_nothing_is_lost(panel, change, error):
    app = panel.run()

    buy(app, **change)

    assert [element.value for element in app.error] == [error]
    assert not DEFAULT_PATH.exists()
    assert app.text_input(key="bought_price").value == change.get("price", "300")


@pytest.mark.parametrize("place, code", [
    ("Borsa İstanbul", "XXXXX"), ("ABD borsası", "XXXX"), ("Kripto", "NOPE"),
    ("Kripto", "ETH/USDT"),
])
def test_an_unknown_code_is_refused(panel, place, code):
    app = panel.run()

    buy(app, place, code)

    assert [element.value for element in app.text] == [
        f"{code} diye bir kod bulamadım. Yazımı kontrol et."]
    assert not DEFAULT_PATH.exists()
    assert app.text_input(key="bought_code").value == code  # what was typed stays


def silent_source(panel, monkeypatch):
    panel.service.answers["THYAO"] = NetworkError("no connection")
    panel.service.answers["ETH"] = NetworkError("no connection")


@pytest.mark.parametrize("place, code, silence, entered", [
    ("Borsa İstanbul", "THYAO", silent_source, THYAO),
    ("Borsa İstanbul", "THYAO", no_yahoo, THYAO),
    ("Kripto", "ETH", silent_source, ETH),
    ("ABD borsası", "DOWN", silent_source, "EQUITY:XNAS:DOWN"),
    ("ABD borsası", "AAPL", no_alpaca, AAPL),
])
def test_a_purchase_is_saved_when_the_source_gives_no_answer(
    panel, monkeypatch, place, code, silence, entered,
):
    silence(panel, monkeypatch)
    app = panel.run()

    buy(app, place, code)

    assert [one.instrument for one in PositionFile().load()] == [entered]


def test_a_purchase_is_sold(panel):
    one = keep(THYAO, "100", "300", date(2026, 6, 1))
    app = panel.run()
    press(app, f"sell {one.id}")

    app.text_input(key="sold_price").set_value("330")
    app.text_input(key="sold_day").set_value("31.05.2026")
    press(app, "save_sale")
    assert [element.value for element in app.error] == [
        "Ne zaman sattın: alış gününden önce olamaz."]
    app.text_input(key="sold_day").set_value("01.09.2026")
    press(app, "save_sale")

    [sold] = PositionFile().load()
    assert (sold.sold_price, sold.sold_day) == (Decimal(330), date(2026, 9, 1))
    assert "1 Haziran 2026'da tanesini 300,00 TL'den aldın, 1 Eylül 2026'da 330,00 TL'den " \
        "sattın." in written(app)
    assert metric(app, "Kazanç (TL)") == ["%10,0", "%10,0"]  # of all and of this one
    assert not metric(app, "Değeri (TL)")  # nothing is held any more


def test_degistir_shows_what_a_purchase_holds_and_kaydet_keeps_it(panel):
    one = keep(THYAO, "1234.567", "12.345", date(2026, 6, 1), stop="11")
    app = panel.run()
    before = DEFAULT_PATH.read_bytes()
    assert app.button(key=f"change {one.id}").label == "Değiştir"

    press(app, f"change {one.id}")

    assert [(element.label, element.value) for element in app.text_input
            if element.key.startswith("new_")] == [
        ("Kaç adet aldın?", "1.234,567"), ("Tanesini kaç TL'ye aldın?", "12,345"),
        ("Ne zaman aldın?", "01.06.2026"), ("Zararı kesme fiyatı (TL, varsa)", "11"),
    ]
    assert ("Kod yanlışsa alışı sil ve yeniden ekle. Hisse bölündüyse yeni adedi ve "
            "fiyatları yaz.") in [element.value for element in app.caption]
    press(app, "save_change")
    assert DEFAULT_PATH.read_bytes() == before
    assert "new_price" not in [element.key for element in app.text_input]  # closed again


def test_deleting_asks_first(panel):
    one, other = keep_the_example()
    app = panel.run()

    press(app, f"delete {one.id}")
    assert "Bu alışı listeden silmek istediğine emin misin?" in written(app)
    press(app, "delete_no")
    assert len(PositionFile().load()) == 2

    press(app, f"delete {one.id}")
    press(app, "delete_yes")
    assert [each.id for each in PositionFile().load()] == [other.id]


# -- the sources --------------------------------------------------------------------


@pytest.mark.parametrize("instrument, since, limit", [
    (THYAO, None, 300),
    (THYAO, date(2026, 6, 1), 300),  # never fewer than for the state of a market
    (THYAO, date(2020, 1, 2), 2557),  # the days since then, as in every market
    (AAPL, date(2020, 1, 2), 2557),
    (AAPL, date(1990, 1, 1), 5000),
    (ETH, date(2020, 1, 2), 1000),
    (ETH, date(2026, 9, 1), 400),
])
def test_how_many_days_are_asked_for(instrument, since, limit):
    service = FakeService()

    closed_candles(
        service, instrument_from_canonical_id(instrument), now=NOW, since=since)

    assert [asked[1] for asked in service.asked] == [limit]


def test_an_old_purchase_of_borsa_istanbul_reaches_back_to_it(panel):
    keep(THYAO, "100", "300", date(2020, 1, 17))  # closes are asked from 15 days before

    panel.run()

    assert ("THYAO", 2557, AdjustmentPolicy.SPLIT_ADJUSTED) in panel.service.asked
    assert panel.bank.calls == [(date(2020, 1, 17), date(2027, 1, 1))]


def test_an_old_purchase_has_its_value_after_the_calendar_of_the_exchange_ends(
    panel, monkeypatch,
):
    monkeypatch.setattr(
        "trade_tool.panel.market_section._now",
        lambda: datetime(2028, 2, 1, 12, tzinfo=timezone.utc),
    )
    panel.service.answers["THYAO"] = candles({"2024-03-15": 300, "2028-01-31": 450})
    keep(THYAO, "100", "300", date(2024, 3, 15))

    app = panel.run()

    assert metric(app, "Değeri (TL)") == ["45.000,00 TL"]


def test_a_young_stock_bought_on_its_second_day_has_all_its_figures(panel):
    days = pd.date_range(end="2026-12-31", periods=30, freq="D")
    closes = [10] * 28 + [9, 12]
    panel.service.answers["THYAO"] = candles(
        {str(day.date()): close for day, close in zip(days, closes)})
    keep(THYAO, "100", "10", days[1].date())

    app = panel.run()

    assert metric(app, "Değeri (TL)") == ["1.200,00 TL"]
    assert metric(app, "Kazanç (TL)") == ["%20,0", "%20,0"]  # of all and of this one
    assert metric(app, "En büyük düşüş") == ["%10,0", "%10,0"]


@pytest.mark.parametrize("stop, line", [  # the last close of THYAO is 360
    (None, []),
    ("250", ["Zararı kesme fiyatın 250,00 TL."]),
    ("360", ["Zararı kesme fiyatın 360,00 TL, fiyat buraya indi."]),
    ("400", ["Zararı kesme fiyatın 400,00 TL, fiyat buraya indi."]),
], ids=["no-stop", "above-it", "at-it", "below-it"])
def test_the_box_of_a_purchase_shows_its_stop(panel, stop, line):
    keep(THYAO, "100", "300", date(2026, 6, 1), stop=stop)

    app = panel.run()

    assert [text for text in written(app) if text.startswith("Zararı kesme")] == line


def test_the_stop_is_not_reached_without_a_close_since_the_purchase(panel):
    keep(THYAO, "100", "300", date(2027, 1, 1), stop="400")  # the closes end the day before

    app = panel.run()

    assert "Henüz kapanış yok." in written(app)
    assert "Zararı kesme fiyatın 400,00 TL." in written(app)


def test_the_line_of_the_stop_follows_a_changed_stop(panel):
    one = keep(THYAO, "100", "300", date(2026, 6, 1), stop="250")
    app = panel.run()

    press(app, f"change {one.id}")
    app.text_input(key="new_stop").set_value("360")
    press(app, "save_change")

    assert "Zararı kesme fiyatın 360,00 TL, fiyat buraya indi." in written(app)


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


def test_a_coin_with_only_a_running_day_is_bought_and_says_why_it_has_no_value(panel):
    only_a_running_day(panel.service, "ETH")
    app = panel.run()

    buy(app, "Kripto", "ETH")

    assert [one.instrument for one in PositionFile().load()] == [ETH]
    assert "ETH: Fiyat geçmişi çok kısa." in captions(app)


def test_typing_asks_no_source_again(panel):
    keep_the_example()
    app = panel.run()
    asked, calls = list(panel.service.asked), list(panel.bank.calls)
    assert len(calls) == 1  # one call of the bank for the whole page

    for key, text in (("capital", "100.000"), ("entry", "50"), ("stop", "47")):
        app.text_input(key=key).set_value(text)
    app.run()

    assert (panel.service.asked, panel.bank.calls) == (asked, calls)


def test_the_box_of_the_bist_100(panel):
    app = panel.run()

    assert "31 Aralık kapanışı: 11.234,56 (öncekine göre %2,1 yükseldi)" in written(app)
    assert panel.bank.calls == [(date(2025, 11, 7), date(2027, 1, 1))]  # 420 days
    assert "TCMB EVDS" in next(c for c in captions(app) if c.startswith("Fiyatlar son"))


def test_a_failure_of_the_bank_is_kept_until_the_prices_are_asked_anew(panel):
    panel.bank.answer = NetworkError("no connection")
    app = panel.run()
    not_now = 'Fiyat şu an alınamadı. Biraz sonra "Fiyatları yenile" düğmesine bas.'
    assert not_now in written(app)

    panel.bank.answer = (BIST_PRICE, by_day(BIST_TOTAL), by_day(RATE))
    app.run()
    assert not_now in written(app) and len(panel.bank.calls) == 1
    next(b for b in app.button if b.label == "Fiyatları yenile").click().run()

    assert "31 Aralık kapanışı: 11.234,56 (öncekine göre %2,1 yükseldi)" in written(app)


# -- the open risk in the calculator --------------------------------------------------


def risk(app):
    return app.text_input(key="open_risk").value


def total_risk(app):
    return metric(app, "Tüm alışlarının toplam riski")


def plan(app):
    for key, text in (("capital", "100.000"), ("entry", "50"), ("stop", "47")):
        app.text_input(key=key).set_value(text)
    app.run()


def test_the_open_risk_is_that_of_karnem_in_the_chosen_money(panel):
    keep_the_example(THYAO="320", AAPL="210")  # 4.000 TL and 40 dollars above the stops
    keep(ETH, "1", "100", date(2026, 12, 30))  # without a stop
    app = panel.run()

    plan(app)

    assert risk(app) == "6.000,00"
    assert total_risk(app) == ["6.498,00 TL (%6,5)"]
    assert "Karnendeki zararı kesme fiyatlarından hesapladım." in captions(app)
    assert "1 alışının zararı kesme fiyatı yok, bu sayıya girmedi." in captions(app)

    app.radio(key="currency").set_value("Dolar").run()
    assert risk(app) == "120,00"


def test_a_typed_open_risk_stays(panel):
    keep_the_example(THYAO="320")
    app = panel.run()
    app.radio(key="currency").set_value("Dolar").run()
    app.text_input(key="open_risk").set_value("1.000").run()

    buy(app, "Kripto", "ETH", quantity="1", price="100", day="30.12.2026", stop="50")

    assert risk(app) == "1.000"
    assert "Karnendeki zararı kesme fiyatlarından hesapladım." not in captions(app)

    app.text_input(key="open_risk").set_value("").run()  # empty: that of Karnem again
    assert risk(app) == "130,00"


def test_an_open_risk_that_cannot_be_told_is_not_zero(panel, monkeypatch):
    keep(ETH, "1", "100", date(2026, 12, 30), stop="50")
    monkeypatch.delenv("EVDS_API_KEY")  # a dollar risk has no lira
    app = panel.run()

    plan(app)

    assert risk(app) == ""
    assert total_risk(app) == ["Belli değil"]
    assert "Karnendeki açık risk belli değil. Biliyorsan kendin yaz." in captions(app)


# -- the pictures (#289) --------------------------------------------------------------


def pictures(app):
    return [json.loads(chart.proto.spec)["data"] for chart in app.get("plotly_chart")]


def test_the_picture_of_the_bist_100_asks_nothing_more(panel):
    app = panel.run()
    asked, calls = list(panel.service.asked), list(panel.bank.calls)

    app.toggle(key="chart bist").set_value(True).run()

    assert (panel.service.asked, panel.bank.calls) == (asked, calls)
    [[index, average]] = pictures(app)
    assert (index["name"], average["name"]) == ("Endeks", "200 günlük ortalama")
    assert (len(index["y"]), len(average["y"])) == (300, 101)  # from the 200th close on
    assert (index["y"][-1], index["customdata"][-1]) == (11_234.56, "11.234,56")  # no sign


@pytest.mark.parametrize("stop, names", [
    (None, ["Fiyat", "Alış fiyatın"]),
    ("250", ["Fiyat", "Alış fiyatın", "Zararı kesme fiyatın"]),
], ids=["without-a-stop", "with-a-stop"])
def test_the_picture_of_a_purchase_begins_on_its_day(panel, stop, names):
    one = keep(THYAO, "100", "300", date(2026, 9, 1), stop=stop)  # there is a close before it
    app = panel.run()
    asked = list(panel.service.asked)

    app.toggle(key=f"chart {one.id}").set_value(True).run()

    assert panel.service.asked == asked  # the closes of the purchase are there already
    [lines] = pictures(app)
    assert [line["name"] for line in lines] == names
    assert {tuple(line["x"]) for line in lines} == {("2026-09-01", "2026-12-31")}
    assert lines[0]["customdata"] == ["300,00 TL", "360,00 TL"]
    assert [line["y"] for line in lines[1:]] == [[float(level)] * 2 for level in ("300", stop)
                                                 if level]


@pytest.mark.parametrize("day", [date(2026, 12, 31), date(2027, 1, 1)],
                         ids=["one-close", "none"])
def test_a_purchase_with_less_than_two_closes_has_no_switch(panel, day):
    one = keep(THYAO, "100", "360", day)

    app = panel.run()

    assert f"chart {one.id}" not in [toggle.key for toggle in app.toggle]


# -- the picture of the whole portfolio (#290) ----------------------------------------


def test_the_picture_of_the_open_purchases(panel):
    keep_the_example()
    app = panel.run()
    asked, calls = list(panel.service.asked), list(panel.bank.calls)
    assert pictures(app) == []  # off at the start

    app.toggle(key="chart portfolio").set_value(True).run()

    assert (panel.service.asked, panel.bank.calls) == (asked, calls)
    [lines] = pictures(app)
    assert [line["name"] for line in lines] == [
        "Koyduğun para", "Değeri", "SPY'ye koysaydın", "BIST 100'e koysaydın"]
    assert lines[1]["x"] == ["2026-06-01", "2026-09-01", "2026-12-31"]
    assert lines[1]["customdata"][-1] == "1.180,00 $"  # as in the box
    [names] = [each.proto.body for each in app.get("html") if "flex-wrap" in each.proto.body]
    assert "Koyduğun para" in names  # the page writes them
    sentence = "Satmadığın alışlar, dolar olarak, temettüler yalnızca kıyasta."
    assert sentence in captions(app)


def test_the_days_are_calculated_only_while_the_switch_is_on(panel, monkeypatch):
    keep_the_example()
    monkeypatch.setattr("trade_tool.panel.portfolio_section.open_by_day", None)  # a call fails

    app = panel.run()

    assert "chart portfolio" in [toggle.key for toggle in app.toggle]


@pytest.mark.parametrize("purchases, missing", [
    ([("EQUITY:XNAS:MSFT", "1", "10", date(2026, 6, 1))], None),  # no prices of it
    (BOUGHT, "EVDS_API_KEY"),  # no dollar rate for the purchase in lira
    ([(AAPL, "2", "230", date(2027, 1, 1))], None),
], ids=["no-value", "no-dollar-rate", "one-day-only"])
def test_the_portfolio_has_no_switch_without_all_it_takes(panel, monkeypatch, purchases, missing):
    for each in purchases:
        keep(*each)
    if missing:
        monkeypatch.delenv(missing)

    app = panel.run()

    assert "chart portfolio" not in [toggle.key for toggle in app.toggle]


# -- first steps on an empty panel (#298) ----------------------------------------------

FIRST_STEPS = (
    "Nereden başlayacaksın?\n"
    '1. "Listeme ekle" bölümünü aç ve takip ettiğin hisseyi ya da kriptoyu ekle.\n'
    '2. Bir şey almayı düşünürsen "Ne kadar alabilirim?" kaç adet alabileceğini hesaplar.\n'
    '3. Aldıklarını "Karnem" bölümüne yaz, ne kazandırdıklarını orada görürsün.'
)


def told_where_to_begin(app):
    return FIRST_STEPS in [box.value for box in app.info]


def test_an_empty_panel_says_where_to_begin(panel):
    assert told_where_to_begin(panel.run())


def test_the_box_goes_at_once_with_the_first_entry_of_the_list(panel):
    app = panel.run()
    assert told_where_to_begin(app)
    app.radio(key="place").set_value("Kripto")
    app.text_input(key="code").set_value("ETH")

    next(button for button in app.button if button.label == "Ekle").click().run()

    assert not told_where_to_begin(app)


def test_the_box_goes_at_once_with_the_first_purchase(panel):
    app = panel.run()
    assert told_where_to_begin(app)

    buy(app)

    assert not told_where_to_begin(app)


@pytest.mark.parametrize("path", [WATCHLIST_PATH, DEFAULT_PATH], ids=["the-list", "karnem"])
def test_a_file_that_cannot_be_read_is_not_empty(panel, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")

    app = panel.run()

    assert not told_where_to_begin(app)


# -- from the calculator into Karnem (#294) --------------------------------------------

FROM_CALCULATOR = (
    "Hesaptaki sayıları yazdım. Gerçekten aldığın adedi ve fiyatı düzelt, sonra Kaydet'e bas."
)


def calculated(panel, choice="", currency="TL", kind="Hisse (tam adet)", capital="100.000",
               entry="50", stop="47"):
    """The page with an answer of the calculator, for an entry of the list or for *currency*
    and *kind*, and the given money and prices."""
    WatchlistStore(str(WATCHLIST_PATH)).save([THYAO, AAPL, ETH])
    app = panel.run()
    if choice:
        app.selectbox(key="choice").set_value(choice).run()
    else:
        app.radio(key="currency").set_value(currency).run()
        app.radio(key="kind").set_value(kind)
    for key, text in (("capital", capital), ("entry", entry), ("stop", stop)):
        app.text_input(key=key).set_value(text)
    app.run()
    assert len(app.exception) == 0
    return app


def form(app):
    """What the form of Karnem holds."""
    return (app.radio(key="bought_place").value, *(
        app.text_input(key=key).value for key in (
            "bought_code", "bought_quantity", "bought_price", "bought_stop", "bought_day")))


def opened_and_told(app):
    """Whether the form is open, and whether it says where its numbers come from."""
    return app.session_state["bought_open"], FROM_CALCULATOR in [box.value for box in app.info]


@pytest.mark.parametrize("choice, currency, kind, place, code, quantity, price, stop", [
    (THYAO, None, None, "Borsa İstanbul", "THYAO", "166", "50", "47"),
    (AAPL, None, None, "ABD borsası", "AAPL", "166", "50", "47"),
    (ETH, None, None, "Kripto", "ETH", "166,666666", "50", "47"),
    # a coin calculated in lira: its form reads dollars, so no price goes along
    ("", "TL", "Kripto (küsuratlı)", "Kripto", "", "166,666666", "", ""),
    ("", "TL", "Hisse (tam adet)", "Borsa İstanbul", "", "166", "50", "47"),
    ("", "Dolar", "Hisse (tam adet)", "ABD borsası", "", "166", "50", "47"),
], ids=["bist", "us", "coin", "own-coin", "own-lira", "own-dollars"])
def test_the_button_fills_the_form(
    panel, choice, currency, kind, place, code, quantity, price, stop,
):
    app = calculated(panel, choice, currency, kind)

    press(app, "to_karnem")

    assert form(app) == (place, code, quantity, price, stop, "01.01.2027")


def test_the_button_replaces_what_was_typed_and_takes_the_day_of_istanbul(panel, monkeypatch):
    app = calculated(panel, ETH)
    app.text_input(key="bought_code").set_value("ZZZ")
    app.text_input(key="bought_day").set_value("01.06.2026")
    late = datetime(2027, 1, 1, 22, tzinfo=timezone.utc)  # 2 January in Istanbul
    monkeypatch.setattr("trade_tool.panel.market_section._now", lambda: late)

    press(app, "to_karnem")

    assert form(app)[1::4] == ("ETH", "02.01.2027")


def test_the_button_takes_the_fields_as_they_are_when_it_is_pressed(panel):
    app = calculated(panel, THYAO)  # 166 of them at 50
    app.text_input(key="entry").set_value("57")  # no Enter: the button is pressed at once

    press(app, "to_karnem")

    assert form(app)[2:4] == ("50", "57")


def test_the_button_leaves_the_switches_further_down_as_they_were(panel):
    app = calculated(panel)
    switch = f"chart {BITCOIN}"  # of Bitcoin's box, which a run draws after the answer
    app.toggle(key=switch).set_value(True).run()

    press(app, "to_karnem")

    assert app.toggle(key=switch).value


@pytest.mark.parametrize("capital, stop", [("50", "47"), ("100.000", "")],
                         ids=["not-one-can-be-bought", "a-field-missing"])
def test_there_is_no_button_without_a_quantity(panel, capital, stop):
    app = calculated(panel, capital=capital, stop=stop)

    assert "to_karnem" not in [button.key for button in app.button]


def test_only_kaydet_writes_the_file_with_what_was_corrected(panel):
    app = calculated(panel, THYAO, capital="1.000.000")  # 1.666 of them

    press(app, "to_karnem")
    assert PositionFile().load() == []  # the button writes nothing
    app.text_input(key="bought_price").set_value("51,25")
    press(app, "save_purchase")

    [one] = PositionFile().load()
    assert (one.instrument, one.quantity, one.price, one.stop, one.day) == (
        THYAO, Decimal("1666"), Decimal("51.25"), Decimal("47"), date(2027, 1, 1))


def test_a_coin_bought_by_the_billion_is_kept_in_whole_units(panel):
    # 100.000 dollars buy 8.064.516.129,032258 of them: more digits than a field takes
    app = calculated(panel, ETH, entry="0,0000124", stop="0,00001234")

    press(app, "to_karnem")
    press(app, "save_purchase")

    [one] = PositionFile().load()
    assert (one.quantity, one.price) == (Decimal("8064516129"), Decimal("0.0000124"))


def test_the_form_stays_filled_open_and_told_until_the_purchase_is_saved(panel):
    app = calculated(panel)  # without an entry of the list: there is no code
    assert opened_and_told(app) == (False, False)

    press(app, "to_karnem")
    press(app, "save_purchase")  # nothing is written without a code

    assert "Kodu: bu alanı doldur." in [error.value for error in app.error]
    assert (opened_and_told(app), form(app)[2]) == ((True, True), "166")
    app.text_input(key="bought_code").set_value("THYAO")
    press(app, "save_purchase")
    assert opened_and_told(app) == (False, False)
    assert form(app)[1:] == ("",) * 5


# -- selling a part, changing a purchase, taking back a sale (#303) --------------------

TAKE_BACK = "Bu satışı geri almak istediğine emin misin? Alış yeniden elinde sayılır."
CHANGED = "Bu alış bu arada değişmiş, bir şey yazmadım."


def errors(app):
    return [element.value for element in app.error]


def sell(app, quantity):
    for key, text in (("sold_quantity", quantity), ("sold_price", "330"),
                      ("sold_day", "01.09.2026")):
        app.text_input(key=key).set_value(text)
    press(app, "save_sale")


def held_and_sold():
    return [(each.quantity, each.sold_day is None) for each in PositionFile().load()]


def test_a_part_is_sold_and_then_a_part_of_the_rest(panel):
    one = keep(THYAO, "120", "300", date(2026, 6, 1), stop="250")
    app = panel.run()

    for quantity, filled in (("40", "120"), ("30", "80")):
        press(app, f"sell {one.id}")
        assert app.text_input(key="sold_quantity").value == filled
        sell(app, quantity)

    assert held_and_sold() == [(40, False), (30, False), (50, True)]
    assert PositionFile().load()[-1].id == one.id
    assert {each.stop for each in PositionFile().load()} == {Decimal(250)}
    assert "**THYAO** · 50 adet" in written(app)


@pytest.mark.parametrize("typed, sentence", [
    ("121", "Kaç adet sattın: elinde 120 adet var."),
    ("", "Kaç adet sattın: bu alanı doldur."),
    ("çok", "Kaç adet sattın: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da 2.500,50"),
], ids=["more-than-held", "nothing", "no-number"])
def test_a_quantity_that_cannot_be_sold_is_named_and_nothing_is_written(panel, typed, sentence):
    one = keep(THYAO, "120", "300", date(2026, 6, 1))
    app = panel.run()
    press(app, f"sell {one.id}")
    before = DEFAULT_PATH.read_bytes()

    sell(app, typed)

    assert errors(app) == [sentence]
    assert DEFAULT_PATH.read_bytes() == before


def test_what_is_held_is_what_the_file_says_when_the_sale_is_saved(panel):
    one = keep(THYAO, "120", "300", date(2026, 6, 1))
    app = panel.run()
    press(app, f"sell {one.id}")  # filled with 120
    PositionFile().sell(one.id, Decimal(100), Decimal(330), date(2026, 9, 1))  # elsewhere

    sell(app, "120")

    assert errors(app) == ["Kaç adet sattın: elinde 20 adet var."]
    assert held_and_sold() == [(100, False), (20, True)]


@pytest.mark.parametrize("field, typed, changes", [
    ("new_quantity", "80", {"quantity": Decimal(80)}),
    ("new_price", "310,50", {"price": Decimal("310.50")}),
    ("new_day", "2.6.2026", {"day": date(2026, 6, 2)}),
    ("new_stop", "320", {"stop": Decimal(320)}),
    ("new_stop", "", {"stop": None}),
], ids=["quantity", "price", "day", "stop", "stop-taken-away"])
def test_one_field_of_a_purchase_is_changed(panel, field, typed, changes):
    one = keep(THYAO, "100", "300", date(2026, 6, 1), stop="250")
    app = panel.run()
    press(app, f"change {one.id}")

    app.text_input(key=field).set_value(typed)
    press(app, "save_change")

    assert PositionFile().load() == [replace(one, **changes)]
    assert not errors(app)


@pytest.mark.parametrize("field, typed, sentence", [
    ("new_quantity", "", "Kaç adet aldın: bu alanı doldur."),
    ("new_price", "0", "Tanesini kaç TL'ye aldın: 0'dan büyük olmalı."),
    ("new_day", "02.01.2027", "Ne zaman aldın: bugünden sonra olamaz."),
    ("new_stop", "yok", "Zararı kesme fiyatı (TL, varsa): bunu sayı olarak okuyamadım. "
                        "Örnek: 100.000 ya da 2.500,50"),
], ids=["quantity", "price", "day", "stop"])
def test_a_wrong_field_of_a_change_is_named_and_nothing_is_written(
    panel, field, typed, sentence,
):
    one = keep(THYAO, "100", "300", date(2026, 6, 1), stop="250")
    app = panel.run()
    press(app, f"change {one.id}")
    before = DEFAULT_PATH.read_bytes()

    app.text_input(key=field).set_value(typed)
    press(app, "save_change")

    assert errors(app) == [sentence]
    assert DEFAULT_PATH.read_bytes() == before


@pytest.mark.parametrize("drawn_again", [False, True], ids=["at-once", "after-a-new-run"])
def test_a_change_never_writes_over_what_was_done_elsewhere(panel, drawn_again):
    one = keep(THYAO, "120", "300", date(2026, 6, 1))
    app = panel.run()
    press(app, f"change {one.id}")  # filled with 120
    PositionFile().sell(one.id, Decimal(50), Decimal(330), date(2026, 9, 1))  # elsewhere
    if drawn_again:
        app.run()

    press(app, "save_change")

    assert held_and_sold() == [(50, False), (70, True)]
    assert errors(app) == ([] if drawn_again else [CHANGED])
    if not drawn_again:  # the fields show what the purchase holds now
        assert app.text_input(key="new_quantity").value == "70"


def test_a_sale_is_taken_back_after_asking(panel):
    one = keep(THYAO, "100", "300", date(2026, 6, 1), stop="250",
               sold=("330", date(2026, 9, 1)))
    app = panel.run()

    press(app, f"unsell {one.id}")
    assert app.button(key=f"unsell {one.id}").label == "Satışı geri al"
    assert TAKE_BACK in written(app)
    press(app, "unsell_no")
    assert PositionFile().load() == [one] and TAKE_BACK not in written(app)

    press(app, f"unsell {one.id}")
    press(app, "unsell_yes")

    assert PositionFile().load() == [replace(one, sold_price=None, sold_day=None)]
    assert app.button(key=f"sell {one.id}")  # open again, with its buttons


def test_a_sold_part_comes_back_as_a_purchase_of_its_own(panel):
    one = keep(THYAO, "100", "300", date(2026, 6, 1))
    PositionFile().sell(one.id, Decimal(40), Decimal(330), date(2026, 9, 1))
    part = PositionFile().load()[0]
    app = panel.run()

    press(app, f"unsell {part.id}")
    press(app, "unsell_yes")

    assert [(each.id, each.quantity, each.sold_day) for each in PositionFile().load()] == [
        (part.id, 40, None), (one.id, 60, None)]


def test_only_one_action_is_open_also_under_a_sale(panel):
    held = keep(THYAO, "100", "300", date(2026, 6, 1))
    sold = keep(THYAO, "5", "300", date(2026, 6, 1), sold=("330", date(2026, 9, 1)))
    app = panel.run()
    press(app, f"change {held.id}")

    press(app, f"unsell {sold.id}")

    assert TAKE_BACK in written(app)
    assert "new_quantity" not in [element.key for element in app.text_input]
    press(app, f"delete {held.id}")
    assert TAKE_BACK not in written(app)



# -- lira and dollars (#305) ----------------------------------------------------------

COIN_PRICE = "TL ile aldıysan o günün dolar fiyatını yaz."


def labels(app, *keys):
    return [app.text_input(key=key).label for key in keys]


def told_to_type(money):
    return f"Hesaptaki adedi yazdım. Fiyatları {money} olarak sen yaz, sonra Kaydet'e bas."


def test_the_form_asks_in_the_money_of_the_market_and_keeps_what_was_typed(panel):
    app = panel.run()
    app.text_input(key="bought_price").set_value("300")
    app.text_input(key="bought_stop").set_value("250")

    for place, to, money in (("Borsa İstanbul", "TL'ye", "TL"),
                             ("ABD borsası", "dolara", "dolar"), ("Kripto", "dolara", "dolar")):
        app.radio(key="bought_place").set_value(place).run()

        assert labels(app, "bought_price", "bought_stop") == [
            f"Tanesini kaç {to} aldın?", f"Zararı kesme fiyatı ({money}, varsa)"]
        assert (COIN_PRICE in captions(app)) == (place == "Kripto")
        assert [app.text_input(key=key).value for key in ("bought_price", "bought_stop")] == [
            "300", "250"]

    app.text_input(key="bought_price").set_value("")
    press(app, "save_purchase")
    assert "Tanesini kaç dolara aldın: bu alanı doldur." in errors(app)


@pytest.mark.parametrize("instrument, to, money", [
    (THYAO, "TL'ye", "TL"), (AAPL, "dolara", "dolar"), (ETH, "dolara", "dolar"),
], ids=["bist", "us", "coin"])
def test_a_sale_and_a_change_ask_in_the_money_of_the_market(panel, instrument, to, money):
    one = keep(instrument, "10", "100", date(2026, 6, 1))
    app = panel.run()

    press(app, f"sell {one.id}")
    assert labels(app, "sold_price") == [f"Tanesini kaç {to} sattın?"]
    press(app, "save_sale")
    assert f"Tanesini kaç {to} sattın: bu alanı doldur." in errors(app)

    press(app, f"change {one.id}")
    assert labels(app, "new_price", "new_stop") == [
        f"Tanesini kaç {to} aldın?", f"Zararı kesme fiyatı ({money}, varsa)"]
    app.text_input(key="new_price").set_value("")
    app.text_input(key="new_stop").set_value("yok")
    press(app, "save_change")
    assert errors(app) == [
        f"Tanesini kaç {to} aldın: bu alanı doldur.",
        f"Zararı kesme fiyatı ({money}, varsa): bunu sayı olarak okuyamadım. "
        "Örnek: 100.000 ya da 2.500,50",
    ]


@pytest.mark.parametrize("instrument, day, warning", [
    (AAPL, date(2026, 9, 1), "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış ya da TL "
     "olarak yazmış olabilirsin, hisse de bölünmüş olabilir. Değiştir'e bas, adedi ve fiyatı "
     "dolar olarak yaz."),
    (ETH, date(2026, 12, 30), "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış ya da TL "
     "olarak yazmış olabilirsin. Değiştir'e bas, fiyatı dolar olarak yaz."),
], ids=["us-stock", "coin"])
def test_a_dollar_price_far_from_its_day_may_have_been_typed_in_lira(
    panel, instrument, day, warning,
):
    keep(instrument, "1", "9000", day)  # the closes of those days: 200 and 100

    app = panel.run()

    assert [element.value for element in app.warning] == [warning]


@pytest.mark.parametrize("choice, currency, kind, by_hand, wanted", [
    ("", "TL", "Kripto (küsuratlı)", None, "dolar"),
    (ETH, None, None, "TL", "dolar"),
    (AAPL, None, None, "TL", "dolar"),
    (THYAO, None, None, "Dolar", "TL"),
], ids=["own-coin-in-lira", "coin-turned-to-lira", "us-turned-to-lira", "bist-turned-to-dollars"])
def test_no_price_is_handed_over_in_the_wrong_money(
    panel, choice, currency, kind, by_hand, wanted,
):
    app = calculated(panel, choice, currency, kind)
    if by_hand:
        app.radio(key="currency").set_value(by_hand).run()
        app.text_input(key="capital").set_value("100.000").run()  # the click emptied it
    app.text_input(key="bought_price").set_value("999")

    press(app, "to_karnem")

    assert form(app)[3:5] == ("", "")
    assert [box.value for box in app.info] == [told_to_type(wanted)]


def test_the_sentence_over_a_form_without_prices_follows_its_market(panel):
    app = calculated(panel, ETH)
    app.radio(key="currency").set_value("TL").run()
    app.text_input(key="capital").set_value("100.000").run()  # the click emptied it
    press(app, "to_karnem")

    app.radio(key="bought_place").set_value("Borsa İstanbul").run()

    assert [box.value for box in app.info] == [told_to_type("TL")]


# -- a price against its day --------------------------------------------------------

# The lowest price, the highest and the close of each day. The day before 2 June is wide.
THYAO_DAYS = {
    "2026-06-01": (200, 400, 300),
    "2026-06-02": (290, 305, 300),
    "2026-12-31": (355, 365, 360),
}


def traded(days: dict) -> pd.DataFrame:
    """Candles of the lowest price, the highest and the close of each day."""
    low, high, close = ([float(each[part]) for each in days.values()] for part in range(3))
    return pd.DataFrame(
        {"open": close, "high": high, "low": low, "close": close, "volume": 1.0},
        index=pd.to_datetime(list(days), utc=True),
    )


def of_its_day(app):
    """The captions about the price or the day of a purchase."""
    return [text for text in captions(app)
            if "arasındaydı" in text or "borsa kapalıydı" in text]


@pytest.mark.parametrize("price, typed", [
    ("345", "345,00"),  # above its day, which alone counts for a stock
    ("280", "280,00"),  # below it
    ("308.06", "308,06"),  # just more than 1% above the highest
    ("287.09", "287,09"),  # and below the lowest
    ("308.05", None),  # 1% above is not more than 1%
    ("287.10", None),
])
def test_a_price_outside_what_was_traded_on_its_day_is_said(panel, price, typed):
    panel.service.answers["THYAO"] = traded(THYAO_DAYS)
    keep(THYAO, "100", price, date(2026, 6, 2))

    app = panel.run()

    assert of_its_day(app) == ([] if typed is None else [
        f"2 Haziran 2026'da fiyatı 290,00 TL ile 305,00 TL arasındaydı, sen {typed} TL "
        "yazmışsın. Birkaç alışın ortalamasıysa sorun yok. Değilse fiyatı ve günü kontrol et; "
        "hisse sonradan bölündüyse yeni adedi ve fiyatı yaz."])
    assert not app.warning


def test_a_coin_is_held_against_its_day_and_the_day_before(panel):
    panel.service.answers["ETH"] = traded({
        "2026-12-29": (50, 400, 200), "2026-12-30": (190, 200, 195),
        "2026-12-31": (200, 210, 205),
    })
    keep(ETH, "1", "192", date(2026, 12, 31))  # only the day before holds it
    keep(ETH, "1", "160", date(2026, 12, 31))

    app = panel.run()

    assert of_its_day(app) == [
        r"31 Aralık 2026'da fiyatı 190,00 \$ ile 210,00 \$ arasındaydı, sen 160,00 \$ "
        "yazmışsın. Birkaç alışın ortalamasıysa sorun yok. Değilse fiyatı ve günü kontrol et."]


def test_a_price_far_from_its_day_gets_the_warning_and_no_line(panel):
    panel.service.answers["THYAO"] = traded(THYAO_DAYS)
    keep(THYAO, "100", "400", date(2026, 6, 2))

    app = panel.run()

    assert len(app.warning) == 1
    assert of_its_day(app) == []


@pytest.mark.parametrize("price, warnings", [("345", 0), ("1000", 1)])
def test_a_day_without_trading_is_said_and_its_price_is_not_looked_at(panel, price, warnings):
    panel.service.answers["THYAO"] = traded(THYAO_DAYS)
    keep(THYAO, "100", price, date(2026, 6, 15))

    app = panel.run()

    assert of_its_day(app) == ["15 Haziran 2026'da borsa kapalıydı, günü kontrol et."]
    assert len(app.warning) == warnings


@pytest.mark.parametrize("day, yahoo", [
    (date(2026, 6, 15), False),  # no prices
    (date(2026, 5, 1), True),  # closes that begin after the purchase
    (date(2027, 1, 1), True),  # a purchase of today: its day has no close yet
])
def test_there_is_no_line_where_it_cannot_be_told(panel, day, yahoo):
    panel.service.answers["THYAO"] = traded(THYAO_DAYS)
    save_yahoo(yahoo, SETTINGS_PATH)
    keep(THYAO, "100", "345", day)

    app = panel.run()

    assert of_its_day(app) == []


# -- what was paid and what it is worth ---------------------------------------------


def paid(app):
    return [text for text in written(app) if text.startswith("Toplam ")]


def test_an_open_purchase_says_what_was_paid_and_what_it_is_worth(panel):
    keep_the_example(THYAO="270")

    app = panel.run()

    lira = "Toplam 30.000,00 TL ödedin, şimdi 36.000,00 TL ediyor."
    assert paid(app) == [r"Toplam 400,00 \$ ödedin, şimdi 460,00 \$ ediyor.", lira]
    texts = written(app)  # the line stands between the first sentence and the stop
    at = texts.index(lira)
    assert "tanesini 300,00 TL'den aldın" in texts[at - 1]
    assert texts[at + 1].startswith("Zararı kesme fiyatın")


@pytest.mark.parametrize("day, yahoo", [
    (date(2026, 6, 1), False),  # without a price
    (date(2027, 1, 1), True),  # before its first close
])
def test_a_purchase_without_a_value_says_only_what_was_paid(panel, day, yahoo):
    save_yahoo(yahoo, SETTINGS_PATH)
    keep(THYAO, "100", "300", day)

    app = panel.run()

    assert paid(app) == ["Toplam 30.000,00 TL ödedin."]


def test_a_sale_says_what_was_paid_and_what_it_brought(panel):
    save_yahoo(False, SETTINGS_PATH)  # a sale needs no price
    keep(THYAO, "100", "300", date(2026, 6, 1), sold=("350", date(2026, 9, 1)))

    app = panel.run()

    assert paid(app) == ["Toplam 30.000,00 TL ödedin, eline 35.000,00 TL geçti."]
