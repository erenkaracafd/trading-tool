"""Stocks of Borsa Istanbul on the dashboard without a key (issue #207)."""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from tests.conftest import _make_ohlcv
from tests.test_streamlit_app import _make_mock_plotly_module, _make_mock_streamlit_module
from trade_tool import cli, streamlit_app
from trade_tool.config import StrategyConfig
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.watchlists import WatchlistStore

TWELVE = "Twelve Data (Borsa Istanbul and US, needs a key)"
YAHOO = "Yahoo Finance (Borsa Istanbul only, no key)"
ANALYZE = "equity_code_analyze"
ADD = "equity_code_add"
KEY = "secret-twelve-data-key"
THYAO = "EQUITY:XIST:THYAO"
ASELS = "EQUITY:XIST:ASELS"
AAPL = "EQUITY:XNAS:AAPL"
RESULT_KEYS = (
    "equity_search_results",
    "equity_search_error",
    "equity_direct_analysis",
    "equity_analysis",
)


def _cache_resource():
    """Stand-in for st.cache_resource: one value for each function and its arguments."""
    built = {}

    def decorate(fn):
        def cached(*args):
            key = (fn.__qualname__, args)
            if key not in built:
                built[key] = fn(*args)
            return built[key]

        return cached

    return decorate


@pytest.fixture
def panel(monkeypatch, tmp_path):
    """The equity section with its own watchlist and the real market-data service.

    Only Yahoo's ticker and the exchange are stand-ins.  ``render`` draws the section
    once; the session and the cached services stay from one call to the next.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)
    stand = SimpleNamespace(
        built=[], asked=[], requests=[], unknown=set(), broken_pairs=set(), selected={}
    )
    stand.session = _make_mock_streamlit_module().session_state
    cache = _cache_resource()

    def candles():
        return _make_ohlcv(320, freq="D")

    def pairs(symbol, *_args, **_kwargs):
        if symbol in stand.broken_pairs:
            raise RuntimeError("exchange is down")
        return candles()

    def ticker(symbol):
        stand.asked.append(symbol)

        def history(**_kwargs):
            return pd.DataFrame() if symbol in stand.unknown else candles().rename(columns=str.title)

        return SimpleNamespace(history=history)

    def build(**kwargs):
        stand.built.append(kwargs)
        stand_ins = {"ccxt_fetcher": SimpleNamespace(fetch_ohlcv=pairs)}
        if kwargs.get("twelve_data_api_key"):
            stand_ins["twelve_data_session"] = SimpleNamespace(
                get=lambda *args, **_kwargs: stand.requests.append(args)
            )
        if kwargs.get("xist_equity_provider") == "YAHOO_FINANCE":
            stand_ins["yahoo_ticker_factory"] = ticker
        return build_application_market_data_service(**kwargs, **stand_ins)

    monkeypatch.setattr(streamlit_app, "build_application_market_data_service", build)

    def render(source=None, *, press=None, code="", run=False, include_crypto=False):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        st.session_state = stand.session
        st.cache_resource = cache
        # As Streamlit does, the radio gives its first option while nothing is chosen.
        st.radio.side_effect = lambda _label, options, **_kw: source or options[0]
        st.text_input.side_effect = (
            lambda *_a, **kw: code if kw.get("key") == "equity_code_input" else ""
        )
        st.form_submit_button.side_effect = lambda *_a, **kw: kw.get("key") == press
        st.button.side_effect = lambda *_a, **kw: run and kw.get("key") == "equity_run_analysis"
        st.checkbox.side_effect = lambda *_a, **_kw: include_crypto
        st.selectbox.side_effect = lambda *_a, **kw: next(iter(kw.get("options", [])), None)

        def multiselect(_label, *, options, key, default=(), **_kwargs):
            # As Streamlit does with a key: the browser keeps its selection when the
            # options change, and takes another one only if the script sets the value.
            if key in st.session_state:
                stand.selected[key] = st.session_state.pop(key)
            stand.selected.setdefault(key, list(default))
            stand.selected[key] = [value for value in stand.selected[key] if value in options]
            return list(stand.selected[key])

        st.multiselect.side_effect = multiselect
        streamlit_app._render_multi_market_section(st, go, StrategyConfig())
        return st, go

    stand.render = render
    return stand


def _texts(st, element):
    return [call.args[0] for call in getattr(st, element).call_args_list]


def _tables(st):
    """The tables shown, except the watchlist itself."""
    shown = [call.args[0] for call in st.dataframe.call_args_list]
    return [table for table in shown if "Status" not in table.columns]


def _forms(st):
    return [call.args[0] for call in st.form.call_args_list]


def test_the_choice_is_offered_and_twelve_data_is_the_default(panel):
    st, _ = panel.render()

    assert st.radio.call_args.args == ("Stock prices from", (TWELVE, YAHOO))
    assert st.radio.call_args.kwargs == {"key": "equity_price_source"}
    assert panel.built == [{"twelve_data_api_key": None}]
    assert _forms(st) == []
    [note] = _texts(st, "info")
    assert "TWELVE_DATA_API_KEY" in note and f'choose "{YAHOO}"' in note


def test_a_typed_code_is_analysed_without_a_key(panel):
    st, go = panel.render(YAHOO, press=ANALYZE, code="  thyao ")

    assert panel.built == [{"xist_equity_provider": "YAHOO_FINANCE"}]
    assert panel.asked == ["THYAO.IS"]
    [table] = _tables(st)
    assert table.loc[0, ["Canonical ID", "Symbol", "Venue"]].tolist() == [THYAO, "THYAO", "XIST"]
    assert "Entered code · daily analysis · Yahoo Finance" in _texts(st, "subheader")
    [figure] = go._figures
    title = figure.update_layout.call_args.kwargs["title"]
    assert title == f"THYAO (XIST) — {THYAO} · daily close · Yahoo Finance"
    assert "Watchlist is empty — enter a code above and add it." in _texts(st, "caption")
    assert _forms(st) == ["equity_code_form"]
    # The note about the missing key belongs to Twelve Data only.
    assert _texts(st, "info") == [] and _texts(st, "error") == []
    assert WatchlistStore().load() == ()


def test_a_typed_code_can_be_added_to_the_watchlist(panel):
    st, _ = panel.render(YAHOO, press=ADD, code="thyao")

    assert WatchlistStore().load() == (THYAO,)
    assert _texts(st, "success") == [f"Added {THYAO} to the watchlist."]
    assert st.multiselect.call_args.kwargs["options"] == [THYAO]
    assert panel.asked == []


@pytest.mark.parametrize(
    "code, button",
    [
        ("", ANALYZE),
        ("   ", ADD),
        ("thy ao", ANALYZE),
        ("THYAO.IS", ADD),
        ("XIST:THYAO", ANALYZE),
    ],
)
def test_a_code_that_is_not_one_gives_a_message_and_nothing_else(panel, code, button):
    st, _ = panel.render(YAHOO, press=button, code=code)

    [message] = _texts(st, "error")
    assert "Enter a Borsa Istanbul stock code" in message or "is not a valid ID" in message
    assert panel.asked == [] and WatchlistStore().load() == ()
    assert "equity_direct_analysis" not in panel.session


def test_the_last_result_does_not_stay_beside_a_bad_code(panel):
    panel.render(YAHOO, press=ANALYZE, code="THYAO")

    st, _ = panel.render(YAHOO, press=ANALYZE, code="thy ao")

    assert _tables(st) == []


def test_a_code_yahoo_does_not_know_gives_its_message(panel):
    panel.unknown.add("ZZZZ.IS")

    st, _ = panel.render(YAHOO, press=ANALYZE, code="ZZZZ")

    assert _texts(st, "error") == [
        "Direct daily analysis failed for EQUITY:XIST:ZZZZ: Yahoo Finance returned no candles"
    ]
    assert _tables(st) == []
    assert "📋 Equity watchlist" in _texts(st, "subheader")  # the rest of the section is drawn


def test_the_scan_takes_only_borsa_istanbul_stocks_from_yahoo(panel):
    WatchlistStore().save((THYAO, AAPL, ASELS))
    panel.unknown.add("ASELS.IS")

    st, go = panel.render(YAHOO, run=True, include_crypto=True)

    assert st.multiselect.call_args.kwargs["options"] == [THYAO, ASELS]
    assert _texts(st, "info") == [f"Not scanned: {AAPL}. {cli._YAHOO_XIST_ONLY}."]
    assert panel.asked == ["THYAO.IS", "ASELS.IS"]
    ids = _tables(st)[0]["Canonical ID"].tolist()
    assert ids[0] == THYAO and ids[1:] and all(i.startswith("CRYPTO:") for i in ids[1:])
    captions = _texts(st, "caption")
    assert (
        "Source of this analysis: stock prices from Yahoo Finance, crypto prices from Binance."
        in captions
    )
    assert f"**{ASELS}**: Yahoo Finance returned no candles" in captions
    [figure] = go._figures
    assert figure.update_layout.call_args.kwargs["title"].endswith("· daily close · Yahoo Finance")


def test_the_scan_list_follows_the_watchlist_and_the_source(panel, monkeypatch):
    scan_list = "equity_scan_universe_select"
    WatchlistStore().save((AAPL,))
    panel.render(YAHOO)  # nothing Yahoo serves yet

    panel.render(YAHOO, press=ADD, code="THYAO")
    panel.render(YAHOO, run=True)

    assert panel.selected[scan_list] == [THYAO] and panel.asked == ["THYAO.IS"]
    panel.selected[scan_list] = []  # the user takes it out, and it stays out
    panel.render(YAHOO, run=True)
    assert panel.selected[scan_list] == [] and panel.asked == ["THYAO.IS"]

    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)
    panel.render(TWELVE)
    assert panel.selected[scan_list] == [AAPL, THYAO]


def test_with_yahoo_a_key_in_the_environment_is_neither_passed_on_nor_shown(panel, monkeypatch):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)
    WatchlistStore().save((THYAO,))

    single, _ = panel.render(YAHOO, press=ANALYZE, code="ASELS")
    scan, _ = panel.render(YAHOO, run=True)

    assert panel.built == [{"xist_equity_provider": "YAHOO_FINANCE"}]
    assert panel.asked == ["ASELS.IS", "THYAO.IS"]
    for st in (single, scan):
        assert KEY not in str(st.mock_calls)
        assert "equity_search_form" not in _forms(st)


def test_a_change_to_yahoo_drops_the_results_of_twelve_data(panel, monkeypatch):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)
    panel.render(TWELVE)
    panel.session.update(dict.fromkeys(RESULT_KEYS, object()))

    panel.render(YAHOO)

    assert not set(RESULT_KEYS) & set(panel.session)


def test_a_change_away_from_yahoo_drops_its_results(panel):
    WatchlistStore().save((THYAO,))
    panel.render(YAHOO, press=ANALYZE, code="THYAO")
    panel.render(YAHOO, run=True)
    kept, _ = panel.render(YAHOO)
    assert len(_tables(kept)) >= 2  # the single and the daily analysis stay with their source

    st, go = panel.render(TWELVE)

    assert not set(RESULT_KEYS) & set(panel.session)
    assert _tables(st) == [] and go._figures == []


def test_each_source_keeps_its_own_service(panel, monkeypatch):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)

    panel.render(TWELVE)
    panel.render(YAHOO, press=ANALYZE, code="THYAO")
    panel.render(TWELVE)
    panel.render(YAHOO)

    assert panel.built == [
        {"twelve_data_api_key": KEY},
        {"xist_equity_provider": "YAHOO_FINANCE"},
    ]
    assert panel.asked == ["THYAO.IS"]


def test_the_search_button_is_enabled_and_an_empty_search_asks_nothing(panel, monkeypatch):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)

    st, _ = panel.render(TWELVE, press="equity_search_submit")

    [button] = st.form_submit_button.call_args_list
    assert not button.kwargs.get("disabled", False)
    assert _texts(st, "error") == ["Equity search failed: search query must not be blank"]
    assert panel.requests == []


@pytest.mark.parametrize("key", [None, "", "   "])
def test_a_message_is_shown_as_it_is_when_there_is_no_key(key):
    assert streamlit_app._sanitize_equity_message("a   b", key) == "a   b"


def test_without_a_key_a_failing_pair_shows_its_message(panel):
    panel.broken_pairs.add("ETH/USDT")

    st, go = panel.render(TWELVE, run=True, include_crypto=True)

    [failure] = [text for text in _texts(st, "caption") if text.startswith("**CRYPTO:")]
    assert failure.startswith("**CRYPTO:BINANCE:SPOT:ETH-USDT**: ")
    assert "exchange is down" in failure
    assert "Source of this analysis: crypto prices from Binance." in _texts(st, "caption")
    [figure] = go._figures
    assert figure.update_layout.call_args.kwargs["title"].endswith("· daily close · Binance")
