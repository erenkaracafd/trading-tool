"""The page of the panel. Its texts are in Turkish: it is made for one reader.

The page reads and writes no file. Only the section of the markets calls an address,
for the closing prices of Binance and Alpaca. It never says buy or sell.
"""

from __future__ import annotations

import logging
import os
from datetime import date
from decimal import Decimal

import streamlit as st

from trade_tool.instruments import AssetClass, Instrument, MarketType
from trade_tool.market_data.provider import AuthenticationError
from trade_tool.panel.market_state import MarketState, market_state
from trade_tool.panel.position_size import plan_position
from trade_tool.panel.prices import alpaca_keys, closed_candles, market_service
from trade_tool.panel.turkish_numbers import read_number, write_number

_LOG = logging.getLogger(__name__)

# The sign after an amount, and "from" and "to" as they follow that sign. The dollar
# sign is escaped: a pair of them would make Streamlit set the text as mathematics.
_CURRENCIES = {"TL": ("TL", "'den", "'ye"), "Dolar": (r"\$", "'dan", "'a")}
_WHOLE_UNITS = {"Hisse (tam adet)": True, "Kripto (küsuratlı)": False}
_RISK_SHARES = [Decimal(tenths) / 10 for tenths in range(5, 11)]  # 0.5 to 1 percent

# The markets of the page: what is asked for, and the daily candles that make a year.
_MARKETS = {
    "Bitcoin": (
        Instrument.crypto(
            venue="BINANCE", symbol="BTC", base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        ),
        365,
    ),
    "ABD borsası (SPY)": (Instrument.etf(venue="ARCX", symbol="SPY"), 252),
}
_NEEDS_KEY = "Fiyat için ücretsiz Alpaca anahtarı gerekiyor."
_KEY_REFUSED = "Alpaca anahtarı kabul edilmedi."
_NOT_NOW = 'Fiyat şu an alınamadı. Biraz sonra "Fiyatları yenile" düğmesine bas.'
_UNKNOWN = ("Belli değil", "Yeterli geçmiş fiyat yok")
_MOVEMENT = {"calm": "Sakin", "normal": "Normal", "restless": "Oynak"}
_MONTHS = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)
_MEANINGS = (
    'Yön: Fiyat son 200 günün ortalamasının üstündeyse "yükselişte", '
    'altındaysa "düşüşte" yazar.',
    "Hareket: Fiyatın bir günde ortalama ne kadar oynadığına bakar ve kendi son bir "
    "yılıyla karşılaştırır.",
    "Zirveden uzaklık: Son bir yılın en yüksek kapanışından ne kadar aşağıda olduğunu "
    "gösterir.",
    "SPY, Amerika'nın en büyük 500 şirketini birlikte takip eden bir fondur.",
    "Bunlar olanı anlatır, ne olacağını söylemez.",
)


def run_panel() -> None:
    st.set_page_config(page_title="Panel", page_icon="📊")
    # Streamlit's hint under a text field, "Press Enter to apply", is English and the
    # reader knows none; the message under the fields says in Turkish what to do. And
    # Streamlit cuts off with "…" a value that is too wide for its column, as "%49,1
    # aşağıda": in a column it is smaller, and it may go on in a second line.
    st.html(
        "<style>[data-testid='InputInstructions'] {display: none} "
        "[data-testid='stColumn'] [data-testid='stMetricValue'] {font-size: 1.75rem} "
        "[data-testid='stColumn'] [data-testid='stMetricValue'] * {white-space: normal}"
        "</style>"
    )
    st.title("Panel", anchor=False)
    st.write("Al ya da sat demez. Durumu gösterir ve hesabı yapar, kararı sen verirsin.")
    markets = st.container()  # filled last, so that the calculator never waits for a price
    _position_size()
    st.caption("Yatırım tavsiyesi değildir.")
    with markets:
        _market_section()


def _market_section() -> None:
    st.subheader("Piyasanın havası", anchor=False)
    for name in _MARKETS:
        _market_box(name)
    with st.expander("Bunlar ne demek?"):
        for sentence in _MEANINGS:
            st.write(sentence)
    st.caption("Fiyatlar son kapanıştandır, anlık değildir. Kaynak: Binance ve Alpaca.")
    st.button("Fiyatları yenile", on_click=_look_at.clear)


def _market_box(name: str) -> None:
    with st.container(border=True):
        st.markdown(f"**{name}**")
        found = _look_at(name)
        if isinstance(found, str):
            st.write(found)
            return
        close_line, parts = found
        st.write(close_line)
        for column, (label, value, under) in zip(st.columns(len(parts)), parts):
            column.metric(label, value)
            column.caption(under)


@st.cache_data(ttl=15 * 60, show_spinner="Fiyatlar geliyor...")
def _look_at(name: str) -> tuple[str, list[tuple[str, str, str]]] | str:
    """The texts of one box, or the sentence that says why there are no prices.

    A failure is returned and not raised: the cache keeps no call that raised, and
    Streamlit runs the page again at every input.
    """
    instrument, year = _MARKETS[name]
    try:
        if instrument.asset_class is not AssetClass.CRYPTO and alpaca_keys(os.environ) is None:
            return _NEEDS_KEY
        candles = closed_candles(market_service(os.environ), instrument)
        return _texts(market_state(candles, year=year))
    except AuthenticationError:
        return _KEY_REFUSED
    except Exception:  # the reader gets one sentence, the console gets the reason
        _LOG.warning("No prices for %s", name, exc_info=True)
        return _NOT_NOW


def _texts(state: MarketState) -> tuple[str, list[tuple[str, str, str]]]:
    """The line under the name, and label, value and explanation of the three parts."""
    direction = movement = _UNKNOWN
    if state.rising is not None:
        side = "üstünde" if state.rising else "altında"
        direction = (
            "Yükselişte" if state.rising else "Düşüşte",
            f"200 günlük ortalamasının %{_number(abs(state.distance_pct), 1)} {side}",
        )
    if state.volatility is not None:
        movement = (
            _MOVEMENT[state.volatility],
            f"Günde ortalama %{_number(state.volatility_pct, 1)} oynuyor",
        )
    fall = _number(abs(state.fall_pct), 1)
    parts = [
        ("Yön", *direction),
        ("Hareket", *movement),
        (
            "Zirveden uzaklık",
            "Zirvede" if fall == "0,0" else f"%{fall} aşağıda",
            f"Son bir yılın zirvesi: {_day(state.peak_day)}",
        ),
    ]
    return f"{_day(state.day)} kapanışı: {_number(state.close, 2)} \\$", parts


def _number(value: float, decimals: int) -> str:
    return write_number(Decimal(str(value)), decimals)


def _day(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]}"


def _position_size() -> None:
    st.subheader("Ne kadar alabilirim?", anchor=False)
    currency = st.radio("Para birimi", list(_CURRENCIES), horizontal=True)
    kind = st.radio("Ne alıyorsun?", list(_WHOLE_UNITS), horizontal=True)
    typed = {
        "Toplam paran": st.text_input("Toplam paran", placeholder="100.000"),
        "Alış fiyatı": st.text_input("Alış fiyatı", placeholder="50"),
        "Zararı kesme fiyatı": st.text_input(
            "Zararı kesme fiyatı", placeholder="47",
            help="Fiyat buraya düşerse satacağın yer.",
        ),
    }
    risk_pct = st.select_slider(
        "Bu alış kötü giderse paranın en fazla ne kadarını kaybetmeye razısın?",
        options=_RISK_SHARES,
        format_func=lambda share: f"%{share}".replace(".", ","),
    )
    open_label = "Açık olan diğer alışlarının toplam riski"
    open_typed = st.text_input(
        open_label, value="0",
        help="Elindekiler zararı kesme fiyatına düşerse toplam ne kaybedersin? "
        "Bilmiyorsan 0 bırak.",
    )
    if not all(text.strip() for text in typed.values()):
        st.info("Üç alanı doldur ve Enter'a bas, hesap burada çıkar.")
        return

    typed[open_label] = open_typed.strip() or "0"  # an emptied field: no open risk
    numbers = []
    for label, text in typed.items():
        try:
            numbers.append(read_number(text))
        except ValueError:
            st.error(
                f"{label}: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da 2.500,50"
            )
    if len(numbers) < len(typed):
        return
    capital, entry_price, stop_price, open_risk = numbers

    errors = []
    if capital <= 0:
        errors.append("Toplam paran 0'dan büyük olmalı.")
    if entry_price <= 0:
        errors.append("Alış fiyatı 0'dan büyük olmalı.")
    elif stop_price >= entry_price:
        errors.append("Zararı kesme fiyatı alış fiyatından düşük olmalı.")
    for error in errors:
        st.error(error)
    if errors:
        return

    whole_units = _WHOLE_UNITS[kind]
    plan = plan_position(
        capital=capital, entry_price=entry_price, stop_price=stop_price,
        risk_pct=risk_pct, whole_units=whole_units, open_risk=open_risk,
    )
    sign, from_suffix, to_suffix = _CURRENCIES[currency]

    def money(amount: Decimal) -> str:
        return f"{write_number(amount, 2)} {sign}"

    def price(amount: Decimal) -> str:  # with the decimals it was typed with
        return f"{write_number(amount, max(2, -amount.as_tuple().exponent))} {sign}"

    quantity = write_number(plan.quantity, 0 if whole_units else 6)
    if not whole_units:
        quantity = quantity.rstrip("0").rstrip(",")
    st.metric("Alabileceğin adet", quantity)
    st.metric("Tutarı", money(plan.value))
    st.metric("En fazla zararın", money(plan.loss))
    st.metric("Paranın ne kadarı", f"%{write_number(plan.weight_pct, 1)}")
    st.metric(
        "Tüm alışlarının toplam riski",
        f"{money(plan.total_risk)} (%{write_number(plan.total_risk_pct, 1)})",
    )
    st.caption(
        f"Okuduğum sayılar: {money(capital)} paran var, "
        f"{price(entry_price)}{from_suffix} alıyorsun, "
        f"{price(stop_price)}{to_suffix} düşerse satıyorsun."
    )
    if plan.limited_by_capital:
        st.info("Risk payın daha fazlasına izin veriyor, ama paran bu kadarına yetiyor.")
    if plan.quantity == 0:
        st.warning("Bu risk payıyla 1 adet bile alınamıyor.")
    st.caption(
        "Komisyon ve vergi hesaba katılmadı. Fiyat bir gecede zararı kesme fiyatının "
        "altına atlarsa kaybın daha büyük olur."
    )
