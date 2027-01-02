"""The short daily message of the panel, in Turkish, for the phone (M11-7, DEC-17).

``python -m trade_tool.panel.message`` prints it and sends nothing. ``--connect`` stores in
``storage/panel/message.json`` the chat that has written to the bot, and ``--send`` sends the
message there. When Telegram cannot be reached, or a market that the message always names has no
price for a reason that may pass, ``--send`` waits and tries again by itself. The token of the
bot is ``TELEGRAM_BOT_TOKEN``; the keys of the sources are those of the page.

Prices, states and gains come from the functions of the page. Yahoo Finance is never asked,
whatever the switch of the panel says, so a stock of Borsa Istanbul is only named. No amount, no
quantity and no price stands in the message: it passes through Telegram's servers. Nothing in it
says to buy or sell. No Streamlit.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import sleep

import pandas as pd

from trade_tool.instruments import AssetClass, Instrument, instrument_from_canonical_id
from trade_tool.market_data.provider import AuthenticationError
from trade_tool.panel import telegram
from trade_tool.panel.market_state import MarketState, closes_state, market_state
from trade_tool.panel.portfolio import calculate_portfolio
from trade_tool.panel.positions import Position, PositionFile, PositionFileError, _replace
from trade_tool.panel.prices import (
    BITCOIN, ISTANBUL, SPY, alpaca_keys, closed_candles, evds_key, is_too_old, market_service,
)
from trade_tool.panel.settings import WATCHLIST_PATH
from trade_tool.panel.turkey import ASKED_BACK, turkey
from trade_tool.panel.words import (
    AFTER_MONTH, BIST_NAME, BITCOIN_NAME, MOVEMENT, SIDES, SPY_NAME, day_in_words,
    direction_in_words, last_day_in_words, percent, rounded,
)
from trade_tool.watchlists import WatchlistStore, WatchlistStoreError

_LOG = logging.getLogger(__name__)

CHAT_PATH = Path("storage") / "panel" / "message.json"
_VERSION = 1
_COMMAND = "python -m trade_tool.panel.message"
_SIDES = {**SIDES, None: "yönü belli olmayan"}
_CONNECTED = "Bağlandı. Günlük mesajın buraya gelecek."
_NOBODY = "Botuna henüz yazmamışsın. Telegram'da botunu aç, Başlat'a bas ve yine dene."
_SEVERAL = "Botuna birden fazla kişi yazmış, kime göndereceğimi bilemedim."
_FURTHER_TRIES = 3
_WAIT_SECONDS = 10 * 60
_AGAIN = "10 dakika sonra yine deneyeceğim."


class _Stopped(Exception):
    """Why the command stops, in a sentence for the reader."""


class _Text(str):
    """The text of a message. ``out_of_reach`` names the markets of every message that have no
    price for a reason that may pass."""

    out_of_reach: tuple[str, ...] = ()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=_COMMAND, description="Print the daily message of the panel, or send it.",
    )
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--send", action="store_true", help="send it to the stored chat")
    what.add_argument("--connect", action="store_true",
                      help="store the chat that has written to the bot")
    chosen = parser.parse_args(argv)
    try:
        if chosen.connect:
            _connect(os.environ)
        elif chosen.send:
            _send(os.environ)
        else:
            _say(write_message(os.environ, now=_now()), sys.stdout)
    except (_Stopped, telegram.TelegramError) as reason:
        _say(str(reason), sys.stderr)
        return 1
    except Exception as error:  # a sentence also for what nobody foresaw
        _say(f"Olmadı: beklenmeyen bir hata ({type(error).__name__}).", sys.stderr)
        return 1
    return 0


def write_message(environ: Mapping[str, str], *, now: datetime) -> _Text:
    """The message at *now*, from the files of the panel and from its sources."""
    today = now.astimezone(ISTANBUL).date()
    yesterday = today - timedelta(days=1)
    entries = _listed()
    positions = _positions()
    opened = [each for each in positions or [] if each.sold_day is None]
    own = [*(entries or []), *(instrument_from_canonical_id(each.instrument) for each in opened)]
    fixed = [(instrument_from_canonical_id(BITCOIN), BITCOIN_NAME)]
    if alpaca_keys(environ):
        fixed.append((instrument_from_canonical_id(SPY), SPY_NAME))
    failed: set[str] = set()  # for a reason that may pass: IDs of instruments, and BIST_NAME
    found = _ask([*(instrument for instrument, _ in fixed), *own], environ, now, failed)
    bist, rate = _turkey(environ, positions or [], now, failed)

    priced = [(name, found[instrument.canonical_id][0])
              for instrument, name in fixed if found[instrument.canonical_id]]
    if bist:
        priced.append((BIST_NAME, bist))
    markets = [_market_line(name, state, yesterday) for name, state in priced]
    market_names = {instrument.canonical_id: name for instrument, name in fixed}
    priced += [(market_names.get(each.canonical_id, each.symbol), found[each.canonical_id][0])
               for each in own if found.get(each.canonical_id)]
    turned = _names(_turn(name, state, yesterday) for name, state in priced if state.turned)

    missing = [name for instrument, name in fixed if not found[instrument.canonical_id]]
    if evds_key(environ) and not bist:
        missing.append(BIST_NAME)
    missing += [each.symbol for each in own
                if each.venue != "XIST" and each.canonical_id not in market_names
                and not found[each.canonical_id]]
    notes = []
    bist_stocks = [each.symbol for each in own if each.venue == "XIST"]
    if bist_stocks:
        notes.append(f"Borsa İstanbul hisseleri bu mesajda yok: {_names(bist_stocks)}")
    if missing:
        notes.append(f"Fiyatı şu an alınamayan: {_names(missing)}")

    blocks = [
        [f"Panel, {day_in_words(today)} (son kapanışlara göre)"],
        [f"Yön değişti: {turned}"] if turned else [],
        markets,
        ["Listen okunamadı."] if entries is None else _list_lines(entries, found),
        ["Karnen okunamadı."] if positions is None else _purchase_lines(opened, found, rate),
        notes,
        ["Yatırım tavsiyesi değildir."],
    ]
    text = _Text("\n\n".join("\n".join(block) for block in blocks if block))
    out_of_reach = [name for instrument, name in fixed if instrument.canonical_id in failed]
    if BIST_NAME in failed:
        out_of_reach.append(BIST_NAME)
    text.out_of_reach = tuple(out_of_reach)
    return text


def _listed() -> list[Instrument] | None:
    """The entries of the list; ``None`` when the file cannot be read."""
    try:
        entries = WatchlistStore(str(WATCHLIST_PATH)).load()
        return [instrument_from_canonical_id(entry) for entry in entries]
    except (WatchlistStoreError, ValueError):
        return None


def _positions() -> list[Position] | None:
    """The purchases and sales; ``None`` when the file cannot be read."""
    try:
        return PositionFile().load()
    except PositionFileError:
        return None


def _ask(
    instruments: list[Instrument], environ: Mapping[str, str], now: datetime, failed: set[str],
) -> dict[str, tuple[MarketState, pd.Series] | None]:
    """The state and the closes of each instrument by canonical ID, each asked once and for the
    days that the page asks for its list; ``None`` where there is none or the last close is too
    old. Stocks of Borsa Istanbul are not asked about, and US stocks not without keys. The IDs of
    those that failed, but not for a refused key, are added to *failed*."""
    service = market_service(environ, yahoo=False)  # never Yahoo: its terms forbid it
    found = {}
    for instrument in instruments:
        if instrument.venue == "XIST" or instrument.canonical_id in found:
            continue
        found[instrument.canonical_id] = None
        crypto = instrument.asset_class is AssetClass.CRYPTO
        if not (crypto or alpaca_keys(environ)):
            continue
        try:
            candles = closed_candles(service, instrument, now=now)
            state = market_state(candles, year=365 if crypto else 252)
        except Exception as error:  # the message names it among what has no price
            _LOG.warning("No price for %s (%s)", instrument.symbol, type(error).__name__)
            if not isinstance(error, AuthenticationError):
                failed.add(instrument.canonical_id)
            continue
        if not is_too_old(state.day, now):
            found[instrument.canonical_id] = state, candles["close"]
    return found


def _turkey(
    environ: Mapping[str, str], positions: list[Position], now: datetime, failed: set[str],
) -> tuple[MarketState | None, pd.Series | None]:
    """The state of the BIST 100 and the price of one dollar in lira; ``None`` for what cannot
    be had. Without a key nothing is asked. After a failure, but not for a refused key,
    ``BIST_NAME`` is added to *failed*."""
    key = evds_key(environ)
    if key is None:
        return None, None
    today = now.astimezone(ISTANBUL).date()
    first = min([today - ASKED_BACK, *(each.day for each in positions)])
    rate = state = None
    try:
        index, _, rate = turkey(key, first, today)
        state = closes_state(index, year=252)
    except Exception as error:
        _LOG.warning("No figures of the central bank (%s)", type(error).__name__)
        if not isinstance(error, AuthenticationError):
            failed.add(BIST_NAME)
    if state is not None and is_too_old(state.day, now):
        state = None
    return state, rate


def _market_line(name: str, state: MarketState, yesterday: date) -> str:
    """The last day of a market and the three words of the page about it, in one line. A
    last day before *yesterday* is named."""
    last_day = ""
    if state.change_pct is not None:
        on = f"{_on(state.day)} " if state.day < yesterday else ""
        last_day = f"{on}{last_day_in_words(state.change_pct)}. "
    direction = direction_in_words(state.rising)
    movement = "belli değil" if state.volatility is None else MOVEMENT[state.volatility].lower()
    fall = abs(state.fall_pct)
    peak = "zirvede" if rounded(fall, 1) == 0 else f"zirveden {percent(fall)} aşağıda"
    return f"{name}: {last_day}Genel yönü {direction}, hareketi {movement}, {peak}"


def _turn(name: str, state: MarketState, yesterday: date) -> str:
    """A changed direction; a close before *yesterday* says since when."""
    since = "artık" if state.day >= yesterday else f"{_on(state.day)}n beri"
    return f"{name} {since} {_SIDES[state.rising]}"


def _on(day: date) -> str:
    """``31 Aralık'ta``."""
    return f"{day_in_words(day)}'{AFTER_MONTH[day.month - 1]}"


def _list_lines(entries: list[Instrument], found: dict) -> list[str]:
    """The last day of each entry, then the list by direction; all in the order of the list."""
    last_days = []
    for each in entries:
        state = found[each.canonical_id][0] if found.get(each.canonical_id) else None
        if state is not None and state.change_pct is not None:
            sign = "+" if rounded(state.change_pct, 1) > 0 else ""
            last_days.append(f"{each.symbol} {sign}{percent(state.change_pct)}")
    lines = [f"Listende son gün: {', '.join(last_days)}"] if last_days else []
    for rising, side in _SIDES.items():
        names = [each.symbol for each in entries
                 if found.get(each.canonical_id)
                 and found[each.canonical_id][0].rising is rising]
        if names:
            lines.append(f"Listende {side}: {_names(names)}")
    return lines


def _purchase_lines(
    opened: list[Position], found: dict, rate: pd.Series | None,
) -> list[str]:
    """The gain of the open purchases that have a price, and those at their stop."""
    closes = {each.instrument: found[each.instrument][1]
              for each in opened if found.get(each.instrument)}
    result = calculate_portfolio(opened, closes=closes, dollar_in_lira=rate, indexes={})
    figures = [(instrument_from_canonical_id(one.position.instrument).symbol, one)
               for one in result.positions]
    left_out = [symbol for symbol, one in figures if one.value is None]
    stopped = [symbol for symbol, one in figures if one.at_stop]
    totals = result.open_totals
    gains = [f"{money} olarak {percent(gain)}"
             for money, gain in (("TL", totals.gain_pct_try), ("dolar", totals.gain_pct_usd))
             if gain is not None]
    lines = []
    if gains:
        without = f" ({_names(left_out)} hariç)" if left_out else ""
        lines.append(f"Kazancın{without}: {', '.join(gains)}")
    if stopped:
        lines.append(f"Zararı kesme fiyatına inen: {_names(stopped)}")
    return lines


def _names(names: Iterable[str]) -> str:
    """Each name once, in the order in which they come."""
    return ", ".join(dict.fromkeys(names))


# -- the chat and the command ------------------------------------------------------


def load_chat(path: Path = CHAT_PATH) -> int | None:
    """The stored chat, ``None`` without a file; ``ValueError`` when the file cannot be read."""
    try:
        content = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"{path} cannot be read") from error
    if (not isinstance(content, dict) or set(content) != {"version", "chat_id"}
            or content["version"] != _VERSION or type(content["chat_id"]) is not int):
        raise ValueError(f"{path} has another form")
    return content["chat_id"]


def save_chat(chat_id: int, path: Path = CHAT_PATH) -> None:
    """Store the chat; a file that cannot be read stays as it is (``ValueError``)."""
    load_chat(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({"version": _VERSION, "chat_id": chat_id}, indent=2) + "\n"
    _replace(path, content.encode("utf-8"))


def _connect(environ: Mapping[str, str]) -> None:
    token = _token(environ)
    _stored_chat()  # with a file that cannot be read nothing is asked
    chats = telegram.private_chats(token)
    if not chats:
        raise _Stopped(_NOBODY)
    if len(chats) > 1:
        raise _Stopped(f"{', '.join(map(_printable, chats.values()))}\n{_SEVERAL}")
    (chat_id, name), = chats.items()
    try:
        save_chat(chat_id)
    except (OSError, ValueError):
        raise _Stopped("Bağlantı kaydedilemedi.") from None
    telegram.send(token, chat_id, _CONNECTED)
    _say(_printable(name), sys.stdout)


def _send(environ: Mapping[str, str]) -> None:
    token = _token(environ)
    chat_id = _stored_chat()
    if chat_id is None:
        raise _Stopped(f"Henüz bağlanmadın: önce {_COMMAND} --connect çalıştır.")
    for tries_left in reversed(range(_FURTHER_TRIES + 1)):
        # written anew each time: what was out of reach may be there now
        text = write_message(environ, now=_now())
        if tries_left and text.out_of_reach:  # on the last try it goes as it is
            reason = f"Fiyatı alınamadı: {_names(text.out_of_reach)}."
        else:
            try:
                telegram.send(token, chat_id, text)
                return
            except telegram.TemporaryTelegramError as error:
                if not tries_left:
                    raise
                reason = str(error)
        _say(f"{reason} {_AGAIN}", sys.stderr)
        sleep(_WAIT_SECONDS)


def _token(environ: Mapping[str, str]) -> str:
    token = environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise _Stopped("TELEGRAM_BOT_TOKEN ayarlı değil.")
    return token


def _stored_chat() -> int | None:
    try:
        return load_chat()
    except ValueError:
        raise _Stopped(f"{CHAT_PATH.as_posix()} okunamadı, dosyaya dokunmadım.") from None


def _say(text: str, output) -> None:
    """Print *text*: nothing without an output, as with ``pythonw``, and "?" for a letter that
    the output cannot show."""
    if output is None:
        return
    encoding = output.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding), file=output)


def _printable(name: str) -> str:
    """A name that somebody else has chosen, without what a console would act on."""
    return "".join(character for character in name if character.isprintable())


def _now() -> datetime:
    return datetime.now(timezone.utc)


if __name__ == "__main__":
    sys.exit(main())
