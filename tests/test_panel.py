"""The panel (issue #267): the position size, the Turkish numbers and the page."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from trade_tool.panel.position_size import plan_position
from trade_tool.panel.turkish_numbers import read_number, write_number

ROOT = Path(__file__).resolve().parents[1]

FIRST_CASE = {
    "capital": Decimal("100000"), "entry_price": Decimal("50"), "stop_price": Decimal("47"),
    "risk_pct": Decimal("0.5"), "whole_units": True,
}


@pytest.mark.parametrize(
    "capital, entry, stop, risk, whole, quantity, value, loss, limited",
    [
        ("100000", "50", "47", "0.5", True, "166", "8300", "498", False),
        ("100000", "1.1", "1.0", "1", True, "10000", "11000", "1000", False),
        ("10000", "100", "99.5", "1", True, "100", "10000", "50", True),
        ("1000", "400", "380", "0.5", True, "0", "0", "0", False),
        ("1000", "60000", "57000", "1", False, "0.003333", "199.98", "9.999", False),
        # No credit: the money buys 1.66 units, so 1 and never 2.
        ("1000", "600", "599", "1", True, "1", "600", "1", True),
    ],
)
def test_the_quantity_is_what_the_risk_and_the_money_allow(
    capital, entry, stop, risk, whole, quantity, value, loss, limited
):
    plan = plan_position(
        capital=Decimal(capital), entry_price=Decimal(entry), stop_price=Decimal(stop),
        risk_pct=Decimal(risk), whole_units=whole,
    )

    assert (plan.quantity, plan.value, plan.loss, plan.limited_by_capital) == (
        Decimal(quantity), Decimal(value), Decimal(loss), limited,
    )


def test_the_open_risk_is_added_to_the_loss():
    plan = plan_position(**FIRST_CASE, open_risk=Decimal("700"))

    assert (plan.total_risk, plan.total_risk_pct) == (Decimal("1198"), Decimal("1.198"))
    assert (plan.weight_pct, plan.loss_pct) == (Decimal("8.3"), Decimal("0.498"))


@pytest.mark.parametrize("change", [
    {"capital": Decimal("NaN")},
    {"entry_price": Decimal("Infinity")},
    {"capital": Decimal("0")},
    {"entry_price": Decimal("0")},
    {"stop_price": Decimal("-1")},
    {"stop_price": Decimal("50")},
    {"risk_pct": Decimal("0.4")},
    {"risk_pct": Decimal("1.1")},
    {"open_risk": Decimal("-1")},
], ids=["not-a-number", "infinite", "no-capital", "no-price", "stop-below-0",
        "stop-at-entry", "risk-too-low", "risk-too-high", "open-risk-below-0"])
def test_a_purchase_that_cannot_be_sized_is_refused(change):
    with pytest.raises(ValueError):
        plan_position(**{**FIRST_CASE, **change})


@pytest.mark.parametrize("typed, number", [
    ("100.000", "100000"), ("100 000", "100000"), ("100000", "100000"),
    ("1.234.567,89", "1234567.89"), ("1,234,567.89", "1234567.89"),
    ("47,5", "47.5"), ("47.5", "47.5"), ("47.50", "47.5"),
    ("0,125", "0.125"), ("0.125", "0.125"),
    ("64.123", "64123"), ("1.2345", "1.2345"),
])
def test_a_typed_number_is_read(typed, number):
    assert read_number(typed) == Decimal(number)


@pytest.mark.parametrize("typed", [
    "", "  ", "abc", "-5", "1..2", "1.23.456", "1234.567", "1.234,567.8", "5,",
    "1" * 16,
])
def test_anything_else_is_not_a_number(typed):
    with pytest.raises(ValueError):
        read_number(typed)


def test_a_number_is_written_half_up_with_dots_for_thousands():
    assert write_number(Decimal("1234567.895"), 2) == "1.234.567,90"


@pytest.fixture
def page(tmp_path, monkeypatch):
    """The page under Streamlit's test runner, in an empty folder where nothing is written
    but the amount of ``Toplam paran`` (#312).

    The section of the markets is left out: it asks the network for prices, and
    tests/test_panel_market.py tests it. Karnem is left out too, and
    tests/test_panel_portfolio_page.py tests it. So is the box of the first steps,
    which an empty folder would show: it is about the two sections, and is tested there.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("trade_tool.panel.page.market_section", lambda: None)
    monkeypatch.setattr("trade_tool.panel.page.portfolio_section", lambda: None)
    monkeypatch.setattr("trade_tool.panel.page._first_steps", lambda: None)
    app = AppTest.from_file(str(ROOT / "panel.py"), default_timeout=60).run()
    yield app
    assert len(app.exception) == 0
    written = {each.relative_to(tmp_path).as_posix() for each in tmp_path.rglob("*")
               if each.is_file()}
    assert written <= {"storage/panel/calculator.json"}


def fill(app, capital: str, entry: str, stop: str, open_risk: str = "0") -> None:
    for field, text in zip(app.text_input, (capital, entry, stop, open_risk)):
        field.set_value(text)
    app.run()


def test_the_page_opens_without_input(page):
    assert [title.value for title in page.title] == ["Panel"]
    assert [info.value for info in page.info] == [
        "Üç alanı doldur ve Enter'a bas, hesap burada çıkar."
    ]
    assert len(page.metric) == 0
    assert page.caption[-1].value == "Yatırım tavsiyesi değildir."


def test_the_first_case_shows_the_result(page):
    fill(page, "100.000", "50", "47")

    assert [(metric.label, metric.value) for metric in page.metric] == [
        ("Alabileceğin adet", "166"),
        ("Tutarı", "8.300,00 TL"),
        ("En fazla zararın", "498,00 TL"),
        ("Paranın ne kadarı", "%8,3"),
        ("Tüm alışlarının toplam riski", "498,00 TL (%0,5)"),
    ]
    assert [caption.value for caption in page.caption] == [
        "Okuduğum sayılar: 100.000,00 TL paran var, 50,00 TL'den alıyorsun, "
        "47,00 TL'ye düşerse satıyorsun.",
        "Komisyon ve vergi hesaba katılmadı. Fiyat bir gecede zararı kesme fiyatının "
        "altına atlarsa kaybın daha büyük olur.",
        "Yatırım tavsiyesi değildir.",
    ]
    assert len(page.error) + len(page.warning) + len(page.info) == 0


def test_an_emptied_open_risk_counts_as_none(page):
    fill(page, "100.000", "50", "47", open_risk="")

    assert len(page.error) == 0
    assert page.metric[4].value == "498,00 TL (%0,5)"


def test_dollars_and_parts_of_a_coin(page):
    page.radio[0].set_value("Dolar").run()  # clicked first, then typed
    page.radio[1].set_value("Kripto (küsuratlı)")
    page.select_slider[0].set_value(Decimal("1"))
    fill(page, "1.000", "60.000", "57.000")

    assert [metric.value for metric in page.metric][:2] == ["0,003333", r"199,98 \$"]
    assert page.caption[0].value == (
        r"Okuduğum sayılar: 1.000,00 \$ paran var, 60.000,00 \$'dan alıyorsun, "
        r"57.000,00 \$'a düşerse satıyorsun."
    )


@pytest.mark.parametrize("money, quantity, value", [
    ("999.999,5", "999.999,5", "999.999,50 TL"),
    ("1.000.000,9", "1.000.000", "1.000.000,90 TL"),  # rounded down; the amount is as it is
], ids=["just-below-a-million", "a-million"])
def test_from_a_million_on_a_coin_is_written_in_whole_units(page, money, quantity, value):
    page.radio[1].set_value("Kripto (küsuratlı)")
    fill(page, money, "1", "0,999")  # the money limits the quantity: one coin for each lira

    assert [metric.value for metric in page.metric][:2] == [quantity, value]


def test_prices_keep_the_decimals_they_were_typed_with(page):
    fill(page, "100.000", "0,00001234", "0,0000121")

    assert "0,00001234 TL'den" in page.caption[0].value
    assert "0,0000121 TL'ye" in page.caption[0].value


@pytest.mark.parametrize("amounts, notice", [
    (("10.000", "100", "99,9"),
     "Risk payın daha fazlasına izin veriyor, ama paran bu kadarına yetiyor."),
    (("1.000", "400", "380"), "Bu risk payıyla 1 adet bile alınamıyor."),
], ids=["the-money-decided", "not-one-unit"])
def test_the_page_says_why_the_quantity_is_small(page, amounts, notice):
    fill(page, *amounts)

    assert [element.value for element in [*page.info, *page.warning]] == [notice]


@pytest.mark.parametrize("amounts, error", [
    (("100.000", "50", "51"), "Zararı kesme fiyatı alış fiyatından düşük olmalı."),
    (("0", "50", "47"), "Toplam paran 0'dan büyük olmalı."),
    (("100.000", "0", "47"), "Alış fiyatı 0'dan büyük olmalı."),
    (("100.000", "elli", "47"),
     "Alış fiyatı: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da 2.500,50"),
    (("100.000", "50", "47", "yok"),
     "Açık olan diğer alışlarının toplam riski: bunu sayı olarak okuyamadım. "
     "Örnek: 100.000 ya da 2.500,50"),
], ids=["stop-above-entry", "no-capital", "no-price", "unreadable", "open-risk-unreadable"])
def test_a_wrong_input_shows_its_error_and_no_result(page, amounts, error):
    fill(page, *amounts)

    assert [element.value for element in page.error] == [error]
    assert len(page.metric) == 0
    assert page.caption[-1].value == "Yatırım tavsiyesi değildir."


def test_the_money_field_names_its_money_and_its_message_does_not(page):
    assert page.text_input(key="capital").label == "Toplam paran (TL)"
    assert page.text_input(key="capital").placeholder == "100.000"
    page.radio[0].set_value("Dolar").run()  # clicked first, then typed

    fill(page, "çok", "50", "47")

    assert page.text_input(key="capital").label == "Toplam paran (dolar)"
    assert page.text_input(key="capital").placeholder == "3.000"
    assert [element.value for element in page.error] == [
        "Toplam paran: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da 2.500,50"
    ]
