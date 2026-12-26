"""The durable record of AI shadow calls (issue #199). No network, no vendor."""

from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from trade_tool.ai.audit import AIAuditError, AIAuditStore, ai_audit_path
from trade_tool.ai.service import (
    AICallRecord, AIShadowService, OutcomeStatus, ShadowServiceConfig,
)
from trade_tool.locking import FileLock
from tests.test_ai_schemas import NOW, request, response
from tests.test_ai_service import USED, Provider, shadow


ROOT = Path(__file__).resolve().parents[1]

# Another process that writes 50 calls, once the test says so.
_WRITER = """
from dataclasses import replace
import sys
from trade_tool.ai.audit import AIAuditStore
from tests.test_ai_audit import answered

path, name = sys.argv[1:]
outcome = answered()
print("ready", flush=True)
sys.stdin.readline()
for number in range(50):
    record = replace(outcome.record, cycle_id=f"{name}-{number}")
    AIAuditStore(path).append(replace(outcome, record=record))
"""


def call(*steps):
    """One call of the shadow service; a step is (seconds it takes, answer or error)."""
    return shadow(Provider(*steps)).observe(request())


def answered():
    return call((1.0, response()))


def store_in(folder: Path) -> AIAuditStore:
    return AIAuditStore(folder / "ai_audit.jsonl")


def test_every_call_that_reached_a_provider_is_read_back_as_written(tmp_path):
    other = replace(response(), request_id="another")
    outcomes = [
        answered(),  # usage unknown
        call((1.0, replace(response(), usage=USED))),
        call((1.0, RuntimeError()), (2.0, replace(response(), usage=USED))),  # two attempts
        call((1.0, RuntimeError()), (1.0, ConnectionError())),
        call((1.0, other), (1.0, replace(other, usage=USED))),
        call((30.0, response()), (30.0, TimeoutError())),
    ]
    assert {o.status for o in outcomes} == set(OutcomeStatus) - {OutcomeStatus.DISABLED}
    store = store_in(tmp_path / "run")  # the folder does not exist yet
    before = datetime.now(timezone.utc)
    for outcome in outcomes:
        store.append(outcome)

    stored = store.load()

    assert [c.record for c in stored] == [o.record for o in outcomes]
    assert all(type(c.record.status) is OutcomeStatus
               and type(c.record.attempts[0].status) is OutcomeStatus for c in stored)
    answers = [o.response for o in outcomes]
    assert [c.observation for c in stored] == [a and a.observation for a in answers]
    assert [c.received_at for c in stored] == [a and a.received_at for a in answers]
    assert all(before <= c.recorded_at <= datetime.now(timezone.utc) for c in stored)
    with pytest.raises(FrozenInstanceError):
        stored[0].record = None


def test_a_line_holds_no_error_text_and_nothing_of_the_request_but_its_fingerprints(tmp_path):
    store = store_in(tmp_path)
    store.append(call((1.0, RuntimeError("401 for key sk-made-up-123")), (1.0, response())))

    text = store.path.read_text(encoding="ascii")
    line = json.loads(text)

    assert not any(part in text for part in ("sk-made-up-123", "snapshot_json", "plan_json"))
    assert set(line) == {"format_version", "recorded_at", "record", "observation", "received_at"}
    assert line["format_version"] == 1
    assert set(line["record"]) == {f.name for f in fields(AICallRecord)}
    assert set(line["observation"]) == {"status", "summary", "reason_codes"}


def test_a_disabled_service_leaves_nothing_behind(tmp_path):
    store = store_in(tmp_path / "state")

    store.append(AIShadowService(ShadowServiceConfig()).observe(request()))

    assert store.load() == []
    assert list(tmp_path.iterdir()) == []


def test_two_processes_wait_for_the_lock_and_lose_no_line(tmp_path):
    path = tmp_path / "ai_audit.jsonl"
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(path), name], cwd=tmp_path, env=env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        for name in "ab"
    ]
    assert [w.stdout.readline() for w in writers] == ["ready\n", "ready\n"]
    with FileLock(str(tmp_path / "ai_audit.lock")):  # both have to wait for this lock
        for writer in writers:
            writer.stdin.write("go\n")
            writer.stdin.flush()
        time.sleep(0.5)
        assert not path.exists()

    for writer in writers:
        _, errors = writer.communicate(timeout=120)
        assert writer.returncode == 0, errors

    cycles = [c.record.cycle_id for c in AIAuditStore(path).load()]
    assert sorted(cycles) == sorted(f"{name}-{number}" for name in "ab" for number in range(50))


def test_a_line_is_on_the_disk_before_the_call_returns(tmp_path, monkeypatch):
    store = store_in(tmp_path)
    synced = []
    fsync = os.fsync

    def look_and_sync(descriptor):
        synced.append(store.path.read_bytes())  # what the file holds at this moment
        fsync(descriptor)

    monkeypatch.setattr(os, "fsync", look_and_sync)

    store.append(answered())

    assert synced == [store.path.read_bytes()] and synced[0]


def test_a_reader_waits_for_a_writer(tmp_path):
    store = store_in(tmp_path)
    store.append(answered())
    done = threading.Event()

    def read():
        store.load()
        done.set()

    reader = threading.Thread(target=read)
    with FileLock(str(tmp_path / "ai_audit.lock")):
        reader.start()
        assert not done.wait(0.5)
    reader.join(timeout=30)
    assert done.is_set()


def test_a_torn_line_is_named_and_the_lines_after_it_are_whole(tmp_path):
    store = store_in(tmp_path)
    store.append(answered())
    with open(store.path, "ab") as file:
        file.write(b'{"format_version": 1, "recor')  # a process died while writing
    store.append(answered())
    store.append(answered())

    with pytest.raises(AIAuditError, match=r"line 2 of .*ai_audit\.jsonl"):
        store.load()

    first, _, *rest = store.path.read_bytes().split(b"\n")
    store.path.write_bytes(b"\n".join([first, *rest]))  # without the torn line
    assert [c.record for c in store.load()] == [answered().record] * 3


def _edited(change):
    def bad(good: bytes) -> bytes:
        line = json.loads(good)
        change(line)
        return json.dumps(line).encode() + b"\n"
    return bad


BAD_LINES = {
    "blank": lambda good: b"\n",
    "not utf-8": lambda good: b"\xff\n",
    "unknown version": _edited(lambda line: line.update(format_version=2)),
    "version not a number": _edited(lambda line: line.update(format_version=True)),
    "unknown key": _edited(lambda line: line.update(note="")),
    "missing key": _edited(lambda line: line["record"].pop("usage")),
    "wrong type": _edited(lambda line: line["record"].update(request_id=1)),
    "unknown status": _edited(lambda line: line["record"].update(status="DONE")),
    "not a finite number": _edited(
        lambda line: line["record"]["attempts"][0].update(latency_seconds=float("nan"))),
    "time without zone": _edited(
        lambda line: line["record"].update(requested_at="2026-09-28T12:00:00")),
    "attempts not a list": _edited(lambda line: line["record"].update(attempts={})),
}


@pytest.mark.parametrize("bad", BAD_LINES.values(), ids=BAD_LINES)
def test_a_line_that_cannot_be_read_is_refused_with_its_number(tmp_path, bad):
    store = store_in(tmp_path)
    store.append(answered())
    good = store.path.read_bytes()
    store.path.write_bytes(good + bad(good))

    with pytest.raises(AIAuditError, match="line 2 of"):
        store.load()


def test_a_write_or_read_that_fails_raises_the_audit_error(tmp_path):
    store = store_in(tmp_path)
    store.path.mkdir()  # a folder where the file should be
    outcome = answered()

    with pytest.raises(AIAuditError, match="ai_audit.jsonl"):
        store.append(outcome)
    with pytest.raises(AIAuditError, match="ai_audit.jsonl"):
        store.load()

    assert outcome == answered()  # the outcome is as it was


@pytest.mark.parametrize("change", [
    {"latency_seconds": float("nan")},
    {"requested_at": NOW.replace(tzinfo=None)},
], ids=["not a finite number", "time without zone"])
def test_a_record_that_could_not_be_read_back_is_not_written(tmp_path, change):
    outcome = answered()
    outcome = replace(outcome, record=replace(outcome.record, **change))

    with pytest.raises(AIAuditError):
        store_in(tmp_path).append(outcome)

    assert list(tmp_path.iterdir()) == []


def test_the_audit_lies_beside_the_ledger_or_in_storage():
    beside = ai_audit_path(os.path.join("run", "trades.json"))
    assert beside == os.path.join("run", "ai_audit.jsonl")
    assert ai_audit_path("trades.json") == os.path.join("storage", "ai_audit.jsonl")
