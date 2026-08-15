"""Canonical-ID watchlist persistence.

Phase 2A7B: persistence foundation only.  The store keeps opaque canonical-ID
strings (never ``Instrument`` or ``ProviderInstrument`` snapshots) in its own
versioned JSON file — separate from trade-state persistence.  No provider
calls, no canonical-ID parsing, no catalog cache, no UI, no scanning, and no
trading behavior.

Persistence rules (fail closed):

* Entries are opaque, non-blank strings, preserved in user order.
* ``save`` accepts only explicit ordered ``list``/``tuple`` input; sets,
  dicts, generators, and other unordered or lazy iterables are rejected.
* The file schema is exactly ``{"version": 1, "canonical_ids": [...]}``;
  duplicate JSON object keys are rejected (never last-key-wins parsing).
* Corrupt, invalid-UTF-8, or unsupported files raise and are never
  silently reset.
* Saves are atomic (same-directory temporary file plus ``os.replace``).
* The watchlist is bounded at ``MAX_ENTRIES`` entries.
"""

from __future__ import annotations

import json
import os
import tempfile

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 1
MAX_ENTRIES = 100
DEFAULT_WATCHLIST_PATH = "watchlist.json"

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class WatchlistStoreError(Exception):
    """Base for all watchlist persistence errors."""


class WatchlistCorruptDataError(WatchlistStoreError):
    """Persisted file exists but is malformed or unsupported.

    The store fails closed: it never resets or overwrites corrupt data.
    """


class WatchlistPersistenceError(WatchlistStoreError):
    """Filesystem-level read/write failure."""


class WatchlistValidationError(WatchlistStoreError):
    """Invalid watchlist input: bad ID, duplicate add, absent remove, over-bound."""


class _DuplicateObjectKeyError(ValueError):
    """Internal signal: the JSON decoder saw a duplicate object key.

    Not part of the public error hierarchy; ``load`` translates it into
    ``WatchlistCorruptDataError``.
    """


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_canonical_id(canonical_id: object) -> None:
    """A canonical ID must be a non-empty, non-whitespace-only string.

    Canonical IDs are opaque here — no parsing, no structural checks.
    """
    if not isinstance(canonical_id, str) or not canonical_id.strip():
        raise WatchlistValidationError(
            f"canonical ID must be a non-empty string, got {canonical_id!r}"
        )


def _unique_object_pairs(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    """Build an object dict from JSON ``object_pairs``, rejecting duplicates.

    The default ``json`` decoder silently keeps the last value for a
    duplicated key; the store fails closed instead by raising
    ``_DuplicateObjectKeyError``, which ``load`` translates into
    ``WatchlistCorruptDataError``.
    """
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateObjectKeyError(f"duplicate object key {key!r}")
        result[key] = value
    return result


def _validate_ids(
    canonical_ids: list[str] | tuple[str, ...],
) -> tuple[str, ...]:
    """Validate explicit ordered input and return an immutable tuple copy.

    Only concrete ``list`` and ``tuple`` inputs are accepted; sets, dicts,
    generators, and other unordered or lazy iterables are rejected so the
    persisted order is always the caller's explicit order.
    """
    if isinstance(canonical_ids, (str, bytes)):
        raise WatchlistValidationError(
            "watchlist must be a list or tuple of canonical-ID strings, "
            f"not a single string: {canonical_ids!r}"
        )
    if not isinstance(canonical_ids, (list, tuple)):
        raise WatchlistValidationError(
            "watchlist must be a list or tuple of canonical-ID strings, "
            f"got {type(canonical_ids).__name__}"
        )
    entries = list(canonical_ids)
    for entry in entries:
        _validate_canonical_id(entry)
    if len(entries) > MAX_ENTRIES:
        raise WatchlistValidationError(
            f"watchlist exceeds the maximum of {MAX_ENTRIES} entries "
            f"(got {len(entries)})"
        )
    if len(set(entries)) != len(entries):
        raise WatchlistValidationError(
            "watchlist contains duplicate canonical IDs"
        )
    return tuple(entries)


# ---------------------------------------------------------------------------
# WatchlistStore
# ---------------------------------------------------------------------------


class WatchlistStore:
    """Persistent, bounded, order-preserving store of canonical-ID strings.

    ``load`` never creates the file; a missing file is an empty watchlist.
    ``save`` validates, bounds, and atomically replaces the file.  ``add`` and
    ``remove`` are explicit and reject duplicates/absent IDs respectively.
    Every operation returns an immutable tuple snapshot.
    """

    def __init__(self, path: str = DEFAULT_WATCHLIST_PATH) -> None:
        if not isinstance(path, str) or not path.strip():
            raise ValueError(f"path must be a non-empty string, got {path!r}")
        if os.path.basename(os.path.abspath(path)).lower() == "trades.json":
            raise ValueError(
                "watchlist store must not use 'trades.json': trade state and "
                "watchlist state are separate concerns"
            )
        self._path = path

    # ---- read --------------------------------------------------------------

    def load(self) -> tuple[str, ...]:
        """Load the persisted watchlist as an immutable tuple snapshot.

        A missing file yields an empty watchlist and is never created.
        Corrupt or unsupported content raises ``WatchlistCorruptDataError``
        and leaves the file untouched.
        """
        try:
            with open(self._path, "rb") as fh:
                raw_bytes = fh.read()
        except FileNotFoundError:
            return ()
        except OSError as exc:
            raise WatchlistPersistenceError(
                f"failed to read watchlist file {self._path!r}: {exc}"
            ) from exc
        try:
            raw = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} is not valid UTF-8"
            ) from exc
        try:
            payload = json.loads(raw, object_pairs_hook=_unique_object_pairs)
        except json.JSONDecodeError as exc:
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} is not valid JSON"
            ) from exc
        except _DuplicateObjectKeyError as exc:
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} contains duplicate object "
                f"keys: {exc}"
            ) from exc
        if not isinstance(payload, dict):
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} must contain a JSON object, "
                f"got {type(payload).__name__}"
            )
        if set(payload.keys()) != {"version", "canonical_ids"}:
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} must contain exactly the keys "
                "'version' and 'canonical_ids'"
            )
        version = payload["version"]
        if (isinstance(version, bool) or not isinstance(version, int)
                or version != SCHEMA_VERSION):
            raise WatchlistCorruptDataError(
                f"unsupported watchlist schema version {version!r}; "
                f"expected {SCHEMA_VERSION}"
            )
        if not isinstance(payload["canonical_ids"], list):
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r}: 'canonical_ids' must be a list"
            )
        try:
            return _validate_ids(payload["canonical_ids"])
        except WatchlistValidationError as exc:
            raise WatchlistCorruptDataError(
                f"watchlist file {self._path!r} has invalid entries: {exc}"
            ) from exc

    # ---- write --------------------------------------------------------------

    def save(
        self, canonical_ids: list[str] | tuple[str, ...],
    ) -> tuple[str, ...]:
        """Atomically persist *canonical_ids* in user order.

        Only concrete ``list``/``tuple`` inputs are accepted — sets, dicts,
        generators, and other unordered or lazy iterables are rejected.
        Entries are validated (non-blank strings, no duplicates, at most
        ``MAX_ENTRIES``).  Returns the persisted immutable tuple snapshot.
        """
        entries = _validate_ids(canonical_ids)
        payload = {"version": SCHEMA_VERSION, "canonical_ids": list(entries)}
        self._atomic_write(payload)
        return entries

    def _atomic_write(self, payload: dict) -> None:
        """Write via a same-directory temporary file plus ``os.replace``.

        On failure the original file (if any) is preserved and the owned
        temporary file is removed where possible.
        """
        target = os.path.abspath(self._path)
        directory = os.path.dirname(target)
        try:
            tmp_fd, tmp_path = tempfile.mkstemp(
                dir=directory, prefix=".watchlist-", suffix=".tmp"
            )
        except OSError as exc:
            raise WatchlistPersistenceError(
                f"failed to create temporary file in {directory!r}: {exc}"
            ) from exc
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
        except Exception as exc:
            self._cleanup_temp(tmp_path)
            if isinstance(exc, OSError):
                raise WatchlistPersistenceError(
                    f"failed to write watchlist file {self._path!r}: {exc}"
                ) from exc
            raise

    @staticmethod
    def _cleanup_temp(tmp_path: str) -> None:
        """Best-effort removal of an owned temporary file."""
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    # ---- mutations ------------------------------------------------------------

    def add(self, canonical_id: str) -> tuple[str, ...]:
        """Append one canonical ID.

        Rejects a blank/non-string ID, an already-present ID, or a watchlist
        already at ``MAX_ENTRIES``.  Returns the updated tuple snapshot.
        """
        _validate_canonical_id(canonical_id)
        current = self.load()
        if canonical_id in current:
            raise WatchlistValidationError(
                f"canonical ID already in watchlist: {canonical_id!r}"
            )
        if len(current) >= MAX_ENTRIES:
            raise WatchlistValidationError(
                f"watchlist is full ({MAX_ENTRIES} entries)"
            )
        return self.save((*current, canonical_id))

    def remove(self, canonical_id: str) -> tuple[str, ...]:
        """Remove one canonical ID.

        Rejects a blank/non-string ID or an ID that is not present.
        Returns the updated tuple snapshot.
        """
        _validate_canonical_id(canonical_id)
        current = self.load()
        if canonical_id not in current:
            raise WatchlistValidationError(
                f"canonical ID not in watchlist: {canonical_id!r}"
            )
        remaining = tuple(entry for entry in current if entry != canonical_id)
        return self.save(remaining)
