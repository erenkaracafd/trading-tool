"""The page of the panel. Its texts are in Turkish: it is made for one reader.

The page reads no file, writes no file and calls no address. It never says buy or sell.
"""

from __future__ import annotations

from decimal import Decimal

import streamlit as st

from trade_tool.panel.position_size import plan_position
from trade_tool.panel.turkish_numbers import read_number, write_number

# The sign after an amount, and "from" and "to" as they follow that sign. The dollar
# sign is escaped: a pair of them would make Streamlit set the text as mathematics.
_CURRENCIES = {"TL": ("TL", "'den", "'ye"), "Dolar": (r"\$", "'dan", "'a")}
_WHOLE_UNITS = {"Hisse (tam adet)": True, "Kripto (küsuratlı)": False}
_RISK_SHARES = [Decimal(tenths) / 10 for tenths in range(5, 11)]  # 0.5 to 1 percent


def run_panel() -> None:
    st.set_page_config(page_title="Panel", page_icon="📊")
    # Streamlit's hint under a text field, "Press Enter to apply", is English and the
    # reader knows none; the message under the fields says in Turkish what to do.
    st.html("<style>[data-testid='InputInstructions'] {display: none}</style>")
    st.title("Panel", anchor=False)
    st.write("Al ya da sat demez. Durumu gösterir ve hesabı yapar, kararı sen verirsin.")
    _position_size()
    st.caption("Yatırım tavsiyesi değildir.")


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
