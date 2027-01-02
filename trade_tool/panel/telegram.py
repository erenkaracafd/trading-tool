"""The two calls of Telegram's Bot API that the daily message needs (M11-7).

The token of the bot is part of the address, so the text of an error of ``requests`` can hold it,
and urllib3 writes it into its log. Every failure is raised here as a ``TelegramError`` with a
plain reason in Turkish, and outside every handler: the error of the request is neither its cause
nor its context.
"""

from __future__ import annotations

import logging
import re

import requests

_ADDRESS = "https://api.telegram.org/bot{}/{}"  # the only address that is called
_TIMEOUT = 10.0
_TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")
# The loggers of urllib3 that write the address or its path: at the level "debug", and when they
# cannot read the headers of an answer.
_LOGGERS = tuple(logging.getLogger(f"urllib3.{name}")
                 for name in ("connection", "connectionpool", "util.retry"))

_NOT_A_TOKEN = "TELEGRAM_BOT_TOKEN bir bot anahtarına benzemiyor."
_NO_CONNECTION = "Telegram'a bağlanılamadı."
_OTHER_FORM = "Telegram anlaşılmayan bir cevap verdi."
_REFUSED = "Telegram bot anahtarını kabul etmedi, TELEGRAM_BOT_TOKEN'ı kontrol et."
_REASONS = {  # by Telegram's error_code; it answers 404 for a token that it does not know
    401: _REFUSED,
    404: _REFUSED,
    403: "Bot sana yazamıyor: Telegram'da botu engellediysen engeli kaldır.",
    429: "Telegram'a çok sık istek gitti. Biraz sonra yine dene.",
}


class TelegramError(Exception):
    """Telegram did not do what was asked. The text is a reason for the reader."""


class TemporaryTelegramError(TelegramError):
    """A failure that may be gone later: no answer, one that is not in Telegram's form, too
    many requests or a fault of Telegram's own."""


def send(token: str, chat_id: int, text: str, *, session=None) -> None:
    """Send *text* as it is, without formatting, to the chat *chat_id*."""
    _call(token, "sendMessage", {"chat_id": chat_id, "text": text}, session)


def private_chats(token: str, *, session=None) -> dict[int, str]:
    """Everybody who wrote to the bot in a private chat: the first name by chat ID. Telegram
    keeps what was written for at most 24 hours."""
    updates = _call(token, "getUpdates", {}, session)
    if not isinstance(updates, list):
        raise TelegramError(_OTHER_FORM)
    try:
        chats = [update["message"]["chat"] for update in updates if "message" in update]
        return {int(chat["id"]): str(chat["first_name"])
                for chat in chats if chat["type"] == "private"}
    except (KeyError, TypeError, ValueError):
        raise TelegramError(_OTHER_FORM) from None


def _call(token: str, method: str, body: dict, session) -> object:
    """The ``result`` of Telegram's answer to *method*."""
    if not _TOKEN.fullmatch(token):
        raise TelegramError(_NOT_A_TOKEN)
    response = _post(_ADDRESS.format(token, method), body,
                     requests if session is None else session)
    if response is None:
        raise TemporaryTelegramError(_NO_CONNECTION)
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if isinstance(answer, dict):
        if answer.get("ok") is True and "result" in answer:
            return answer["result"]
        code = answer.get("error_code")
        if answer.get("ok") is False and type(code) is int:
            kind = TemporaryTelegramError if code == 429 or code >= 500 else TelegramError
            raise kind(_REASONS.get(code, f"Telegram isteği kabul etmedi (hata {code})."))
    raise TemporaryTelegramError(_OTHER_FORM)


def _post(address: str, body: dict, session):
    """The response, or ``None`` without one. No error leaves from here: its text could hold the
    address."""
    before = [log.disabled for log in _LOGGERS]
    for log in _LOGGERS:
        log.disabled = True
    try:
        return session.post(address, json=body, timeout=_TIMEOUT, allow_redirects=False)
    except Exception:  # whatever it is, it may hold the address
        return None
    finally:
        for log, disabled in zip(_LOGGERS, before):
            log.disabled = disabled
