"""The markets of the panel and the maintainer's own list (DEC-17). Texts in Turkish.

Bitcoin, SPY and the BIST 100 are always shown; the list is in
``storage/panel/watchlist.json``. Every price of the page is asked for here, also those of
``Karnem``: of Binance, of Alpaca, of the central bank (EVDS) and, when it is switched on,
of Yahoo Finance.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd
import streamlit as st

from trade_tool.instruments import AssetClass, Instrument, instrument_from_canonical_id
from trade_tool.market_data.provider import (
    AuthenticationError, InstrumentNotFoundError, InsufficientDataError,
)
from trade_tool.market_data.service import MarketDataService
from trade_tool.panel.charts import CONFIG, line_names, market_picture
from trade_tool.panel.market_state import MarketState, closes_state, market_state
from trade_tool.panel.positions import PositionFile, PositionFileError
from trade_tool.panel.prices import (
    BITCOIN, ISTANBUL, SPY, alpaca_keys, closed_candles, evds_key, instrument_for, is_too_old,
    market_service, written_code,
)
from trade_tool.panel.settings import WATCHLIST_PATH, load_yahoo, save_yahoo
from trade_tool.panel.turkey import ASKED_BACK, turkey
from trade_tool.panel.turkish_numbers import write_number
from trade_tool.panel.words import (
    BIST_NAME, BITCOIN_NAME, MOVEMENT, SPY_NAME, change_in_words, day_in_words,
    direction_in_words, last_day_in_words,
)
from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

_LOG = logging.getLogger(__name__)

_FIXED = {BITCOIN: BITCOIN_NAME, SPY: SPY_NAME}
SWITCH = "Grafiği göster"  # under a market; while it is on, its picture stands there
_PICTURE_BACK = timedelta(days=730)  # the year shown, and the closes before it for the average
# What the box of the BIST 100 says; for other reasons it says what every box says.
_NO_BIST = {
    "needs_evds": "BIST 100 için Merkez Bankası'nın ücretsiz anahtarı gerekiyor.",
    "key_refused": "Merkez Bankası anahtarı kabul edilmedi.",
}
# The choices of "Nerede?": the market for instrument_for and an example code.
PLACES = {
    "Borsa İstanbul": ("XIST", "THYAO"), "ABD borsası": ("US", "AAPL"),
    "Kripto": ("CRYPTO", "ETH"),
}
_NOT_NOW = 'Fiyat şu an alınamadı. Biraz sonra "Fiyatları yenile" düğmesine bas.'
# Why there are no prices: what a box says, and what "Ekle" says.
NO_PRICE = {
    "yahoo_off": 'Fiyat kapalı. Görmek için "Listeme ekle" bölümündeki Yahoo '
    "seçeneğini aç.",
    "needs_key": "Fiyat için ücretsiz Alpaca anahtarı gerekiyor.",
    "key_refused": "Alpaca anahtarı kabul edilmedi.",
    "short": "Fiyat geçmişi çok kısa.",
    "old": "Son fiyat çok eski, artık işlem görmüyor olabilir.",
    "unknown": _NOT_NOW,
    "not_now": _NOT_NOW,
}
NOT_ADDED = {
    "yahoo_off": "Önce aşağıdaki Yahoo seçeneğini açman gerekiyor.",
    "needs_key": "ABD hisseleri için ücretsiz Alpaca anahtarı gerekiyor.",
    "key_refused": "Alpaca anahtarı kabul edilmedi.",
    "short": "Fiyat geçmişi çok kısa.",
    "old": "{} eklenmedi: son fiyatı çok eski, artık işlem görmüyor olabilir.",
    "unknown": "{} diye bir kod bulamadım. Yazımı kontrol et.",
    "not_now": "Fiyat şu an alınamadı, eklemedim. Biraz sonra yine dene.",
}
_UNKNOWN = ("Belli değil", "Yeterli geçmiş fiyat yok")
_MEANINGS = (
    'Genel yön: Fiyat son 200 günün ortalamasının üstündeyse "yükselişte", '
    'altındaysa "düşüşte" yazar. Bir günlük iniş çıkış onu çoğu zaman değiştirmez.',
    "Hareket: Fiyatın bir günde ortalama ne kadar oynadığına bakar ve kendi son bir "
    "yılıyla karşılaştırır.",
    "Zirveden uzaklık: Son bir yılın en yüksek kapanışından ne kadar aşağıda olduğunu "
    "gösterir.",
    "SPY, Amerika'nın en büyük 500 şirketini birlikte takip eden bir fondur.",
    "BIST 100'ün gün içi en yüksek ve en düşük değerleri kaynakta yok, o yüzden hareketi "
    "günlük kapanışlardan hesaplanır.",
    "Bunlar olanı anlatır, ne olacağını söylemez.",
)


def market_section() -> None:
    st.subheader("Piyasanın havası", anchor=False)
    entries = listed()
    boxes = st.container()  # the parts below keep their place, and so stay open
    with boxes:
        for canonical_id, name in _FIXED.items():
            _box(instrument_from_canonical_id(canonical_id), name)
        _bist_box()
        if entries is None:
            st.write("Listen okunamadı, dosyaya dokunmadım.")
        if entries:
            st.markdown("**Listen**")
            with st.container(gap="xsmall"):  # closer than the rest, so they read as a list
                for instrument in entries:
                    _entry(instrument)
    # With their icons these two do not look like entries of the list.
    with st.expander("Listeme ekle", icon=":material/add:"):
        _add_form(broken=entries is None)
    with st.expander("Bunlar ne demek?", icon=":material/help:"):
        for sentence in _MEANINGS:
            st.write(sentence)
    names = ["Binance", "Alpaca"]
    if load_yahoo():
        names.append("Yahoo Finance")
    if evds_key(os.environ):
        names.append("TCMB EVDS")
    sources = f"{', '.join(names[:-1])} ve {names[-1]}"
    st.caption(f"Fiyatlar son kapanıştandır, anlık değildir. Kaynak: {sources}.")
    st.button("Fiyatları yenile", on_click=clear_prices)


def listed() -> list[Instrument] | None:
    """The entries of the list in the order in which they were added; ``None`` when the
    file cannot be read."""
    try:
        entries = WatchlistStore(str(WATCHLIST_PATH)).load()
        return [instrument_from_canonical_id(entry) for entry in entries]
    except (WatchlistStoreError, ValueError):
        _LOG.warning("The list cannot be read", exc_info=True)
        return None


def today() -> date:
    """The day in Istanbul, which is the maintainer's."""
    return _now().astimezone(ISTANBUL).date()


def is_old(day: date) -> bool:
    """Whether a last close of *day* is too far back to be a price."""
    return is_too_old(day, _now())


def _source(instrument: Instrument) -> MarketDataService | str:
    """The service that is asked about *instrument*, or why there is none."""
    yahoo = load_yahoo() is True
    keys = alpaca_keys(os.environ)
    if instrument.venue == "XIST":
        if not yahoo:
            return "yahoo_off"
    elif instrument.asset_class is not AssetClass.CRYPTO and keys is None:
        return "needs_key"
    return _service(keys, yahoo)


def state_of(instrument: Instrument, *, again: bool = False) -> MarketState | str:
    """The state of *instrument*, or why there are no prices (a key of the sentences).

    An answer of a source is kept for 15 minutes; *again* asks anew.
    """
    service = _source(instrument)
    if isinstance(service, str):
        return service
    if again:
        _look_at.clear(instrument.canonical_id, service)
    return _look_at(instrument.canonical_id, service)


def closes_of(
    instrument: Instrument, since: date, *, total_return: bool = False,
) -> pd.Series | str:
    """The closed daily closes of *instrument* back to *since*, or why there are none.
    *total_return* gives them with the dividends."""
    found = candles_of(instrument, since, total_return=total_return)
    return found if isinstance(found, str) else found["close"]


def candles_of(
    instrument: Instrument, since: date, *, total_return: bool = False,
) -> pd.DataFrame | str:
    """The whole daily candles of which ``closes_of`` gives the closes, or why there are
    none: both are one question to the source, and one answer that is remembered."""
    service = _source(instrument)
    if isinstance(service, str):
        return service
    return _candles(instrument.canonical_id, since, total_return, service)


def turkey_series() -> tuple[pd.Series, pd.Series, pd.Series] | str:
    """The BIST 100, its return index and the price of one dollar in lira, or why there are
    none. One call of the central bank serves the whole page."""
    key = evds_key(os.environ)
    if key is None:
        return "needs_evds"
    try:
        oldest = min((each.day for each in PositionFile().load()), default=None)
    except PositionFileError:  # Karnem says so
        oldest = None
    return _ask_turkey(oldest if oldest and oldest < today() - ASKED_BACK else None, key)


def clear_prices() -> None:
    """Forget every answer of a source, also every failure."""
    for remembered in (_look_at, _candles, _ask_turkey):
        remembered.clear()


@st.cache_resource(show_spinner=False)
def _service(keys: tuple[str, str] | None, yahoo: bool) -> MarketDataService:
    """One service for the whole page for each combination, so that Binance's list of
    markets is loaded once. *keys* only tell the combinations apart."""
    return market_service(os.environ, yahoo=yahoo)


@st.cache_data(ttl=15 * 60, show_spinner="Fiyatlar geliyor...")
def _look_at(canonical_id: str, _service: MarketDataService) -> MarketState | str:
    """The state of a market, or the reason of the failure. A failure is returned and not
    raised: the cache keeps no call that raised, and Streamlit runs the page at every input.
    """
    instrument = instrument_from_canonical_id(canonical_id)
    year = 365 if instrument.asset_class is AssetClass.CRYPTO else 252
    now = _now()
    try:
        candles = closed_candles(_service, instrument, now=now)
        state = market_state(candles, year=year)
    except Exception as error:  # the reader gets one sentence, the console the reason
        return _reason(error, canonical_id)
    return "old" if is_old(state.day) else state


@st.cache_data(ttl=15 * 60, show_spinner="Fiyatlar geliyor...")
def _candles(
    canonical_id: str, since: date, total_return: bool, _service: MarketDataService,
) -> pd.DataFrame | str:
    instrument = instrument_from_canonical_id(canonical_id)
    try:
        return closed_candles(
            _service, instrument, now=_now(), since=since, total_return=total_return,
        )
    except Exception as error:
        return _reason(error, canonical_id)


@st.cache_data(ttl=6 * 60 * 60, show_spinner="Fiyatlar geliyor...")
def _ask_turkey(since: date | None, key: str):
    """``turkey`` from *since*, or from 420 days ago without it, or why it failed."""
    try:
        return turkey(key, since or today() - ASKED_BACK, today())
    except Exception as error:
        return _reason(error, "EVDS")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _reason(error: Exception, what: str) -> str:
    _LOG.warning("No prices for %s", what, exc_info=error)
    if isinstance(error, AuthenticationError):
        return "key_refused"
    if isinstance(error, InstrumentNotFoundError):
        return "unknown"
    if isinstance(error, InsufficientDataError):
        return "short"
    return "not_now"


def _box(instrument: Instrument, name: str) -> None:
    """A market that is always shown."""
    with st.container(border=True):
        st.markdown(f"**{name}**")
        _content(instrument, state_of(instrument), key=f"chart {instrument.canonical_id}")


def _entry(instrument: Instrument) -> None:
    """An entry of the list: one line, which opens to what a box holds under its name."""
    found = state_of(instrument)
    # With a key an opened line stays open when its words change with a new price, and
    # when a line above it is taken out.
    with st.expander(_line(instrument, found), key=f"entry {instrument.canonical_id}"):
        # A market of the page can be in the list too: each has its own switch.
        _content(instrument, found, key=f"chart list {instrument.canonical_id}")
        st.button(
            "Listeden çıkar", key=f"remove {instrument.canonical_id}",
            on_click=_remove, args=(instrument.canonical_id,),
        )


def _line(instrument: Instrument, found: MarketState | str) -> str:
    """What an entry says while it is closed: the code, the price, the last day and the
    general direction."""
    parts = [f"**{instrument.symbol}**"]  # a code is letters and digits only
    if isinstance(found, str):
        parts.append("fiyat yok")
    else:
        crypto = instrument.asset_class is AssetClass.CRYPTO
        parts.append(f"{_price(found.close, crypto=crypto)} {_sign_in_text(instrument)}")
        if found.change_pct is not None:
            parts.append(f"son gün {last_day_in_words(found.change_pct)}")
        parts.append(f"genel yönü {direction_in_words(found.rising)}")
    return " · ".join(parts)


def _content(instrument: Instrument, found: MarketState | str, *, key: str) -> None:
    """The figures of a market and the switch of its picture, or why there are no prices.
    *key* is that of the switch."""
    if isinstance(found, str):
        st.write(NO_PRICE[found])
        return
    crypto = instrument.asset_class is AssetClass.CRYPTO
    _state_lines(*_texts(found, _sign_in_text(instrument), crypto=crypto))
    if st.toggle(SWITCH, key=key):
        _picture_of_market(instrument, found.close, key)


def _sign_in_text(instrument: Instrument) -> str:
    """The money of a price in Markdown: a pair of dollar signs would be set as mathematics."""
    return "TL" if instrument.venue == "XIST" else r"\$"


def _bist_box() -> None:
    with st.container(border=True):
        st.markdown(f"**{BIST_NAME}**")
        series = turkey_series()
        if isinstance(series, str):
            state = series
        else:
            try:
                state = closes_state(series[0], year=252)
            except Exception as error:  # too few closes, for one
                state = _reason(error, "BIST 100")
        if not isinstance(state, str) and is_old(state.day):
            state = "old"
        if isinstance(state, str):
            st.write(_NO_BIST.get(state) or NO_PRICE[state])
        else:
            _state_lines(*_texts(state, "", crypto=False))
            if st.toggle(SWITCH, key="chart bist"):  # the series of the box serves it
                decimals = price_decimals(Decimal(str(state.close)), crypto=False)
                figure = market_picture(series[0], "Endeks", decimals=decimals, sign="")
                show_picture(figure, "chart bist")


def sign_of(instrument: Instrument) -> str:
    """The money of a price as a picture writes it; Markdown wants the dollar sign escaped."""
    return "TL" if instrument.venue == "XIST" else "$"


def show_picture(figure, key: str) -> None:
    """A figure of ``charts`` under the names of its lines; *key* keeps two of the same market
    apart."""
    with st.container(gap="xxsmall"):
        st.html(line_names(figure))
        st.plotly_chart(figure, config=CONFIG, key=f"picture {key}")


def _picture_of_market(instrument: Instrument, close: float, key: str) -> None:
    """The closes of a year under a market, or why there are none. *close* is the one shown."""
    closes = closes_of(instrument, today() - _PICTURE_BACK)
    if isinstance(closes, str):
        st.write(NO_PRICE[closes])
        return
    crypto = instrument.asset_class is AssetClass.CRYPTO
    decimals = price_decimals(Decimal(str(close)), crypto=crypto)
    figure = market_picture(closes, "Fiyat", decimals=decimals, sign=sign_of(instrument))
    show_picture(figure, key)


def _state_lines(close_line: str, parts: list[tuple[str, str, str]]) -> None:
    st.write(close_line)
    for column, (label, value, under) in zip(st.columns(len(parts)), parts):
        column.metric(label, value)
        column.caption(under)


def _add_form(*, broken: bool) -> None:
    place = st.radio("Nerede?", list(PLACES), horizontal=True, key="place")
    market, example = PLACES[place]
    typed = st.text_input("Kodu", placeholder=example, key="code")
    if st.button("Ekle", disabled=broken) and typed.strip():
        added, sentence = _add(market, typed)
        if added:
            st.session_state["added"] = sentence
            st.rerun()  # the calculator and the boxes above have to show the new entry
        st.text(sentence)  # st.text: typed text is never read as Markdown
    elif "added" in st.session_state:
        st.text(st.session_state.pop("added"))

    yahoo = load_yahoo()
    if yahoo is None or "yahoo" not in st.session_state:
        st.session_state["yahoo"] = yahoo is True
    st.toggle(
        "Borsa İstanbul fiyatlarını Yahoo Finance'ten al", key="yahoo",
        on_change=_save_choice, disabled=yahoo is None,
    )
    st.caption(
        "Ücretsiz tek kaynak bu. Ama Yahoo'nun kullanım şartları fiyatların programla "
        "toplanmasına izin vermiyor. Açıp açmamak senin kararın."
    )
    if yahoo is None:
        st.write("Ayar dosyası okunamadı, dosyaya dokunmadım.")


def _add(market: str, typed: str) -> tuple[bool, str]:
    """Write the typed code of *market* into the list: whether it was, and the sentence
    about it. The prices are asked for first, so only what has prices is written."""
    code = typed.strip()
    try:
        code = written_code(code)
        if market == "US" and alpaca_keys(os.environ) is None:
            return False, NOT_ADDED["needs_key"]
        instrument = instrument_for(os.environ, market, code)
    except Exception as error:
        return False, NOT_ADDED[_reason(error, code)].format(code)
    store = WatchlistStore(str(WATCHLIST_PATH))
    try:
        if instrument.canonical_id in store.load():
            return False, f"{code} zaten listende."
        found = state_of(instrument, again=True)
        if isinstance(found, str):
            return False, NOT_ADDED[found].format(code)
        WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
        store.add(instrument.canonical_id)
    except (WatchlistStoreError, OSError):
        _LOG.warning("The list cannot be written", exc_info=True)
        return False, "Listeye yazılamadı."
    return True, f"{code} listeye eklendi."


def _remove(canonical_id: str) -> None:
    try:
        WatchlistStore(str(WATCHLIST_PATH)).remove(canonical_id)
    except WatchlistStoreError:
        _LOG.warning("The list cannot be written", exc_info=True)
    if st.session_state.get("choice") == canonical_id:  # the calculator's choice
        st.session_state["choice"] = ""


def _save_choice() -> None:
    try:
        save_yahoo(st.session_state["yahoo"])
    except (OSError, ValueError):
        _LOG.warning("The settings cannot be written", exc_info=True)
        st.session_state["yahoo"] = load_yahoo() is True


def _texts(
    state: MarketState, sign: str, *, crypto: bool,
) -> tuple[str, list[tuple[str, str, str]]]:
    """The line under the name, and label, value and explanation of the three parts."""
    direction = movement = _UNKNOWN
    if state.rising is not None:
        side = "üstünde" if state.rising else "altında"
        under = f"200 günlük ortalamasının %{_number(abs(state.distance_pct), 1)} {side}"
        if state.turned:
            under += f", önceki kapanışta {'altındaydı' if state.rising else 'üstündeydi'}"
        direction = ("Yükselişte" if state.rising else "Düşüşte", under)
    if state.volatility is not None:
        movement = (
            MOVEMENT[state.volatility],
            f"Günde ortalama %{_number(state.volatility_pct, 1)} oynuyor",
        )
    fall = _number(abs(state.fall_pct), 1)
    parts = [
        ("Genel yön", *direction),
        ("Hareket", *movement),
        (
            "Zirveden uzaklık",
            "Zirvede" if fall == "0,0" else f"%{fall} aşağıda",
            f"Son bir yılın zirvesi: {day_in_words(state.peak_day)}",
        ),
    ]
    written = _price(state.close, crypto=crypto)
    line = f"{day_in_words(state.day)} kapanışı: {written} {sign}".rstrip()
    if state.change_pct is not None:
        change = change_in_words(state.change_pct)
        line += f" (öncekine göre {change})" if change else " (öncekiyle aynı)"
    return line, parts


def _price(close: float, *, crypto: bool) -> str:
    """A close as the page writes it, without its money."""
    price = Decimal(str(close))
    return write_number(price, price_decimals(price, crypto=crypto))


def price_decimals(price: Decimal, *, crypto: bool) -> int:
    """The decimals a price is written with. A stop gets those of its entry price."""
    if price >= (100 if crypto else 1):
        return 2
    if price >= 1 or not crypto:
        return 4
    return max(6, 3 - price.adjusted())  # at least four significant digits


def _number(value: float, decimals: int) -> str:
    return write_number(Decimal(str(value)), decimals)
