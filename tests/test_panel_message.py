"""The daily message of the panel (issue #284). No test reaches the network; nothing is sent."""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
import traceback
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import requests

from trade_tool.instruments import Instrument, MarketType
from trade_tool.market_data.provider import AuthenticationError, NetworkError
from trade_tool.panel import message, telegram
from trade_tool.panel.positions import PositionFile
from trade_tool.panel.settings import WATCHLIST_PATH, save_yahoo
from trade_tool.watchlists import WatchlistStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2027, 1, 2, 5, tzinfo=timezone.utc)  # a morning in Istanbul
LAST = date(2027, 1, 1)  # the last closed day of every made-up history
TOKEN = "123456:made-up_token-for-tests"
CHAT = 42

# The text of the issue, character by character.
EXAMPLE = """Panel, 2 Ocak (son kapanışlara göre)

Bitcoin: %1,3 düştü. Genel yönü düşüşte, hareketi oynak, zirveden %49,1 aşağıda
ABD borsası (SPY): %1,2 düştü. Genel yönü yükselişte, hareketi sakin, zirveden %1,2 aşağıda
BIST 100: %1,0 yükseldi. Genel yönü yükselişte, hareketi normal, zirvede

Listende son gün: AAPL +%0,2, KO +%0,2, ETH -%0,3
Listende yükselişte: AAPL, KO
Listende düşüşte: ETH

Kazancın (THYAO hariç): TL olarak %41,2, dolar olarak %30,7
Zararı kesme fiyatına inen: BTC

Borsa İstanbul hisseleri bu mesajda yok: ASELS, THYAO
Fiyatı şu an alınamayan: XYZ

Yatırım tavsiyesi değildir."""


def crypto(symbol: str) -> str:
    return Instrument.crypto(
        venue="BINANCE", symbol=symbol, base_currency=symbol, quote_currency="USDT",
        market_type=MarketType.SPOT,
    ).canonical_id


def us(symbol: str, venue: str = "XNAS") -> str:
    return Instrument.equity(venue=venue, symbol=symbol).canonical_id


def bist(symbol: str) -> str:
    return Instrument.equity(venue="XIST", symbol=symbol).canonical_id


LIST = [us("AAPL"), us("KO", "XNYS"), crypto("ETH"), bist("ASELS"), us("XYZ")]


# -- made-up histories -------------------------------------------------------------


def candles(closes, spread=1.0, end: date = LAST) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    spread = np.broadcast_to(spread, closes.shape)
    return pd.DataFrame(
        {"open": closes, "high": closes + spread, "low": closes - spread,
         "close": closes, "volume": 1.0},
        index=pd.date_range(end=end, periods=len(closes), freq="D", tz="UTC"),
    )


def bitcoin(end: date = LAST) -> pd.DataFrame:
    """Falling, restless, 49.1 percent below the peak of 256.8; the last close is 130.7."""
    closes = [100.0] * 100 + [256.8] + [200.0] * 259 + list(np.linspace(200, 130.7, 40))
    return candles(closes, spread=[1] * 360 + [10] * 40, end=end)


def histories() -> dict:
    return {
        "BTC": bitcoin(),
        # rising and calm, 1.2 percent below its peak
        "SPY": candles([*np.linspace(300, 500, 299), 494], spread=[10] * 280 + [0.5] * 20),
        "AAPL": candles(np.linspace(100, 200, 300)),
        "KO": candles(np.linspace(100, 200, 300)),
        "ETH": candles(np.linspace(200, 100, 400)),
        "XYZ": NetworkError("down"),
    }


def bank_series() -> tuple:
    """A rising BIST 100 with a movement in the middle of its year, and the dollar rate."""
    growth = [0.001] * 150 + [0.02] * 100 + [0.01] * 50
    levels = 1000 * np.cumprod([1.0] + [1 + each for each in growth])
    days = [LAST - timedelta(days=back) for back in range(len(levels) - 1, -1, -1)]
    rate = pd.Series({date(2026, 6, 1): 13.07, LAST: 14.12}, dtype="float64")
    return pd.Series(levels, index=days), pd.Series(levels, index=days), rate


# -- the panel of the test ---------------------------------------------------------


class Service:
    def __init__(self):
        self.answers = histories()
        self.asked = []  # (symbol, days)

    def fetch_ohlcv(self, instrument, timeframe, *, limit, adjustment):
        self.asked.append((instrument.symbol, limit))
        answer = self.answers[instrument.symbol]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(candles=answer, last_candle_complete=True)


class Bank:
    def __init__(self):
        self.answer = bank_series()
        self.asked = []  # (first, last)

    def __call__(self, key, first, last):
        self.asked.append((first, last))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def nothing_is_posted(*args, **kwargs):
    raise AssertionError("a test reached Telegram")


@pytest.fixture(autouse=True)
def panel(tmp_path, monkeypatch):
    """The files of the panel in a folder of their own, made-up sources and made-up keys."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APCA_API_KEY_ID", "made-up-id")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "made-up-secret")
    monkeypatch.setenv("EVDS_API_KEY", "made-up-key")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    service, bank, yahoo = Service(), Bank(), []

    def market_service(environ, **options):
        yahoo.append(options["yahoo"])
        return service

    monkeypatch.setattr(message, "market_service", market_service)
    monkeypatch.setattr(message, "turkey", bank)
    monkeypatch.setattr(message, "_now", lambda: NOW)
    monkeypatch.setattr(requests, "post", nothing_is_posted)
    return SimpleNamespace(service=service, bank=bank, yahoo=yahoo)


@pytest.fixture(autouse=True)
def waits(monkeypatch) -> list:
    """No test waits for real: how long the command would have waited, one entry a wait."""
    asked = []
    monkeypatch.setattr(message, "sleep", asked.append)
    return asked


def enter(*entries: str) -> None:
    WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    WatchlistStore(str(WATCHLIST_PATH)).save(list(entries))


def buy(instrument: str, price="100", day=date(2026, 6, 1), stop=None, **sale) -> None:
    PositionFile().add(
        instrument=instrument, quantity=Decimal("1"), price=Decimal(price), day=day,
        stop=None if stop is None else Decimal(stop), **sale,
    )


def example() -> None:
    """The list and the purchases behind the text of the issue."""
    enter(*LIST)
    buy(crypto("BTC"), stop="131")  # a stop raised above the price; the last close is 130.7
    buy(bist("THYAO"))


def written() -> str:
    return message.write_message(dict(os.environ), now=NOW)


def changed(*pairs: tuple) -> str:
    text = EXAMPLE
    for old, new in pairs:
        assert old in text, old
        text = text.replace(old, new)
    return text


# -- the text ----------------------------------------------------------------------


def test_the_message_of_a_made_up_portfolio():
    example()

    assert written() == EXAMPLE


def test_each_instrument_is_asked_once_for_the_days_of_the_page(panel):
    example()
    enter(*LIST, crypto("BTC"))  # a market, on the list and bought
    buy(crypto("ETH"), day=date(2025, 1, 2))

    written()

    assert sorted(panel.service.asked) == [
        ("AAPL", 300), ("BTC", 400), ("ETH", 400), ("KO", 300), ("SPY", 300), ("XYZ", 300),
    ]
    assert panel.bank.asked == [(date(2025, 1, 2), date(2027, 1, 2))]  # the older purchase


def test_the_central_bank_is_asked_420_days_back(panel):
    written()

    assert panel.bank.asked == [(date(2027, 1, 2) - timedelta(days=420), date(2027, 1, 2))]


def test_nothing_is_asked_of_yahoo_although_its_switch_is_on(panel):
    example()
    save_yahoo(True)

    text = written()

    assert panel.yahoo == [False]
    assert not {"ASELS", "THYAO"} & {symbol for symbol, _ in panel.service.asked}
    assert text == EXAMPLE


def test_without_anything_of_the_maintainer_there_are_the_markets():
    assert written() == "\n\n".join((
        "Panel, 2 Ocak (son kapanışlara göre)",
        EXAMPLE.split("\n\n")[1],
        "Yatırım tavsiyesi değildir.",
    ))


DAYS = "Listende son gün: AAPL +%0,2, KO +%0,2, ETH -%0,3\n"
LISTING = DAYS + "Listende yükselişte: AAPL, KO\nListende düşüşte: ETH\n\n"
SPY_TEXT = ("\nABD borsası (SPY): %1,2 düştü. Genel yönü yükselişte, hareketi sakin, "
            "zirveden %1,2 aşağıda")
BIST_TEXT = "\nBIST 100: %1,0 yükseldi. Genel yönü yükselişte, hareketi normal, zirvede"
MISSING = "\nFiyatı şu an alınamayan: XYZ"
STOPPED = "\nZararı kesme fiyatına inen: BTC"
BIST_LINE = "Borsa İstanbul hisseleri bu mesajda yok: ASELS, THYAO\n"


def no_list(panel, monkeypatch):
    WATCHLIST_PATH.unlink()
    return changed((LISTING, ""), ("ASELS, THYAO", "THYAO"), (MISSING, ""))


def an_empty_list(panel, monkeypatch):
    enter()
    return changed((LISTING, ""), ("ASELS, THYAO", "THYAO"), (MISSING, ""))


def no_purchase(panel, monkeypatch):
    Path("storage/panel/positions.json").unlink()
    return changed(("Kazancın (THYAO hariç): TL olarak %41,2, dolar olarak %30,7"
                    + STOPPED + "\n\n", ""), ("ASELS, THYAO", "ASELS"))


def only_sold_purchases(panel, monkeypatch):
    Path("storage/panel/positions.json").unlink()
    sale = {"sold_price": Decimal("150"), "sold_day": date(2026, 7, 1)}
    buy(crypto("BTC"), **sale)
    buy(bist("THYAO"), **sale)
    return changed(("Kazancın (THYAO hariç): TL olarak %41,2, dolar olarak %30,7"
                    + STOPPED + "\n\n", ""), ("ASELS, THYAO", "ASELS"))


def no_key_of_the_central_bank(panel, monkeypatch):
    monkeypatch.delenv("EVDS_API_KEY")
    panel.bank.answer = AssertionError("the bank is not asked without a key")
    return changed((BIST_TEXT, ""),
                   ("TL olarak %41,2, ", ""))


def no_keys_of_alpaca(panel, monkeypatch):
    monkeypatch.delenv("APCA_API_SECRET_KEY")
    return changed(
        (SPY_TEXT, ""),
        ("AAPL +%0,2, KO +%0,2, ", ""), ("Listende yükselişte: AAPL, KO\n", ""),
        ("alınamayan: XYZ", "alınamayan: AAPL, KO, XYZ"),
    )


def no_stop_reached(panel, monkeypatch):
    Path("storage/panel/positions.json").unlink()
    buy(crypto("BTC"), stop="130")
    buy(bist("THYAO"))
    return changed((STOPPED, ""))


def nothing_of_borsa_istanbul(panel, monkeypatch):
    enter(*(entry for entry in LIST if entry != bist("ASELS")))
    Path("storage/panel/positions.json").unlink()
    buy(crypto("BTC"), stop="131")
    return changed((" (THYAO hariç)", ""), (BIST_LINE, ""))


def nothing_missing(panel, monkeypatch):
    enter(*(entry for entry in LIST if entry != us("XYZ")))
    return changed((MISSING, ""))


def no_purchase_with_a_price(panel, monkeypatch):
    Path("storage/panel/positions.json").unlink()
    buy(bist("THYAO"))
    return changed(("Kazancın (THYAO hariç): TL olarak %41,2, dolar olarak %30,7"
                    + STOPPED + "\n\n", ""))


@pytest.mark.parametrize("setup", [
    no_list, an_empty_list, no_purchase, only_sold_purchases, no_key_of_the_central_bank,
    no_keys_of_alpaca, no_stop_reached, nothing_of_borsa_istanbul, nothing_missing,
    no_purchase_with_a_price,
])
def test_a_part_with_nothing_to_say_is_left_out(panel, monkeypatch, setup):
    example()

    expected = setup(panel, monkeypatch)

    assert written() == expected


def test_a_loss(panel):
    buy(crypto("BTC"), price="250")

    assert "Kazancın: TL olarak -%43,5, dolar olarak -%47,7\n" in written()


def test_a_purchase_that_waits_for_its_first_close_counts_with_what_it_cost():
    buy(crypto("BTC"), day=date(2027, 1, 2), stop="500")

    text = written()

    assert "Kazancın: TL olarak %0,0, dolar olarak %0,0\n" in text
    assert "Zararı kesme" not in text and "hariç" not in text


def test_an_entry_with_a_short_history_has_no_direction(panel):
    example()
    panel.service.answers["XYZ"] = candles(np.linspace(100, 200, 199))

    assert written() == changed(
        ("Listende düşüşte: ETH", "Listende düşüşte: ETH\nListende yönü belli olmayan: XYZ"),
        (MISSING, ""), ("ETH -%0,3", "ETH -%0,3, XYZ +%0,3"),
    )


TURNED_DOWN = [100] * 199 + [120, 80]  # above its average, then below
TURNED_UP = [100] * 200 + [101]  # at its average, which is not above it, then above


def test_whose_direction_has_changed_stands_first_and_once(panel):
    enter(crypto("BTC"), us("KO", "XNYS"), us("AAPL"))
    buy(crypto("BTC"))  # a market, on the list and bought
    buy(crypto("SOL"))  # bought and not on the list
    panel.service.answers.update(
        BTC=candles(TURNED_DOWN), KO=candles(TURNED_UP), SOL=candles(TURNED_DOWN))
    days = [LAST - timedelta(days=back) for back in range(len(TURNED_UP) - 1, -1, -1)]
    _, total, rate = panel.bank.answer
    panel.bank.answer = (pd.Series(TURNED_UP, index=days, dtype="float64"), total, rate)

    blocks = written().split("\n\n")

    assert blocks[1] == ("Yön değişti: Bitcoin artık düşüşte, BIST 100 artık yükselişte, "
                         "KO artık yükselişte, SOL artık düşüşte")
    assert blocks[2].startswith("Bitcoin: %33,3 düştü. Genel yönü düşüşte, ")
    assert blocks[3].startswith("Listende son gün: BTC -%33,3, KO +%1,0, AAPL +%0,2\n")


def test_without_a_close_before_nothing_is_said_about_the_last_day(panel):
    example()
    panel.service.answers.update(BTC=candles([100]), XYZ=candles([100]))

    text = written()

    assert "\nBitcoin: Genel yönü belli değil, hareketi belli değil, zirvede\n" in text
    assert DAYS in text  # XYZ has a price and is not in the line


def test_a_last_day_that_rounds_to_nothing(panel):
    example()
    hardly_lower = candles([200] * 300 + [199.96])
    panel.service.answers.update(BTC=hardly_lower, ETH=hardly_lower)

    text = written()

    assert "\nBitcoin: değişmedi. Genel yönü düşüşte, " in text
    assert "Listende son gün: AAPL +%0,2, KO +%0,2, ETH %0,0\n" in text


def test_an_old_close_is_named_by_its_day_and_a_turn_since_then(panel):
    enter(us("KO", "XNYS"))
    panel.service.answers.update(
        BTC=candles(TURNED_DOWN, end=date(2027, 1, 3)),  # turned yesterday
        KO=candles(TURNED_UP),  # turned on Friday, as all but Bitcoin end there
        SPY=candles([100] * 301),
    )
    _, total, rate = panel.bank.answer
    panel.bank.answer = (pd.Series([1000.0], index=[LAST]), total, rate)  # one close only
    monday = datetime(2027, 1, 4, 5, tzinfo=timezone.utc)

    lines = message.write_message(dict(os.environ), now=monday).splitlines()

    assert lines[2] == "Yön değişti: Bitcoin artık düşüşte, KO 1 Ocak'tan beri yükselişte"
    assert lines[4].startswith("Bitcoin: %33,3 düştü. Genel yönü düşüşte, ")
    assert lines[5].startswith("ABD borsası (SPY): 1 Ocak'ta değişmedi. Genel yönü ")
    assert lines[6] == "BIST 100: Genel yönü belli değil, hareketi belli değil, zirvede"


def test_the_ending_after_a_day_follows_its_month(panel):
    enter(us("KO", "XNYS"))
    panel.service.answers["KO"] = candles(TURNED_UP, end=date(2027, 6, 1))
    later = datetime(2027, 6, 3, 5, tzinfo=timezone.utc)

    text = message.write_message(dict(os.environ), now=later)

    assert "\nYön değişti: KO 1 Haziran'dan beri yükselişte\n" in text


def test_what_a_source_does_not_give_is_named(panel):
    example()
    panel.service.answers.update(SPY=NetworkError("down"), AAPL=NetworkError("down"))
    panel.bank.answer = NetworkError("down")

    assert written() == changed(
        (SPY_TEXT, ""),
        (BIST_TEXT, ""),
        ("AAPL, KO", "KO"), ("AAPL +%0,2, ", ""), ("TL olarak %41,2, ", ""),
        ("alınamayan: XYZ", "alınamayan: ABD borsası (SPY), BIST 100, AAPL, XYZ"),
    )


def test_a_bought_market_without_a_price_is_named_once(panel):
    buy(crypto("BTC"))
    buy(crypto("ETH"))
    panel.service.answers["BTC"] = NetworkError("down")

    text = written()

    assert "Fiyatı şu an alınamayan: Bitcoin\n" in text
    assert "Kazancın (BTC hariç): " in text


@pytest.mark.parametrize("end, priced", [(date(2026, 12, 19), True), (date(2026, 12, 18), False)],
                         ids=["14-days-old", "15-days-old"])
def test_a_last_close_that_is_too_old_is_no_price(panel, end, priced):
    example()
    panel.service.answers["BTC"] = bitcoin(end)

    text = written()

    assert ("Genel yönü düşüşte" in text) is priced
    assert ("alınamayan: Bitcoin, XYZ" in text) is not priced
    assert ("Kazancın (THYAO hariç)" in text) is priced


@pytest.mark.parametrize("index", [bank_series()[0].iloc[:-15], pd.Series(dtype="float64")],
                         ids=["too-old", "without-a-close"])
def test_without_a_bist_100_the_dollar_rate_still_counts(panel, index):
    example()
    _, total, rate = panel.bank.answer
    panel.bank.answer = (index, total, rate)

    assert written() == changed(
        (BIST_TEXT, ""),
        ("alınamayan: XYZ", "alınamayan: BIST 100, XYZ"),
    )


def test_a_market_that_rounds_to_its_peak_is_at_it(panel):
    panel.service.answers["BTC"] = candles([*np.linspace(50, 100, 299), 99.96])

    line = next(line for line in written().splitlines() if line.startswith("Bitcoin:"))

    assert line.endswith(", zirvede")


def test_each_name_stands_once_in_the_order_of_list_or_purchases():
    enter(us("XYZ"), bist("ASELS"))
    for instrument, stop in (
        (bist("THYAO"), None), (us("XYZ"), None), (crypto("BTC"), "131"), (bist("THYAO"), None),
        (bist("ASELS"), None), (crypto("ETH"), "101"), (crypto("BTC"), "131"),
    ):
        buy(instrument, stop=stop)

    lines = written().splitlines()

    assert any(line.startswith("Kazancın (THYAO, XYZ, ASELS hariç): ") for line in lines)
    assert "Zararı kesme fiyatına inen: BTC, ETH" in lines
    assert "Borsa İstanbul hisseleri bu mesajda yok: ASELS, THYAO" in lines
    assert "Fiyatı şu an alınamayan: XYZ" in lines


def test_files_that_cannot_be_read_are_said_and_stay(panel):
    WATCHLIST_PATH.parent.mkdir(parents=True)
    WATCHLIST_PATH.write_text("{broken", encoding="utf-8")
    Path("storage/panel/positions.json").write_text("{broken", encoding="utf-8")

    assert written() == "\n\n".join((
        "Panel, 2 Ocak (son kapanışlara göre)", EXAMPLE.split("\n\n")[1],
        "Listen okunamadı.", "Karnen okunamadı.", "Yatırım tavsiyesi değildir.",
    ))
    assert WATCHLIST_PATH.read_text(encoding="utf-8") == "{broken"


# -- Telegram ----------------------------------------------------------------------


class Telegram:
    """Stands for ``requests.post``: keeps what was posted and answers from *answers*."""

    def __init__(self, *answers):
        self.posted = []  # (address, body, options)
        self.answers = list(answers)

    def post(self, address, *, json, **options):
        self.posted.append((address, json, options))
        answer = self.answers.pop(0) if self.answers else {"ok": True, "result": True}
        if isinstance(answer, Exception):
            raise answer
        return Answer(answer)


class Answer:
    def __init__(self, body):
        self.body = body

    def json(self):
        if isinstance(self.body, str):
            return json.loads(self.body)
        return self.body


def wrote(chat_id, name, kind="private") -> dict:
    return {"update_id": 1, "message": {"chat": {"id": chat_id, "type": kind,
                                                 "first_name": name}}}


def updates(*each) -> dict:
    return {"ok": True, "result": list(each)}


def reach(monkeypatch, *answers) -> Telegram:
    fake = Telegram(*answers)
    monkeypatch.setattr(requests, "post", fake.post)
    return fake


def test_a_message_goes_to_telegram_once(monkeypatch):
    fake = reach(monkeypatch)

    telegram.send(TOKEN, CHAT, "Merhaba")

    assert fake.posted == [(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        {"chat_id": CHAT, "text": "Merhaba"},
        {"timeout": 10.0, "allow_redirects": False},
    )]


def test_the_private_chats_are_those_of_people(monkeypatch):
    fake = reach(monkeypatch, updates(
        wrote(1, "Ayşe"), wrote(-2, "Grup", "group"), {"update_id": 3, "my_chat_member": {}},
        wrote(1, "Ayşe"), wrote(4, "Can"),
    ))

    assert telegram.private_chats(TOKEN) == {1: "Ayşe", 4: "Can"}
    assert fake.posted[0][0] == f"https://api.telegram.org/bot{TOKEN}/getUpdates"


def refusal(code: int) -> dict:
    return {"ok": False, "error_code": code, "description": f"Refused {TOKEN}"}


@pytest.mark.parametrize("answer, reason", [
    (refusal(401), "Telegram bot anahtarını kabul etmedi"),
    (refusal(404), "Telegram bot anahtarını kabul etmedi"),
    (refusal(403), "Bot sana yazamıyor"),
    (refusal(429), "Telegram'a çok sık istek gitti"),
    (refusal(400), "Telegram isteği kabul etmedi (hata 400)."),
    (requests.ConnectionError(f"url: /bot{TOKEN}/sendMessage"), "Telegram'a bağlanılamadı."),
    (requests.Timeout("timed out"), "Telegram'a bağlanılamadı."),
    (ValueError(f"/bot{TOKEN}"), "Telegram'a bağlanılamadı."),
    ("<html>502 Bad Gateway</html>", "Telegram anlaşılmayan bir cevap verdi."),
    ([1], "Telegram anlaşılmayan bir cevap verdi."),
    ({"ok": True}, "Telegram anlaşılmayan bir cevap verdi."),
    ({"ok": False}, "Telegram anlaşılmayan bir cevap verdi."),
], ids=["401", "404", "403", "429", "400", "no-connection", "timeout", "another-error",
        "not-json", "a-list", "no-result", "no-code"])
def test_each_failure_has_its_reason_and_keeps_the_token(monkeypatch, answer, reason):
    reach(monkeypatch, answer)

    with pytest.raises(telegram.TelegramError) as raised:
        telegram.send(TOKEN, CHAT, "Merhaba")

    error = raised.value
    assert str(error).startswith(reason)
    assert error.__cause__ is None and error.__context__ is None
    assert TOKEN not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize("result", [
    {"ok": True, "result": {"chat": 1}},
    updates({"message": {}}),
    updates({"message": {"chat": {"id": "x", "type": "private", "first_name": "A"}}}),
    updates(5),
], ids=["not-a-list", "no-chat", "no-number", "not-an-object"])
def test_updates_of_another_form(monkeypatch, result):
    reach(monkeypatch, result)

    with pytest.raises(telegram.TelegramError, match="anlaşılmayan"):
        telegram.private_chats(TOKEN)


@pytest.mark.parametrize("token", [
    "", "abc", "123456", "123456:", ":abc", "bot123456:abc", "123456:abc/getMe",
    "123456:abc?x=1", "123456:a b", "123456:abc\n", "123456:abç",
])
def test_a_token_of_another_form_reaches_no_address(monkeypatch, token):
    fake = reach(monkeypatch)

    with pytest.raises(telegram.TelegramError, match="anahtarına benzemiyor"):
        telegram.send(token, CHAT, "Merhaba")

    assert fake.posted == []


def test_the_log_of_urllib3_does_not_get_the_address(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    names = ["urllib3.connection", "urllib3.connectionpool", "urllib3.util.retry"]

    def post(address, **options):  # what urllib3 itself writes for a request
        for name in names:
            logging.getLogger(name).warning("POST %s", address)
        return Answer({"ok": True, "result": True})

    monkeypatch.setattr(requests, "post", post)

    telegram.send(TOKEN, CHAT, "Merhaba")

    assert TOKEN not in caplog.text
    assert not any(logging.getLogger(name).disabled for name in names)  # as before


# -- the command -------------------------------------------------------------------


def test_without_an_option_the_message_is_printed_and_nothing_sent(capsys):
    example()

    assert message.main([]) == 0

    assert capsys.readouterr() == (EXAMPLE + "\n", "")


def test_send_sends_the_message_to_the_stored_chat(monkeypatch, capsys):
    example()
    message.save_chat(CHAT)
    fake = reach(monkeypatch)

    assert message.main(["--send"]) == 0

    assert [body for _, body, _ in fake.posted] == [{"chat_id": CHAT, "text": EXAMPLE}]
    assert capsys.readouterr() == ("", "")


def not_connected(monkeypatch):
    return "Henüz bağlanmadın"


def no_token(monkeypatch):
    message.save_chat(CHAT)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "  ")
    return "TELEGRAM_BOT_TOKEN ayarlı değil."


def a_broken_chat_file(monkeypatch):
    message.CHAT_PATH.parent.mkdir(parents=True)
    message.CHAT_PATH.write_text("{broken", encoding="utf-8")
    return "storage/panel/message.json okunamadı"


def a_blocked_bot(monkeypatch):
    message.save_chat(CHAT)
    reach(monkeypatch, refusal(403))
    return "Bot sana yazamıyor"


def a_message_that_cannot_be_written(monkeypatch):
    message.save_chat(CHAT)
    monkeypatch.setattr(message, "write_message", lambda environ, *, now: {}[TOKEN])
    return "Olmadı: beklenmeyen bir hata (KeyError)."


@pytest.mark.parametrize("setup", [
    not_connected, no_token, a_broken_chat_file, a_blocked_bot, a_message_that_cannot_be_written,
])
def test_what_keeps_it_from_being_sent_is_one_sentence(monkeypatch, capsys, setup):
    reason = setup(monkeypatch)

    assert message.main(["--send"]) == 1

    output, error = capsys.readouterr()
    assert output == ""
    assert error.startswith(reason) and error.count("\n") == 1
    assert TOKEN not in error


def test_the_token_is_in_no_output_and_no_log(monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    example()
    message.save_chat(CHAT)
    reach(monkeypatch, *[requests.ConnectionError(f"url: /bot{TOKEN}/sendMessage")] * 4)

    assert message.main(["--send"]) == 1

    assert TOKEN not in "".join(capsys.readouterr()) + caplog.text


def test_connect_stores_the_one_chat_and_says_hello(monkeypatch, capsys):
    fake = reach(monkeypatch, updates(wrote(CHAT, "Ayşe"), wrote(CHAT, "Ayşe")))

    assert message.main(["--connect"]) == 0

    assert capsys.readouterr() == ("Ayşe\n", "")
    assert json.loads(message.CHAT_PATH.read_text(encoding="utf-8")) == {
        "version": 1, "chat_id": CHAT}
    assert fake.posted[1][1] == {
        "chat_id": CHAT, "text": "Bağlandı. Günlük mesajın buraya gelecek."}


@pytest.mark.parametrize("chats, said", [
    ([wrote(-5, "Grup", "group")],
     "Botuna henüz yazmamışsın. Telegram'da botunu aç, Başlat'a bas ve yine dene.\n"),
    ([wrote(1, "Ayşe"), wrote(2, "Can\x1b[2J")],
     "Ayşe, Can[2J\nBotuna birden fazla kişi yazmış, kime göndereceğimi bilemedim.\n"),
], ids=["nobody", "two"])
def test_connect_without_exactly_one_chat_stores_nothing(monkeypatch, capsys, chats, said):
    fake = reach(monkeypatch, updates(*chats))

    assert message.main(["--connect"]) == 1

    assert capsys.readouterr() == ("", said)
    assert not message.CHAT_PATH.exists() and len(fake.posted) == 1


def test_connect_leaves_a_chat_file_that_cannot_be_read(monkeypatch, capsys):
    a_broken_chat_file(monkeypatch)
    fake = reach(monkeypatch)

    assert message.main(["--connect"]) == 1

    assert fake.posted == []
    assert message.CHAT_PATH.read_text(encoding="utf-8") == "{broken"


def test_a_console_without_turkish_letters(monkeypatch):
    example()
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp437", newline="\n"))

    assert message.main([]) == 0

    sys.stdout.flush()
    assert "Zarar? kesme fiyat?na inen: BTC\n" in raw.getvalue().decode("cp437")


@pytest.mark.parametrize("arguments, answer, code", [
    (["--send"], {"ok": True, "result": True}, 0),
    (["--send"], refusal(403), 1),
    ([], None, 0),
], ids=["sent", "not-sent", "printed"])
def test_without_any_output_as_with_pythonw(monkeypatch, arguments, answer, code):
    example()
    message.save_chat(CHAT)
    fake = reach(monkeypatch, answer)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert message.main(arguments) == code

    assert len(fake.posted) == len(arguments)


# -- trying again (issue #288) -----------------------------------------------------

AGAIN = " 10 dakika sonra yine deneyeceğim.\n"


def no_answer() -> Exception:
    return requests.ConnectionError(f"url: /bot{TOKEN}/sendMessage")


def test_reached_on_the_second_try_with_a_message_written_anew(panel, monkeypatch, capsys):
    example()
    message.save_chat(CHAT)
    fake = reach(monkeypatch, no_answer())
    back = candles(np.linspace(100, 200, 300))  # a price that is missing comes back in the wait
    monkeypatch.setattr(message, "sleep", lambda seconds: panel.service.answers.update(XYZ=back))

    assert message.main(["--send"]) == 0

    first, second = (body["text"] for _, body, _ in fake.posted)
    assert first == EXAMPLE
    assert second == changed(
        (MISSING, ""), ("AAPL, KO", "AAPL, KO, XYZ"), ("ETH -%0,3", "ETH -%0,3, XYZ +%0,2"),
    )
    assert capsys.readouterr() == ("", "Telegram'a bağlanılamadı." + AGAIN)


def test_after_four_failures_it_ends_as_without_a_retry(monkeypatch, capsys, waits):
    message.save_chat(CHAT)
    fake = reach(monkeypatch, *(no_answer() for _ in range(4)))

    assert message.main(["--send"]) == 1

    assert len(fake.posted) == 4 and waits == [600, 600, 600]
    reason = "Telegram'a bağlanılamadı."
    assert capsys.readouterr() == ("", (reason + AGAIN) * 3 + reason + "\n")


@pytest.mark.parametrize("answer, reason", [
    (no_answer(), "Telegram'a bağlanılamadı."),
    ("<html>502 Bad Gateway</html>", "Telegram anlaşılmayan bir cevap verdi."),
    (refusal(429), "Telegram'a çok sık istek gitti. Biraz sonra yine dene."),
    (refusal(500), "Telegram isteği kabul etmedi (hata 500)."),
    (refusal(502), "Telegram isteği kabul etmedi (hata 502)."),
], ids=["no-answer", "not-telegram's-form", "429", "500", "502"])
def test_what_may_pass_is_tried_again(monkeypatch, capsys, waits, answer, reason):
    message.save_chat(CHAT)
    fake = reach(monkeypatch, answer)

    assert message.main(["--send"]) == 0

    assert len(fake.posted) == 2 and waits == [600]
    assert capsys.readouterr() == ("", reason + AGAIN)


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_a_refusal_is_not_tried_again(monkeypatch, waits, code):
    message.save_chat(CHAT)
    fake = reach(monkeypatch, refusal(code))

    assert message.main(["--send"]) == 1

    assert len(fake.posted) == 1 and waits == []


def a_token_of_another_form(monkeypatch):
    message.save_chat(CHAT)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")


@pytest.mark.parametrize("setup", [
    not_connected, no_token, a_token_of_another_form, a_broken_chat_file,
    a_message_that_cannot_be_written,
])
def test_what_waiting_cannot_cure_does_not_wait(monkeypatch, waits, setup):
    setup(monkeypatch)

    assert message.main(["--send"]) == 1

    assert waits == []


@pytest.mark.parametrize("answers", [
    [no_answer()], [updates(wrote(CHAT, "Ayşe")), no_answer()],
], ids=["asking-who-wrote", "saying-hello"])
def test_connect_does_not_wait(monkeypatch, waits, answers):
    fake = reach(monkeypatch, *answers)

    assert message.main(["--connect"]) == 1

    assert len(fake.posted) == len(answers) and waits == []


def test_it_tries_again_without_any_output(monkeypatch, waits):
    message.save_chat(CHAT)
    fake = reach(monkeypatch, no_answer())
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert message.main(["--send"]) == 0

    assert len(fake.posted) == 2 and waits == [600]


# -- waiting for a price (issue #307) ----------------------------------------------


def no_bitcoin(panel):
    # any error counts, also one that is not of the data layer
    panel.service.answers["BTC"] = RuntimeError("Network error while contacting binance")


def no_spy(panel):
    panel.service.answers["SPY"] = NetworkError("down")


def no_bist_100(panel):
    panel.bank.answer = NetworkError("down")


def bitcoin_back_after_a_wait(panel, monkeypatch, waits):
    def wait(seconds):
        waits.append(seconds)
        panel.service.answers["BTC"] = bitcoin()

    no_bitcoin(panel)
    monkeypatch.setattr(message, "sleep", wait)


def test_bitcoin_back_on_the_second_try_gives_one_complete_message(
    panel, monkeypatch, capsys, waits,
):
    example()
    message.save_chat(CHAT)
    fake = reach(monkeypatch)
    bitcoin_back_after_a_wait(panel, monkeypatch, waits)

    assert message.main(["--send"]) == 0

    assert [body["text"] for _, body, _ in fake.posted] == [EXAMPLE] and waits == [600]
    assert capsys.readouterr() == ("", "Fiyatı alınamadı: Bitcoin." + AGAIN)


@pytest.mark.parametrize("setup, name", [
    (no_bitcoin, "Bitcoin"), (no_spy, "ABD borsası (SPY)"), (no_bist_100, "BIST 100"),
], ids=["bitcoin", "spy", "bist-100"])
def test_a_market_that_stays_away_is_named_after_three_waits(
    panel, monkeypatch, capsys, waits, setup, name,
):
    message.save_chat(CHAT)
    setup(panel)
    fake = reach(monkeypatch)

    assert message.main(["--send"]) == 0

    (text,) = (body["text"] for _, body, _ in fake.posted)
    assert f"\nFiyatı şu an alınamayan: {name}\n" in text and waits == [600, 600, 600]
    assert capsys.readouterr() == ("", (f"Fiyatı alınamadı: {name}." + AGAIN) * 3)


def a_refused_key_of_alpaca(panel):
    panel.service.answers["SPY"] = AuthenticationError("Alpaca rejected the API keys")
    return "ABD borsası (SPY)"


def a_refused_key_of_the_central_bank(panel):
    panel.bank.answer = AuthenticationError("EVDS refused the key")
    return "BIST 100"


def an_old_close_of_bitcoin(panel):
    panel.service.answers["BTC"] = bitcoin(date(2026, 12, 18))
    return "Bitcoin"


def an_old_close_of_the_bist_100(panel):
    index, total, rate = bank_series()
    panel.bank.answer = (index.iloc[:-15], total, rate)
    return "BIST 100"


def an_entry_of_the_list(panel):
    enter(us("XYZ"))  # its source does not answer
    return "XYZ"


def a_purchase(panel):
    buy(crypto("DOGE"))
    panel.service.answers["DOGE"] = RuntimeError("Unknown trading pair")
    return "DOGE"


@pytest.mark.parametrize("setup", [
    a_refused_key_of_alpaca, a_refused_key_of_the_central_bank, an_old_close_of_bitcoin,
    an_old_close_of_the_bist_100, an_entry_of_the_list, a_purchase,
])
def test_what_is_not_waited_for(panel, monkeypatch, capsys, waits, setup):
    message.save_chat(CHAT)
    name = setup(panel)
    fake = reach(monkeypatch)

    assert message.main(["--send"]) == 0

    (text,) = (body["text"] for _, body, _ in fake.posted)
    assert f"\nFiyatı şu an alınamayan: {name}\n" in text and waits == []
    assert capsys.readouterr() == ("", "")


def test_a_missing_price_and_telegram_share_the_three_further_tries(
    panel, monkeypatch, capsys, waits,
):
    message.save_chat(CHAT)
    fake = reach(monkeypatch, *(no_answer() for _ in range(4)))
    bitcoin_back_after_a_wait(panel, monkeypatch, waits)

    assert message.main(["--send"]) == 1

    assert len(fake.posted) == 3 and waits == [600, 600, 600]
    reason = "Telegram'a bağlanılamadı."
    assert capsys.readouterr() == (
        "", "Fiyatı alınamadı: Bitcoin." + AGAIN + (reason + AGAIN) * 2 + reason + "\n",
    )


def test_the_plain_command_does_not_wait_for_a_price(panel, capsys, waits):
    no_bitcoin(panel)

    assert message.main([]) == 0

    assert "\nFiyatı şu an alınamayan: Bitcoin\n" in capsys.readouterr().out and waits == []


def test_it_waits_for_a_price_without_any_output(panel, monkeypatch, waits):
    message.save_chat(CHAT)
    no_bitcoin(panel)
    fake = reach(monkeypatch)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert message.main(["--send"]) == 0

    assert len(fake.posted) == 1 and waits == [600, 600, 600]


# -- what the module brings with it ------------------------------------------------

_IMPORT = """
import pathlib, sys, types
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
if sys.argv[2] == "alone":  # the package's own __init__ brings the paper executor with it
    package = types.ModuleType("trade_tool")
    package.__path__ = [str(root / "trade_tool")]
    sys.modules["trade_tool"] = package
import trade_tool.panel.message
print("\\n".join(sys.modules))
"""


@pytest.mark.parametrize("how, barred", [
    ("as-it-is", ()),
    ("alone", ("trade_tool.execution", "trade_tool.pipeline", "trade_tool.cli",
               "trade_tool.scanner", "trade_tool.streamlit_app")),
])
def test_the_message_imports_no_page_and_no_execution_code(how, barred):
    found = subprocess.run(
        [sys.executable, "-c", _IMPORT, str(ROOT), how],
        capture_output=True, text=True, check=True, cwd=ROOT,
    ).stdout.split()

    assert "trade_tool.panel.message" in found
    assert not {name.split(".")[0] for name in found} & {"streamlit", "yfinance"}
    assert not set(found) & set(barred)
