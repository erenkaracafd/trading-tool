"""``Karnem``: what the maintainer has bought and what it has brought (DEC-17).

The purchases are in the file of ``positions.py`` and every gain and fall comes from
``calculate_portfolio``; this asks for the series and puts the figures into words. Texts in
Turkish. Typed text is never read as Markdown.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import streamlit as st

from trade_tool.instruments import AssetClass, Instrument, instrument_from_canonical_id
from trade_tool.market_data.provider import InstrumentNotFoundError
from trade_tool.panel.charts import portfolio_picture, purchase_picture
from trade_tool.panel.market_section import (
    NO_PRICE, NOT_ADDED, PLACES, SWITCH, candles_of, closes_of, is_old, price_decimals,
    show_picture, sign_of, state_of, today, turkey_series,
)
from trade_tool.panel.portfolio import (
    PortfolioFigures, PositionFigures, calculate_portfolio, days_of_open, open_by_day,
)
from trade_tool.panel.positions import (
    MoreThanHeld, Position, PositionFile, PositionFileError,
)
from trade_tool.panel.prices import SPY, alpaca_keys, instrument_for, written_code
from trade_tool.panel.turkish_numbers import read_number, write_number
from trade_tool.panel.words import AFTER_MONTH, day_in_words, percent, rounded

_LOG = logging.getLogger(__name__)

_BEFORE = timedelta(days=15)  # closes are asked from so long before a purchase
_ONE_DAY = timedelta(days=1)
_NEAR_ITS_DAY = Decimal("0.01")  # a price so far outside what was traded on its day is fine
_UNKNOWN = "Belli değil"
_NOT_WRITTEN = "Karnene yazılamadı. Biraz sonra yine dene."
# The money of each market, by the choices of "Nerede?", as "Para birimi" names the two.
MARKET_MONEY = {"Borsa İstanbul": "TL", "ABD borsası": "Dolar", "Kripto": "Dolar"}
# A money as a word in a sentence, and as it follows "kaç" in the question of a price.
MONEY_WORDS = {"TL": ("TL", "TL'ye"), "Dolar": ("dolar", "dolara")}
_WRONG_PRICE = {  # by the market of the purchase
    "Borsa İstanbul": (
        "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış yazmış olabilirsin ya da hisse "
        "bölünmüş olabilir. Bölündüyse Değiştir'e bas, yeni adedi ve fiyatı yaz."
    ),
    "ABD borsası": (
        "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış ya da TL olarak yazmış "
        "olabilirsin, hisse de bölünmüş olabilir. Değiştir'e bas, adedi ve fiyatı dolar "
        "olarak yaz."
    ),
    "Kripto": (
        "Yazdığın fiyat o günün fiyatından çok farklı. Yanlış ya da TL olarak yazmış "
        "olabilirsin. Değiştir'e bas, fiyatı dolar olarak yaz."
    ),
}
_COIN_PRICE = "TL ile aldıysan o günün dolar fiyatını yaz."
_NO_TURKEY = {
    "needs_evds": "TL ile dolar arasındaki çeviri ve BIST 100 kıyası için Merkez Bankası'nın "
    "ücretsiz anahtarı gerekiyor.",
    "key_refused": "Merkez Bankası anahtarı kabul edilmedi.",
}
_TURKEY_FAILED = "Merkez Bankası'ndan veri şu an alınamadı."
_LATE_CLOSES = "Fiyat geçmişi alış gününe kadar gitmiyor, en büyük düşüşü hesaplanamadı."
_OPEN_ONLY = "Satmadığın alışlar, dolar olarak, temettüler yalnızca kıyasta."
_FROM_CALCULATOR = (
    "Hesaptaki sayıları yazdım. Gerçekten aldığın adedi ve fiyatı düzelt, sonra Kaydet'e bas."
)
# When the calculator's prices are in another money than the market's; {} is the market's.
_PRICES_TO_TYPE = (
    "Hesaptaki adedi yazdım. Fiyatları {} olarak sen yaz, sonra Kaydet'e bas."
)
_INDEXES = {"SPY": ("SPY'ye", "SPY"), "BIST100": ("BIST 100'e", "BIST 100")}
_CHANGE_NOTE = (  # under the fields of a change
    "Kod yanlışsa alışı sil ve yeniden ekle. Hisse bölündüyse yeni adedi ve fiyatları yaz."
)
_CHANGED = "Bu alış bu arada değişmiş, bir şey yazmadım."
_FIELDS = ("bought_code", "bought_quantity", "bought_price", "bought_day", "bought_stop")
# What follows a day, as in "1 Haziran'da" and "15 Aralık 2025'te".
_AFTER_YEAR = dict(zip(range(1990, 2030), (
    "da de de te te te da de de da "
    "de de de te te te da de de da "
    "da de de te te te da de de da "
    "de de de te te te da de de da"
).split()))


@dataclass(frozen=True)
class OpenRisk:
    """What the open purchases lose down to their stops; ``None`` when it cannot be told."""

    lira: float | None
    dollars: float | None
    without_stop: int


def portfolio_section() -> OpenRisk | None:
    """Draw ``Karnem``. Gives the open risk for the calculator, ``None`` without an open
    purchase."""
    st.subheader("Karnem", anchor=False)
    risk = None
    try:
        positions = PositionFile().load()
    except PositionFileError:
        _LOG.warning("The positions cannot be read", exc_info=True)
        positions, risk = None, OpenRisk(None, None, 0)
        st.write("Karnen okunamadı, dosyaya dokunmadım.")
    if positions == []:
        st.write("Henüz alış girmedin. Aldıklarını yazarsan ne kazandırdığını burada görürsün.")
    if "to_fill" in st.session_state:  # from the calculator, before the fields are drawn
        st.session_state.update(st.session_state.pop("to_fill"), bought_open=True)
    # Its key and on_change let the program open it, and close it after saving.
    with st.expander("Alış ekle", key="bought_open", on_change="rerun"):
        _purchase_form(broken=positions is None)
    if positions:
        risk = _show(positions)
    st.caption("Komisyon, vergi ve aldığın temettüler hesapta yok.")
    return risk


def _show(positions: list[Position]) -> OpenRisk | None:
    candles, indexes, rate, reasons = _series(positions)
    closes = {canonical_id: each["close"] for canonical_id, each in candles.items()}
    series = {"closes": closes, "dollar_in_lira": rate, "indexes": indexes}
    result = calculate_portfolio(positions, **series)
    opened = [one for one in result.positions if one.position.sold_day is None]
    opened = sorted(reversed(opened), key=lambda one: one.position.day, reverse=True)
    if opened:  # closes without a fall begin too long after their purchase
        reasons += list(dict.fromkeys(
            f"{instrument_from_canonical_id(one.position.instrument).symbol}: {_LATE_CLOSES}"
            for one in result.positions
            if one.worst_fall_pct is None and one.position.instrument in closes
        ))
    if reasons:
        st.caption(" ".join(reasons))
    if opened:
        # The fall also needs the closes of what is sold: without them it stays flat. An
        # open purchase without closes is left out of it.
        every_close = all(one.position.instrument in closes for one in result.positions
                          if one.position.sold_day is not None)
        _totals(result, opened, every_close, series)
    for one in opened:
        _open_box(one, candles.get(one.position.instrument))
    _sold(result)
    if not opened:
        return None
    totals = result.open_totals
    complete = all(one.value is not None for one in opened)  # or the risk would be too small
    return OpenRisk(
        totals.open_risk_try if complete else None,
        totals.open_risk_usd if complete else None,
        totals.without_stop,
    )


def _series(positions: list[Position]):
    """The candles of what is entered, the indexes and the dollar rate that the calculation
    takes, and why some of them are missing."""
    candles, reasons, spy = {}, [], None
    for canonical_id in dict.fromkeys(each.instrument for each in positions):
        own = [each for each in positions if each.instrument == canonical_id]
        instrument = instrument_from_canonical_id(canonical_id)
        found = candles_of(instrument, min(each.day for each in own) - _BEFORE)
        held = any(each.sold_day is None for each in own)
        # An old last close is no value of what is held; a sale needs only the past.
        if not isinstance(found, str) and held and is_old(found.index[-1].date()):
            found = "old"
        if isinstance(found, str):
            reasons.append(_why(instrument, found))
        else:
            candles[canonical_id] = found
    open_days = [each.day for each in positions if each.sold_day is None]
    if open_days:  # only what is held is compared with the indexes
        fund = instrument_from_canonical_id(SPY)
        spy = closes_of(fund, min(open_days) - _BEFORE, total_return=True)
        if isinstance(spy, str):
            reasons.append(_why(fund, spy))
            spy = None
    turkish = turkey_series()
    if isinstance(turkish, str):
        reasons.append(_NO_TURKEY.get(turkish, _TURKEY_FAILED))
        bist = rate = None
    else:
        _, bist, rate = turkish
    indexes = {"SPY": (spy, "USD"), "BIST100": (bist, "TRY")}
    return candles, indexes, rate, list(dict.fromkeys(reasons))


def _why(instrument: Instrument, reason: str) -> str:
    if reason == "yahoo_off":
        return (
            'Borsa İstanbul fiyatları kapalı. Görmek için "Listeme ekle" bölümündeki Yahoo '
            "seçeneğini aç."
        )
    if reason in ("needs_key", "key_refused"):
        return NO_PRICE[reason]
    return f"{instrument.symbol}: {NO_PRICE[reason]}"


# -- the boxes ---------------------------------------------------------------------


def _totals(
    result: PortfolioFigures, opened: list[PositionFigures], every_close: bool, series: dict,
) -> None:
    """The box of the open purchases that have a price, together. What it leaves out stands
    beside its name; without any price it tells nothing."""
    totals = result.open_totals
    left_out = dict.fromkeys(  # each code once, in the order of the boxes below
        instrument_from_canonical_id(one.position.instrument).symbol
        for one in opened if one.value is None
    )
    priced = any(one.value is not None for one in opened)
    if not priced:  # the sums of nothing are 0, which is no value
        totals = replace(totals, value_try=None, value_usd=None)
    fall = result.worst_fall_pct if priced and every_close else None
    with st.container(border=True):
        beside = f" ({', '.join(left_out)} hariç)" if priced and left_out else ""
        st.markdown(f"**Hepsi birlikte**{beside}")  # a code is letters and digits only
        lira, dollars = st.columns(2)
        lira.metric("Değeri (TL)", _money(totals.value_try, "TL"))
        dollars.metric("Değeri (dolar)", _money(totals.value_usd, r"\$"))
        _gains(totals, fall)
        st.write(_compared(totals.index_gain_pct))
        if totals.value_usd is not None and totals.cost_usd is not None:
            _picture_of_open(result, series)


def _picture_of_open(result: PortfolioFigures, series: dict) -> None:
    """The switch of the open purchases together, with two days to show, and their picture."""
    if len(days_of_open(result, **series)) < 2 or not st.toggle(SWITCH, key="chart portfolio"):
        return
    show_picture(portfolio_picture(open_by_day(result, **series)), "chart portfolio")
    st.caption(_OPEN_ONLY)


def _open_box(one: PositionFigures, candles: pd.DataFrame | None) -> None:
    position = one.position
    instrument = instrument_from_canonical_id(position.instrument)
    closes = None if candles is None else candles["close"]
    with st.container(border=True):
        _title(position, instrument)
        sentence = _bought(position, instrument)
        if closes is not None and not one.waiting:
            last = Decimal(str(float(closes.iloc[-1])))
            day = closes.index[-1].date()
            sentence += f", {_long_day(day)} kapanışı {_price(last, instrument)}"
        st.write(f"{sentence}.")
        st.write(_paid_and_worth(one, instrument))
        if position.stop is not None:
            st.write(_stop_line(position.stop, one.at_stop, instrument))
        doubt = None if candles is None else _against_its_day(one, instrument, candles)
        if doubt:
            st.caption(doubt)
        if one.waiting:
            st.write("Henüz kapanış yok.")
        if not one.fits_the_day:
            st.warning(_WRONG_PRICE[place_of(instrument)])
        _gains(one, one.worst_fall_pct)
        st.write(_compared(one.index_gain_pct))
        if closes is not None:
            _picture_of_purchase(position, instrument, closes)
        _actions(position)


def _paid_and_worth(one: PositionFigures, instrument: Instrument) -> str:
    """What a purchase has cost, and what it is worth now or what its sale has brought."""
    sign = "TL" if instrument.venue == "XIST" else r"\$"
    paid = f"Toplam {_money(one.cost, sign)} ödedin"
    if one.position.sold_day is not None:
        return f"{paid}, eline {_money(one.value, sign)} geçti."
    if one.value is None or one.waiting:  # before a close of its own the value is the cost
        return f"{paid}."
    return f"{paid}, şimdi {_money(one.value, sign)} ediyor."


def _against_its_day(
    one: PositionFigures, instrument: Instrument, candles: pd.DataFrame,
) -> str | None:
    """What the box says when the price or the day of an open purchase does not fit what
    was traded, or None. Only a day with its candle or with candles on both sides of it is
    looked at."""
    position = one.position
    days = list(pd.to_datetime(candles.index).date)
    if not days[0] <= position.day <= days[-1]:
        return None
    crypto = instrument.asset_class is AssetClass.CRYPTO
    # The day of the source of a coin begins at 03:00 in Istanbul: the day before counts too.
    counted = {position.day, position.day - _ONE_DAY} if crypto else {position.day}
    traded = candles[[day in counted for day in days]]
    if traded.empty:
        return None if crypto else f"{_on(position.day)} borsa kapalıydı, günü kontrol et."
    if not one.fits_the_day:  # far from its close: the warning says so
        return None
    low, high = (Decimal(str(float(value)))
                 for value in (traded["low"].min(), traded["high"].max()))
    if low * (1 - _NEAR_ITS_DAY) <= position.price <= high * (1 + _NEAR_ITS_DAY):
        return None
    lowest, highest, typed = (_price(value, instrument) for value in (low, high, position.price))
    end = "." if crypto else "; hisse sonradan bölündüyse yeni adedi ve fiyatı yaz."
    return (f"{_on(position.day)} fiyatı {lowest} ile {highest} arasındaydı, sen {typed} "
            "yazmışsın. Birkaç alışın ortalamasıysa sorun yok. Değilse fiyatı ve günü "
            f"kontrol et{end}")


def _picture_of_purchase(position: Position, instrument: Instrument, closes: pd.Series) -> None:
    """The switch of a purchase with two closes since its day, and the picture of them."""
    since = closes[pd.to_datetime(closes.index).date >= position.day]
    key = f"chart {position.id}"
    if len(since) < 2 or not st.toggle(SWITCH, key=key):
        return
    crypto = instrument.asset_class is AssetClass.CRYPTO
    figure = purchase_picture(
        since, position.price, position.stop,
        decimals=lambda price: price_decimals(price, crypto=crypto), sign=sign_of(instrument),
    )
    show_picture(figure, key)


def _stop_line(stop: Decimal, at_stop: bool, instrument: Instrument) -> str:
    """The stop of a purchase, and that the price has come down to it."""
    came = ", fiyat buraya indi" if at_stop else ""
    return f"Zararı kesme fiyatın {_price(stop, instrument)}{came}."


def _sold(result: PortfolioFigures) -> None:
    sold = [one for one in result.positions if one.position.sold_day is not None]
    if not sold:
        return
    # Its key keeps it open when a sale is taken back and a box appears above it.
    with st.expander("Sattıkların", key="sold_open", on_change="rerun"):
        st.markdown("**Hepsi**")
        _gains(result.sold_totals, with_fall=False)
        for one in sorted(sold, key=lambda one: one.position.sold_day, reverse=True):
            position = one.position
            instrument = instrument_from_canonical_id(position.instrument)
            with st.container(border=True):
                _title(position, instrument)
                st.write(
                    f"{_bought(position, instrument)}, {_on(position.sold_day)} "
                    f"{_price(position.sold_price, instrument)}{_ending(instrument)} sattın."
                )
                st.write(_paid_and_worth(one, instrument))
                _gains(one, with_fall=False)
                _take_back(position)


def _take_back(position: Position) -> None:
    """The button under a sale that takes it back, after asking."""
    st.button("Satışı geri al", key=f"unsell {position.id}", on_click=_open,
              args=("unsell", position))
    if st.session_state.get("doing") != ("unsell", position.id):
        return
    st.write("Bu satışı geri almak istediğine emin misin? Alış yeniden elinde sayılır.")
    yes, no = st.columns(2)
    yes.button("Evet, geri al", key="unsell_yes", on_click=_unsell, args=(position,))
    no.button("Vazgeç", key="unsell_no", on_click=_close)
    for sentence in st.session_state.pop("action_errors", []):
        st.error(sentence)


def _title(position: Position, instrument: Instrument) -> None:
    st.markdown(f"**{instrument.symbol}** · {_plain(position.quantity)} adet")


def _gains(figures, fall: float | None = None, *, with_fall: bool = True) -> None:
    """The gain in lira and in dollars, with the amount under it, and the largest fall."""
    columns = st.columns(3 if with_fall else 2)
    for column, label, gain, value, cost, sign in (
        (columns[0], "Kazanç (TL)", figures.gain_pct_try, figures.value_try, figures.cost_try,
         "TL"),
        (columns[1], "Kazanç (dolar)", figures.gain_pct_usd, figures.value_usd,
         figures.cost_usd, r"\$"),
    ):
        column.metric(label, _UNKNOWN if gain is None else percent(gain))
        if gain is not None:
            column.caption(f"{_amount(value - cost)} {sign}")
    if with_fall:
        columns[2].metric(
            "En büyük düşüş", _UNKNOWN if fall is None else f"%{_amount(fall, 1)}")


def _compared(gains: dict[str, float | None]) -> str:
    """What the same money would have brought in each index."""
    told = {name: rounded(gain, 1) for name, gain in gains.items() if gain is not None}
    sentences = []
    if told:
        verbs = ["kaybederdin" if gain < 0 else "kazanırdın" for gain in told.values()]
        same = len(set(verbs)) == 1  # then one verb serves both
        parts = [
            f"{_INDEXES[name][0]} koysaydın %{write_number(abs(gain), 1)}"
            f"{'' if same else ' ' + verb}"
            for (name, gain), verb in zip(told.items(), verbs)
        ]
        sentences.append(
            f"Aynı parayı aynı günlerde {', '.join(parts)}{' ' + verbs[0] if same else ''} "
            "(dolar olarak, temettüler dahil)."
        )
    missing = [_INDEXES[name][1] for name in gains if name not in told]
    if missing:
        sentences.append(f"{' ve '.join(missing)} kıyası: {_UNKNOWN}.")
    return " ".join(sentences)


# -- words and numbers -------------------------------------------------------------


def _long_day(day: date) -> str:
    """``1 Haziran``, with the year when it is not this one."""
    year = "" if day.year == today().year else f" {day.year}"
    return f"{day_in_words(day)}{year}"


def _on(day: date) -> str:
    """``1 Haziran'da`` or ``15 Aralık 2025'te``."""
    if day.year == today().year:
        return f"{_long_day(day)}'{AFTER_MONTH[day.month - 1]}"
    return f"{_long_day(day)}'{_AFTER_YEAR.get(day.year, 'de')}"


def _bought(position: Position, instrument: Instrument) -> str:
    price = _price(position.price, instrument)
    return f"{_on(position.day)} tanesini {price}{_ending(instrument)} aldın"


def _ending(instrument: Instrument) -> str:
    return "'den" if instrument.venue == "XIST" else "'dan"  # after "TL" and after "$"


def _price(price: Decimal, instrument: Instrument) -> str:
    crypto = instrument.asset_class is AssetClass.CRYPTO
    sign = "TL" if instrument.venue == "XIST" else r"\$"
    return f"{write_number(price, price_decimals(price, crypto=crypto))} {sign}"


def _plain(amount: Decimal) -> str:
    """*amount* with the decimals that it has, without zeros at the end."""
    written = write_number(amount, max(0, -amount.as_tuple().exponent))
    return written.rstrip("0").rstrip(",") if "," in written else written


def _amount(value: float, decimals: int = 2) -> str:
    return write_number(rounded(value, decimals), decimals)


def _money(amount: float | None, sign: str) -> str:
    return _UNKNOWN if amount is None else f"{_amount(amount)} {sign}"


# -- entering and changing ---------------------------------------------------------


def place_of(instrument: Instrument) -> str:
    """The choice of "Nerede?" that holds *instrument*."""
    if instrument.asset_class is AssetClass.CRYPTO:
        return "Kripto"
    return "Borsa İstanbul" if instrument.venue == "XIST" else "ABD borsası"


def _currency_of(position: Position) -> str:
    return MARKET_MONEY[place_of(instrument_from_canonical_id(position.instrument))]


# A label of a form is also the name of its field in a message about it.
def _price_question(currency: str, verb: str) -> str:
    return f"Tanesini kaç {MONEY_WORDS[currency][1]} {verb}?"


def _stop_label(currency: str) -> str:
    return f"Zararı kesme fiyatı ({MONEY_WORDS[currency][0]}, varsa)"


def fill_purchase(
    place: str, code: str, quantity: str, price: str, stop: str, currency: str,
) -> None:
    """Keep a purchase of today for the form. This run has drawn the form already: the next
    one writes it into it, in place of what was typed there, and opens it. *price* and *stop*
    are in *currency*: when the market of *place* has another, both are left empty."""
    told = _FROM_CALCULATOR
    if MARKET_MONEY[place] != currency:
        price, stop, told = "", "", _PRICES_TO_TYPE
    st.session_state["to_fill"] = dict(
        bought_place=place, bought_code=code, bought_quantity=quantity, bought_price=price,
        bought_day=f"{today():%d.%m.%Y}", bought_stop=stop, from_calculator=told,
    )


def _purchase_form(*, broken: bool) -> None:
    if told := st.session_state.get("from_calculator"):
        wanted = MARKET_MONEY[st.session_state["bought_place"]]  # as it is chosen now
        st.info(told.format(MONEY_WORDS[wanted][0]))
    place = st.radio("Nerede?", list(PLACES), horizontal=True, key="bought_place")
    currency = MARKET_MONEY[place]
    st.text_input("Kodu", placeholder=PLACES[place][1], key="bought_code")
    st.text_input("Kaç adet aldın?", placeholder="100", key="bought_quantity")
    st.text_input(_price_question(currency, "aldın"), placeholder="50", key="bought_price")
    if place == "Kripto":
        st.caption(_COIN_PRICE)
    st.text_input("Ne zaman aldın?", placeholder="15.12.2026", key="bought_day")
    st.text_input(_stop_label(currency), placeholder="47", key="bought_stop")
    st.button("Kaydet", key="save_purchase", on_click=_save_purchase, disabled=broken)
    for sentence in st.session_state.pop("purchase_errors", []):
        st.error(sentence)
    if "refused_code" in st.session_state:
        st.text(st.session_state.pop("refused_code"))  # st.text: typed text is no Markdown


def _save_purchase() -> None:
    """Write the typed purchase; the form is emptied only when it is written."""
    errors: list[str] = []
    currency = MARKET_MONEY[st.session_state["bought_place"]]
    typed = st.session_state.get("bought_code", "").strip()
    if not typed:
        errors.append("Kodu: bu alanı doldur.")
    quantity = _number_of("Kaç adet aldın?", "bought_quantity", errors)
    price = _number_of(_price_question(currency, "aldın"), "bought_price", errors)
    day = _day_of("Ne zaman aldın?", "bought_day", errors)
    stop = _number_of(_stop_label(currency), "bought_stop", errors, optional=True)
    if not errors:
        market = PLACES[st.session_state["bought_place"]][0]
        instrument, code = _bought_instrument(market, typed)
        if instrument is None:
            st.session_state["refused_code"] = NOT_ADDED["unknown"].format(code)
            return
        try:
            PositionFile().add(
                instrument=instrument.canonical_id, quantity=quantity, price=price, day=day,
                stop=stop,
            )
        except PositionFileError:
            _LOG.warning("The positions cannot be written", exc_info=True)
            errors.append(_NOT_WRITTEN)
        else:
            st.session_state.update(dict.fromkeys(_FIELDS, ""))
            if st.session_state.pop("from_calculator", False):
                st.session_state["bought_open"] = False
            return
    st.session_state["purchase_errors"] = errors


def _bought_instrument(market: str, typed: str) -> tuple[Instrument | None, str]:
    """The instrument of a bought code, ``None`` when there is no such code, and the code
    as it is shown. A source that gives no answer does not lose the purchase."""
    try:
        code = written_code(typed)
    except InstrumentNotFoundError:
        return None, typed
    try:
        if market != "US":
            instrument = instrument_for(os.environ, market, code)
            known = state_of(instrument, again=True) != "unknown"
            return (instrument if known else None), code
        if alpaca_keys(os.environ) is not None:
            try:
                return instrument_for(os.environ, market, code), code
            except InstrumentNotFoundError:
                raise
            except Exception:  # no answer: the purchase is a fact all the same
                _LOG.warning("Alpaca gave no listing for %s", code, exc_info=True)
        return Instrument.equity(venue="XNAS", symbol=code), code  # the listing not asked
    except (InstrumentNotFoundError, ValueError):  # ValueError: a code that cannot be named
        return None, code


def _actions(position: Position) -> None:
    buttons = (("sell", "Sattım"), ("change", "Değiştir"), ("delete", "Sil"))
    for column, (action, label) in zip(st.columns(len(buttons)), buttons):
        column.button(label, key=f"{action} {position.id}", on_click=_open,
                      args=(action, position))
    action, chosen = st.session_state.get("doing") or (None, None)
    if chosen != position.id:
        return
    currency = _currency_of(position)
    if action == "sell":
        st.text_input("Kaç adet sattın?", key="sold_quantity")
        st.text_input(_price_question(currency, "sattın"), key="sold_price")
        st.text_input("Ne zaman sattın?", placeholder="15.12.2026", key="sold_day")
        st.button("Kaydet", key="save_sale", on_click=_sell, args=(position,))
    elif action == "change":
        if st.session_state["opened"] != position:  # changed elsewhere: show what it holds now
            _fill_fields(position)
        st.text_input("Kaç adet aldın?", key="new_quantity")
        st.text_input(_price_question(currency, "aldın"), key="new_price")
        st.text_input("Ne zaman aldın?", placeholder="15.12.2026", key="new_day")
        st.text_input(_stop_label(currency), key="new_stop")
        st.button("Kaydet", key="save_change", on_click=_save_change)
        st.caption(_CHANGE_NOTE)
    else:
        st.write("Bu alışı listeden silmek istediğine emin misin?")
        yes, no = st.columns(2)
        yes.button("Evet, sil", key="delete_yes", on_click=_delete, args=(position,))
        no.button("Vazgeç", key="delete_no", on_click=_close)
    for sentence in st.session_state.pop("action_errors", []):
        st.error(sentence)


def _open(action: str, position: Position) -> None:
    """Show the fields of *action* under the purchase, filled, or close them again."""
    shown = st.session_state.get("doing") == (action, position.id)
    st.session_state["doing"] = None if shown else (action, position.id)
    _fill_fields(position)


def _fill_fields(position: Position) -> None:
    """Write into the fields of the actions what *position* holds."""
    quantity = _plain(position.quantity)
    st.session_state.update(
        opened=position, sold_quantity=quantity, sold_price="", sold_day="",
        new_quantity=quantity, new_price=_plain(position.price),
        new_day=f"{position.day:%d.%m.%Y}",
        new_stop="" if position.stop is None else _plain(position.stop),
    )


def _close() -> None:
    st.session_state["doing"] = None


def _sell(position: Position) -> None:
    errors: list[str] = []
    quantity = _number_of("Kaç adet sattın?", "sold_quantity", errors)
    price = _number_of(_price_question(_currency_of(position), "sattın"), "sold_price", errors)
    day = _day_of("Ne zaman sattın?", "sold_day", errors)
    if day is not None and day < position.day:
        errors.append("Ne zaman sattın: alış gününden önce olamaz.")
    _change(errors, lambda file: file.sell(position.id, quantity, price, day))


def _save_change() -> None:
    errors: list[str] = []
    currency = _currency_of(st.session_state["opened"])
    quantity = _number_of("Kaç adet aldın?", "new_quantity", errors)
    price = _number_of(_price_question(currency, "aldın"), "new_price", errors)
    day = _day_of("Ne zaman aldın?", "new_day", errors)
    stop = _number_of(_stop_label(currency), "new_stop", errors, optional=True)
    _rewrite(st.session_state["opened"], errors,
             quantity=quantity, price=price, day=day, stop=stop)


def _unsell(position: Position) -> None:
    _rewrite(position, [], sold_price=None, sold_day=None)


def _rewrite(shown: Position, errors: list[str], **fields) -> None:
    """Write *fields* into a purchase, unless the file no longer holds it as it was shown."""
    def write(file: PositionFile) -> None:
        if shown in file.load():
            file.replace(replace(shown, **fields))
        else:
            errors.append(_CHANGED)

    _change(errors, write)


def _delete(position: Position) -> None:
    _change([], lambda file: file.remove(position.id))


def _change(errors: list[str], write: Callable[[PositionFile], None]) -> None:
    if not errors:
        try:
            write(PositionFile())
        except PositionFileError:
            _LOG.warning("The positions cannot be written", exc_info=True)
            errors.append(_NOT_WRITTEN)
        except MoreThanHeld as error:
            errors.append(f"Kaç adet sattın: elinde {_plain(error.held)} adet var.")
        except ValueError:  # removed in another window
            errors.append("Bu alış artık karnende yok.")
    if errors:
        st.session_state["action_errors"] = errors
    else:
        _close()


def _number_of(
    label: str, key: str, errors: list[str], *, optional: bool = False,
) -> Decimal | None:
    """The number above 0 in the field *key*, or ``None`` with what is wrong in *errors*."""
    label = label.rstrip("?")  # the errors name the field
    typed = st.session_state.get(key, "").strip()
    if not typed:
        if not optional:
            errors.append(f"{label}: bu alanı doldur.")
        return None
    try:
        number = read_number(typed)
    except ValueError:
        errors.append(f"{label}: bunu sayı olarak okuyamadım. Örnek: 100.000 ya da 2.500,50")
        return None
    if number <= 0:
        errors.append(f"{label}: 0'dan büyük olmalı.")
        return None
    return number


def _day_of(label: str, key: str, errors: list[str]) -> date | None:
    label = label.rstrip("?")
    typed = st.session_state.get(key, "").strip()
    day = read_day(typed)
    if not typed:
        errors.append(f"{label}: bu alanı doldur.")
    elif day is None:
        errors.append(f"{label}: bunu tarih olarak okuyamadım. Örnek: 15.12.2026")
    elif day > today():
        errors.append(f"{label}: bugünden sonra olamaz.")
    else:
        return day
    return None


def read_day(typed: str) -> date | None:
    """``15.12.2026``, ``15/12/2026`` or ``15.12.26`` as a day; ``None`` for anything else."""
    found = re.fullmatch(r"([0-9]{1,2})([./])([0-9]{1,2})\2([0-9]{2}|[0-9]{4})", typed)
    if not found:
        return None
    day, _, month, year = found.groups()
    year = int(year) + (2000 if len(year) == 2 else 0)
    try:  # a year before 1900 is a slip of the hand
        return date(year, int(month), int(day)) if year >= 1900 else None
    except ValueError:  # there is no such day
        return None
