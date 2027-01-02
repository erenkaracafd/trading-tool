"""The page of the panel. Its texts are in Turkish: it is made for one reader.

Only ``market_section`` asks for prices, also for those of ``Karnem``. The list of that
section, the purchases of ``Karnem`` and the amount of ``Toplam paran`` are written to
``storage/panel/``; no price, stop or risk share of the calculator is. The page never says
buy or sell.
"""

from __future__ import annotations

import logging
from decimal import ROUND_DOWN, Decimal

import streamlit as st

from trade_tool.instruments import AssetClass, instrument_from_canonical_id
from trade_tool.panel.market_section import (
    BITCOIN, listed, market_section, price_decimals, state_of,
)
from trade_tool.panel.portfolio_section import (
    MARKET_MONEY, MONEY_WORDS, OpenRisk, fill_purchase, place_of, portfolio_section,
)
from trade_tool.panel.position_size import plan_position
from trade_tool.panel.positions import PositionFile, PositionFileError
from trade_tool.panel.settings import load_money, save_money
from trade_tool.panel.turkish_numbers import read_number, write_number

_LOG = logging.getLogger(__name__)

# The sign after an amount, and "from" and "to" as they follow that sign. The dollar
# sign is escaped: a pair of them would make Streamlit set the text as mathematics.
_CURRENCIES = {"TL": ("TL", "'den", "'ye"), "Dolar": (r"\$", "'dan", "'a")}
_WHOLE_UNITS = {"Hisse (tam adet)": True, "Kripto (küsuratlı)": False}
_RISK_SHARES = [Decimal(tenths) / 10 for tenths in range(5, 11)]  # 0.5 to 1 percent
_FILLED = (
    "Alış fiyatına son kapanışı, zararı kesme fiyatına da bundan günlük ortalama "
    "oynamanın 2 katı kadar aşağısını yazdım. İkisini de değiştirebilirsin."
)
_NO_STOP = (
    "Alış fiyatına son kapanışı yazdım. Zararı kesme fiyatı için uygun bir sayı çıkmadı, "
    "onu kendin yaz."
)
_NOT_FILLED = "Fiyat şu an alınamadı, fiyatları kendin yaz."
_CAPITAL = "Toplam paran"  # its label adds the money, its messages do not
# The grey example of its empty field: one of lira would look like the amount still in it.
_CAPITAL_EXAMPLES = {"TL": "100.000", "Dolar": "3.000"}
_OPEN_RISK = "Açık olan diğer alışlarının toplam riski"
_FIRST_STEPS = (
    "Nereden başlayacaksın?\n"
    '1. "Listeme ekle" bölümünü aç ve takip ettiğin hisseyi ya da kriptoyu ekle.\n'
    '2. Bir şey almayı düşünürsen "Ne kadar alabilirim?" kaç adet alabileceğini hesaplar.\n'
    '3. Aldıklarını "Karnem" bölümüne yaz, ne kazandırdıklarını orada görürsün.'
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
    _first_steps()
    markets = st.container()  # filled last, so that the calculator never waits for a price
    fields = _position_size()
    answer = st.container()  # filled after Karnem, which knows the open risk
    risk = portfolio_section()
    with answer:
        _answer(risk, *fields)
    st.caption("Yatırım tavsiyesi değildir.")
    with markets:
        market_section()
    if st.session_state.get("to_karnem"):
        # Karnem's form was drawn before the click was seen: draw the page once more. Only
        # now, because a field that is not drawn before st.rerun() loses what it holds.
        st.rerun()


def _first_steps() -> None:
    """Say where to begin while the list is empty and nothing is entered in Karnem."""
    place = st.empty()  # it stays when the box goes, or "Listeme ekle" closes after "Ekle"
    try:
        empty = listed() == [] and PositionFile().load() == []
    except PositionFileError:  # a file that cannot be read is not empty
        return
    if empty:
        place.info(_FIRST_STEPS)


def _choice() -> None:
    """The calculator's first field: nothing, Bitcoin or an entry of the list."""
    names = {"": "Kendim yazacağım", BITCOIN: "Bitcoin"}
    names.update((entry.canonical_id, entry.symbol) for entry in listed() or []
                 if entry.canonical_id != BITCOIN)
    st.selectbox(
        "Listemden seç", list(names), format_func=names.get, key="choice", on_change=_fill,
        filter_mode=None,  # to pick only: a search box would answer "No results" in English
    )


def _fill() -> None:
    """Write the chosen entry into the calculator. A field that the program fills gets
    its value here, before it is drawn."""
    chosen = st.session_state["choice"]
    if not chosen:
        return
    instrument = instrument_from_canonical_id(chosen)
    crypto = instrument.asset_class is AssetClass.CRYPTO
    _change_currency(MARKET_MONEY[place_of(instrument)])
    st.session_state["kind"] = "Kripto (küsuratlı)" if crypto else "Hisse (tam adet)"
    found = state_of(instrument)
    if isinstance(found, str):
        entry, stop, note = "", "", _NOT_FILLED
    else:
        entry, stop = _entry_and_stop(found.close, found.volatility_pct, crypto=crypto)
        note = _FILLED if stop else _NO_STOP
    st.session_state.update(entry=entry, stop=stop, note=note)


def _click_currency() -> None:
    """A click on ``Para birimi`` treats the money as a choice does."""
    _change_currency(st.session_state["currency"])


def _change_currency(currency: str) -> None:
    """Give the calculator the money of a choice or of a click. No number may pass from one
    money into the other: ``Toplam paran`` gets what was last typed in the new one, or nothing,
    and the open risk is that of Karnem again."""
    # When it is typed and chosen or clicked at once: before the field is written over.
    _note_money()
    if currency == st.session_state["money_of"]:  # after a click the radio holds the new one
        return
    brought = st.session_state.get("amounts", {}).get(currency, "")
    st.session_state.update(
        currency=currency, money_of=currency, capital=brought,
        amount_seen=brought,  # brought, not typed: nothing new to note
        money_changed=True, risk_typed=False,
        open_risk="",  # typed and changed at once: its on_change can come after this one
    )


def _bring_kept_money() -> None:
    """At the start of a visit ``Toplam paran`` holds the kept amount of the money that is
    chosen then, before the field is drawn."""
    if "amounts" in st.session_state:
        return
    amounts = load_money() or {}  # a file that cannot be read counts as none
    brought = amounts.get("TL", "")
    st.session_state.update(
        amounts=amounts, money_of="TL", amount_seen=brought, capital=brought,
    )


def _note_money() -> None:
    """Keep a newly typed ``Toplam paran`` as that of the money it was typed in, for this
    visit and for the next."""
    typed = st.session_state["capital"]
    if typed != st.session_state.get("amount_seen", ""):
        currency = st.session_state["money_of"]  # not the radio, which may just have changed
        st.session_state.setdefault("amounts", {})[currency] = typed
        st.session_state["amount_seen"] = typed
        _keep_money(currency, typed)


def _keep_money(currency: str, typed: str) -> None:
    """Write a number above 0 for the next visit, and take the amount of *currency* out when
    the field is empty. Any other text changes nothing."""
    if typed.strip():
        try:
            if read_number(typed) <= 0:
                return
        except ValueError:
            return
    else:
        typed = ""
    try:
        save_money(currency, typed)
    except (OSError, ValueError) as error:  # only the memory is lost
        _LOG.warning("The amount is not kept (%s)", type(error).__name__)


def _entry_and_stop(close: float, atr_pct: float | None, *, crypto: bool) -> tuple[str, str]:
    """The last close and the stop two times ATR14 below it, as the fields take them.
    Without an ATR14, or when it would not be above 0, the stop stays empty."""
    entry = Decimal(str(close))
    decimals = price_decimals(entry, crypto=crypto)  # the stop gets those of the entry
    if atr_pct is None:
        return write_number(entry, decimals), ""
    stop = entry - 2 * entry * Decimal(str(atr_pct)) / 100
    written = write_number(stop, decimals)
    above_zero = stop > 0 and read_number(written) > 0
    return write_number(entry, decimals), written if above_zero else ""


def _position_size() -> tuple[str, str, dict[str, str], Decimal]:
    """The calculator's fields down to the risk share. Gives what was chosen and typed."""
    _bring_kept_money()
    st.subheader("Ne kadar alabilirim?", anchor=False)
    _choice()
    currency = st.radio(
        "Para birimi", list(_CURRENCIES), horizontal=True, key="currency",
        on_change=_click_currency,
    )
    kind = st.radio("Ne alıyorsun?", list(_WHOLE_UNITS), horizontal=True, key="kind")
    money = MONEY_WORDS[currency][0]
    typed = {
        _CAPITAL: st.text_input(
            f"{_CAPITAL} ({money})", placeholder=_CAPITAL_EXAMPLES[currency], key="capital",
        ),
        "Alış fiyatı": st.text_input("Alış fiyatı", placeholder="50", key="entry"),
        "Zararı kesme fiyatı": st.text_input(
            "Zararı kesme fiyatı", placeholder="47", key="stop",
            help="Fiyat buraya düşerse satacağın yer.",
        ),
    }
    _note_money()
    line = st.empty()  # always there: a line that came or went would close an expander below
    said = [st.session_state["note"]] if st.session_state["choice"] else []  # while it stands
    if st.session_state.get("money_changed") and not typed[_CAPITAL].strip():
        said.append(f"Toplam paranı {money} olarak yaz.")
    if said:
        line.caption(" ".join(said))
    risk_pct = st.select_slider(
        "Bu alış kötü giderse paranın en fazla ne kadarını kaybetmeye razısın?",
        options=_RISK_SHARES,
        format_func=lambda share: f"%{share}".replace(".", ","),
        key="risk",
    )
    return currency, kind, typed, risk_pct


def _answer(
    risk: OpenRisk | None, currency: str, kind: str, typed: dict[str, str], risk_pct: Decimal,
) -> None:
    """The field of the open risk and what follows from the fields."""
    open_typed = _open_risk_field(currency, risk)
    if not all(text.strip() for text in typed.values()):
        st.info("Üç alanı doldur ve Enter'a bas, hesap burada çıkar.")
        return

    typed = {**typed, _OPEN_RISK: open_typed or "0"}  # empty: Karnem cannot tell it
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
        errors.append(f"{_CAPITAL} 0'dan büyük olmalı.")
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

    # From a million on, a millionth of a coin is nothing to anyone, and Karnem's form takes
    # no number of more than 15 digits.
    if whole_units or plan.quantity >= 1_000_000:
        quantity = write_number(plan.quantity.to_integral_value(rounding=ROUND_DOWN), 0)
    else:
        quantity = write_number(plan.quantity, 6).rstrip("0").rstrip(",")
    st.metric("Alabileceğin adet", quantity)
    st.metric("Tutarı", money(plan.value))
    st.metric("En fazla zararın", money(plan.loss))
    st.metric("Paranın ne kadarı", f"%{write_number(plan.weight_pct, 1)}")
    st.metric(
        "Tüm alışlarının toplam riski",
        f"{money(plan.total_risk)} (%{write_number(plan.total_risk_pct, 1)})"
        if open_typed else "Belli değil",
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
    # The button writes nothing, it only fills the form of Karnem. It has no callback: that
    # would get the numbers of the page as it was drawn before the last typing.
    if plan.quantity > 0 and st.button("Bunu aldım, karneme yaz", key="to_karnem"):
        fill_purchase(*_bought(kind, currency), quantity, typed["Alış fiyatı"],
                      typed["Zararı kesme fiyatı"], currency)


def _bought(kind: str, currency: str) -> tuple[str, str]:
    """Where a purchase of the calculator is made and its code, as the form of Karnem takes
    them: those of the chosen entry, and without one no code."""
    chosen = st.session_state["choice"]
    if chosen:
        instrument = instrument_from_canonical_id(chosen)
        return place_of(instrument), instrument.symbol
    if not _WHOLE_UNITS[kind]:
        return "Kripto", ""
    return "Borsa İstanbul" if currency == "TL" else "ABD borsası", ""


def _open_risk_field(currency: str, risk: OpenRisk | None) -> str:
    """The field of the open risk. Until something is typed into it, it holds that of
    Karnem: 0 without an open purchase, and nothing when Karnem cannot tell it."""
    held = "0"
    if risk is not None:
        amount = risk.lira if currency == "TL" else risk.dollars
        held = "" if amount is None else write_number(Decimal(str(amount)), 2)
    if not st.session_state.get("risk_typed"):
        st.session_state["open_risk"] = held
    typed = st.text_input(
        _OPEN_RISK, key="open_risk", on_change=_note_typing,
        help="Elindekiler zararı kesme fiyatına düşerse toplam ne kaybedersin? "
        "Bilmiyorsan 0 bırak.",
    )
    if risk is not None and not st.session_state.get("risk_typed"):
        if not held:
            st.caption("Karnendeki açık risk belli değil. Biliyorsan kendin yaz.")
        else:
            st.caption("Karnendeki zararı kesme fiyatlarından hesapladım.")
            if risk.without_stop:
                st.caption(
                    f"{risk.without_stop} alışının zararı kesme fiyatı yok, bu sayıya "
                    "girmedi."
                )
    return typed.strip()


def _note_typing() -> None:
    # An emptied field counts as nothing typed, and holds that of Karnem again.
    st.session_state["risk_typed"] = bool(st.session_state["open_risk"].strip())
