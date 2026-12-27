"""Durable record of every call of the AI shadow service that reached a provider.

The file is append-only, one JSON object per line: the record of the call and, for an
accepted answer, its observation. A line holds neither the snapshot and the plan of the
request (the decision audit has them under the same cycle ID, and the fingerprints say
which ones they were) nor the text of an error, a prompt or a key. ``trade_tool.ai.loop``
writes it for ``--ai-mode shadow`` of the command line.
"""

from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import json
import math
import os
from pathlib import Path
from typing import Callable

from trade_tool.ai.schemas import AIObservation, AIUsage
from trade_tool.ai.service import AIAttempt, AICallRecord, AIOutcome, OutcomeStatus
from trade_tool.locking import FileLock


FORMAT_VERSION = 1


class AIAuditError(Exception):
    """The AI audit could not be written or read."""


@dataclass(frozen=True)
class StoredAICall:
    recorded_at: datetime
    record: AICallRecord
    observation: AIObservation | None  # of an accepted answer only
    received_at: datetime | None


def ai_audit_path(ledger_path: str) -> str:
    """Where the audit of a ledger belongs: beside it, or in ``storage/``."""
    return os.path.join(os.path.dirname(ledger_path) or "storage", "ai_audit.jsonl")


def _plain(value: object) -> object:
    """A value of a record as JSON holds it."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if is_dataclass(value):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    return value


def _of(*types: type) -> Callable:
    def read(value):
        if type(value) not in types:
            raise ValueError(f"unexpected value {value!r}")
        return value
    return read


def _optional(read: Callable) -> Callable:
    return lambda value: None if value is None else read(value)


def _object(model: type, readers: dict[str, Callable]) -> Callable:
    """Reader of a JSON object with exactly the keys of *readers*, as a *model*."""
    def read(data):
        if not isinstance(data, dict) or data.keys() != readers.keys():
            raise ValueError(f"{model.__name__} has missing or unexpected keys")
        return model(**{name: reader(data[name]) for name, reader in readers.items()})
    return read


def _time(value) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() != timedelta(0):
        raise ValueError(f"not a UTC time: {value!r}")
    return moment


def _seconds(value) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"not a number of seconds: {value!r}")
    return value


_text = _of(str)
_optional_text = _of(str, type(None))
_usage = _optional(AIUsage.from_dict)

_attempt = _object(AIAttempt, {
    "number": _of(int), "started_at": _time, "latency_seconds": _seconds,
    "status": OutcomeStatus, "error_type": _optional_text, "usage": _usage,
})
_record = _object(AICallRecord, {
    "request_id": _text, "cycle_id": _text, "snapshot_fingerprint": _text,
    "plan_fingerprint": _text, "schema_version": _of(int), "prompt_version": _text,
    "provider_id": _optional_text, "model_id": _optional_text,
    "model_version": _optional_text, "requested_at": _time, "latency_seconds": _seconds,
    "attempts": lambda value: tuple(_attempt(item) for item in _of(list)(value)),
    "status": OutcomeStatus, "usage": _usage,
})
_call = _object(StoredAICall, {
    "recorded_at": _time, "record": _record,
    "observation": _optional(AIObservation.from_dict), "received_at": _optional(_time),
})


def _stored(line: bytes) -> StoredAICall:
    data = json.loads(line.decode("utf-8"))
    version = data.pop("format_version", None) if isinstance(data, dict) else None
    if type(version) is not int or version != FORMAT_VERSION:
        raise ValueError(f"unknown format version {version!r}")
    return _call(data)


class AIAuditStore:
    """Append-only store, safe between processes. Nothing is created before a write."""

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path).resolve()
        self.lock_path = self.path.with_suffix(".lock")

    def append(self, outcome: AIOutcome) -> None:
        """Write the call of *outcome*. A disabled service made none."""
        if outcome.record is None:
            return
        answer = outcome.response  # an accepted one only
        try:
            line = json.dumps({
                "format_version": FORMAT_VERSION,
                "recorded_at": _plain(datetime.now(timezone.utc)),
                "record": _plain(outcome.record),
                "observation": None if answer is None else _plain(answer.observation),
                "received_at": None if answer is None else _plain(answer.received_at),
            }, allow_nan=False).encode("ascii")
            _stored(line)  # a line that load() would refuse is never written
            with FileLock(str(self.lock_path)):  # this also creates a missing folder
                with open(self.path, "a+b") as file:
                    if file.seek(0, os.SEEK_END):
                        file.seek(-1, os.SEEK_END)
                        if file.read(1) != b"\n":  # an earlier process died while writing
                            line = b"\n" + line
                    file.write(line + b"\n")  # "a" writes at the end, wherever it last read
                    file.flush()
                    os.fsync(file.fileno())
        except Exception as exc:
            raise AIAuditError(f"could not write the AI audit {self.path}: {exc}") from exc

    def load(self) -> list[StoredAICall]:
        """Every call, oldest first. A line that cannot be read is refused, not skipped."""
        if not self.path.exists():
            return []
        try:
            with FileLock(str(self.lock_path)), open(self.path, "rb") as file:
                lines = file.readlines()
        except OSError as exc:
            raise AIAuditError(f"could not read the AI audit {self.path}: {exc}") from exc
        calls = []
        for number, line in enumerate(lines, start=1):
            try:
                calls.append(_stored(line))
            except Exception as exc:
                raise AIAuditError(
                    f"line {number} of the AI audit {self.path} cannot be read: {exc}"
                ) from exc
        return calls
