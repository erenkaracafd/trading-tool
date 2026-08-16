"""Bounded unattended /work-issue queue orchestrator.

Selects exactly one GitHub issue labelled `automation-ready`, runs the
repository's `/work-issue` skill through `claude -p`, independently validates
the resulting branch and draft PR, optionally requests a SHA-bound
project-manager review (OpenAI Responses API), and either stops at
READY_FOR_HUMAN or merges behind explicit policy gates.

Automation V2.2 envelope:
- Pro-only model pin: every `claude -p` invocation passes
  ``--model <primary_model>`` and a dedicated child environment that overrides
  every model-selection variable (no fallback model). The terminal result's
  model-usage evidence is required and fail-closed: any used model containing
  the forbidden substring (case-insensitive) blocks; missing/malformed
  evidence blocks too. The exact installed Claude Code result schema carries
  ``modelUsage``, so evidence is available and mandatory.
- Optional estimated-USD caps: ``max_budget_usd`` / ``total_run_budget_usd``
  may be null or omitted, meaning "unlimited by the orchestrator". With no
  effective per-call cap, ``--max-budget-usd`` is NOT passed to Claude; with
  a total-run cap each call may be clamped to the remaining total and pass
  ``--max-budget-usd <remaining>``. Claude's reported ``total_cost_usd`` is
  still parsed, validated (malformed/non-finite/negative is fail-closed),
  persisted, logged, and reported as telemetry — the automation's
  enforcement/accounting signal, not provider invoice certainty. A supplied
  cap must be positive and finite; when both are supplied the per-call cap
  must not exceed the total-run cap.
- Stale-queue race protection: an in-memory set of issue numbers merged during
  the current run is never selected again, and the selected issue's exact
  state is re-fetched (repo-anchored ``gh issue view <n> --json state,labels``)
  immediately before invoking Claude. An issue that is no longer OPEN or no
  longer carries the queue label is skipped WITHOUT BLOCKED and the next
  eligible issue is selected (lowest-numbered first); a malformed or
  ambiguous direct response blocks.
- Claude Code background agents: the dedicated child environment sets
  ``CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`` so print-mode background
  subagents are not terminated by the default 600s wait ceiling;
  ``claude_timeout_seconds`` remains the authoritative hard wall-clock bound.
- Terminal reports: every terminal outcome (MERGED, READY_FOR_HUMAN, BLOCKED,
  and clean no-work completion where state exists) writes a fresh, uniquely
  named, redacted ``report-*.md``; a prior report is never overwritten or
  misidentified, and a report-write failure is logged without hiding the
  original block reason.
- Optional delayed Windows shutdown is decided by ``start.ps1`` after the
  orchestrator exits (exit 0 or 2 may schedule; 130 and 1 never do); the pure
  ``shutdown_plan`` helper mirrors that rule for offline testing.

Design contract:
- Standard library only. No trading-runtime imports; `tools/automation` is
  fully independent of `trade_tool`.
- Every external process goes through small injectable adapters
  (`SubprocessRunner`, `GitAdapter`, `GhAdapter`, `FsAdapter`); tests use
  fakes and make zero network / subprocess / gh / claude / openai calls.
- All subprocesses use argument arrays; `shell=True` is never used, and
  untrusted issue titles/bodies are never interpolated into a shell string.
- Every log/state write is passed through `redact()` so token-like values
  are never stored.
- The run state machine is fail-closed: any unexpected situation leads to
  the terminal BLOCKED state and manual inspection; nothing is ever guessed.
- Never stash, reset, clean, overwrite, or force-push.
"""

from __future__ import annotations

import argparse
import enum
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, NoReturn, Optional, Sequence, Tuple

try:
    from tools.automation import reviewer as _reviewer  # package import
except ImportError:  # pragma: no cover - plain-script execution path
    import reviewer as _reviewer  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Errors (all fail closed)
# ---------------------------------------------------------------------------

class AutomationError(Exception):
    """Base class for automation failures."""


class ConfigError(AutomationError):
    """Invalid or missing policy configuration."""


class LockError(AutomationError):
    """The single-worker lock directory is already held."""


class StateError(AutomationError):
    """Durable state is missing, malformed, or ambiguous."""


class StartupError(AutomationError):
    """Environment checks failed before any work could start."""


class SelectionError(AutomationError):
    """The queued-issue query returned malformed or unusable data."""


class MalformedError(AutomationError):
    """A git/gh response could not be parsed deterministically."""


class CommandError(AutomationError):
    """A subprocess could not be started."""


class CommandTimeoutError(AutomationError):
    """A subprocess exceeded its timeout."""


class StateTransitionError(AutomationError):
    """An illegal state-machine transition was attempted."""


class RunBlocked(Exception):
    """The run reached the fail-closed terminal BLOCKED state."""


class StopRun(Exception):
    """The run stopped cleanly (terminal state resume, nothing to do)."""


# ---------------------------------------------------------------------------
# Run state machine (pure, fail-closed)
# ---------------------------------------------------------------------------

class RunState(enum.Enum):
    IDLE = "idle"
    STARTING = "starting"
    SELECTING = "selecting"
    SYNCING = "syncing"
    INVOKING_CLAUDE = "invoking_claude"
    VALIDATING = "validating"
    REVIEWING = "reviewing"
    CORRECTING = "correcting"
    MERGE_GATING = "merge_gating"
    READY_FOR_HUMAN = "ready_for_human"
    MERGED = "merged"
    PAUSED = "paused"
    BLOCKED = "blocked"


TERMINAL_STATES = frozenset({RunState.READY_FOR_HUMAN, RunState.MERGED, RunState.BLOCKED})

# Pre-issue stages that carry no issue identity: resuming from one of these
# is unambiguous.
RESUMABLE_PRE_ISSUE = frozenset({RunState.IDLE, RunState.STARTING, RunState.SELECTING, RunState.PAUSED})

TRANSITIONS: Dict[RunState, frozenset] = {
    RunState.IDLE: frozenset({RunState.STARTING, RunState.SELECTING, RunState.PAUSED, RunState.BLOCKED}),
    RunState.STARTING: frozenset({RunState.SELECTING, RunState.BLOCKED}),
    RunState.SELECTING: frozenset({RunState.SYNCING, RunState.IDLE, RunState.PAUSED, RunState.BLOCKED}),
    RunState.PAUSED: frozenset({RunState.IDLE, RunState.BLOCKED}),
    RunState.SYNCING: frozenset({RunState.INVOKING_CLAUDE, RunState.BLOCKED}),
    RunState.INVOKING_CLAUDE: frozenset({RunState.VALIDATING, RunState.BLOCKED}),
    RunState.VALIDATING: frozenset({RunState.REVIEWING, RunState.BLOCKED}),
    RunState.REVIEWING: frozenset({RunState.CORRECTING, RunState.MERGE_GATING, RunState.BLOCKED}),
    RunState.CORRECTING: frozenset({RunState.INVOKING_CLAUDE, RunState.BLOCKED}),
    RunState.MERGE_GATING: frozenset({RunState.READY_FOR_HUMAN, RunState.MERGED, RunState.BLOCKED}),
    RunState.READY_FOR_HUMAN: frozenset(),
    RunState.MERGED: frozenset({RunState.SELECTING, RunState.BLOCKED}),
    RunState.BLOCKED: frozenset(),
}


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Policy:
    repo_root_hint: str
    queue_label: str
    pause_label: str
    permission_mode: str
    claude_timeout_seconds: int
    max_turns: int
    max_corrections: int
    auto_merge: bool
    max_issues_per_run: int
    stop_when_queue_empty: bool
    claude_heartbeat_seconds: int
    idle_sleep_seconds: int
    python_executable: str
    protected_paths: Tuple[str, ...]
    protected_trades_hash: str
    primary_model: str
    auxiliary_model: str
    forbidden_model_substring: str
    max_budget_usd: Optional[float]
    total_run_budget_usd: Optional[float]
    reviewer_model: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Any) -> "Policy":
        if not isinstance(data, dict):
            raise ConfigError("policy must be a JSON object")

        def check(value: Any, typ: Any) -> bool:
            if isinstance(typ, tuple):
                return any(
                    isinstance(value, t) and not (t is int and isinstance(value, bool))
                    for t in typ
                )
            return isinstance(value, typ) and not (typ is int and isinstance(value, bool))

        required = {
            "repo_root_hint": str,
            "queue_label": str,
            "pause_label": str,
            "permission_mode": str,
            "claude_timeout_seconds": int,
            "max_turns": int,
            "max_corrections": int,
            "auto_merge": bool,
            "max_issues_per_run": int,
            "stop_when_queue_empty": bool,
            "claude_heartbeat_seconds": int,
            "idle_sleep_seconds": int,
            "python_executable": str,
            "protected_paths": list,
            "protected_trades_hash": str,
            "primary_model": str,
            "auxiliary_model": str,
            "forbidden_model_substring": str,
        }
        for key, typ in required.items():
            if key not in data:
                raise ConfigError(f"policy key missing: {key!r}")
            if not check(data[key], typ):
                raise ConfigError(
                    f"policy key {key!r} has wrong type: {type(data[key]).__name__}"
                )
        trades_hash = data["protected_trades_hash"]
        if not re.fullmatch(r"[0-9a-fA-F]{64}", trades_hash):
            raise ConfigError("policy protected_trades_hash must be a 64-char hex SHA-256")
        if (
            data["claude_timeout_seconds"] <= 0
            or data["claude_heartbeat_seconds"] <= 0
            or data["idle_sleep_seconds"] <= 0
        ):
            raise ConfigError(
                "policy claude_timeout_seconds/claude_heartbeat_seconds/"
                "idle_sleep_seconds must be positive"
            )
        if data["max_turns"] < 1 or data["max_corrections"] < 0:
            raise ConfigError("policy requires max_turns >= 1 and max_corrections >= 0")
        if data["max_issues_per_run"] < 1:
            raise ConfigError("policy max_issues_per_run must be >= 1")
        for path in data["protected_paths"]:
            if not isinstance(path, str):
                raise ConfigError("policy protected_paths must be a list of strings")
        if "budget_ceiling" in data:
            raise ConfigError(
                "policy key 'budget_ceiling' is obsolete; use 'max_budget_usd'"
            )
        optional = {"reviewer_model": str}
        for key, typ in optional.items():
            if key in data and data[key] is not None:
                value = data[key]
                if not isinstance(value, typ) or isinstance(value, bool):
                    raise ConfigError(
                        f"policy key {key!r} has wrong type: {type(value).__name__}"
                    )
        # Pro-only model pin: primary/auxiliary models must be non-empty and
        # must never contain the forbidden substring (case-insensitive).
        primary = data["primary_model"]
        auxiliary = data["auxiliary_model"]
        forbidden = data["forbidden_model_substring"]
        if not primary.strip():
            raise ConfigError("policy primary_model must be a non-empty string")
        if not auxiliary.strip():
            raise ConfigError("policy auxiliary_model must be a non-empty string")
        if not forbidden.strip():
            raise ConfigError(
                "policy forbidden_model_substring must be a non-empty string"
            )
        if forbidden.lower() in primary.lower():
            raise ConfigError(
                "policy primary_model must not contain the forbidden model substring"
            )
        if forbidden.lower() in auxiliary.lower():
            raise ConfigError(
                "policy auxiliary_model must not contain the forbidden model substring"
            )
        # Optional estimated-USD caps (V2.2): null/omitted means "unlimited by
        # the orchestrator". A supplied cap must be a positive finite number
        # and, when both caps are supplied, the per-call cap must not exceed
        # the total-run cap.
        budget = data.get("max_budget_usd")
        total_run = data.get("total_run_budget_usd")
        for key, value in (("max_budget_usd", budget), ("total_run_budget_usd", total_run)):
            if value is None:
                continue
            if isinstance(value, bool):
                raise ConfigError(
                    f"policy key {key!r} has wrong type: {type(value).__name__}"
                )
            if (
                not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or value <= 0
            ):
                raise ConfigError(
                    f"policy {key} must be a finite number > 0 or null (unlimited)"
                )
        if budget is not None and total_run is not None and budget > total_run:
            raise ConfigError(
                "policy max_budget_usd must not exceed total_run_budget_usd"
            )
        return cls(
            repo_root_hint=data["repo_root_hint"],
            queue_label=data["queue_label"],
            pause_label=data["pause_label"],
            permission_mode=data["permission_mode"],
            claude_timeout_seconds=data["claude_timeout_seconds"],
            max_turns=data["max_turns"],
            max_corrections=data["max_corrections"],
            auto_merge=data["auto_merge"],
            max_issues_per_run=data["max_issues_per_run"],
            stop_when_queue_empty=data["stop_when_queue_empty"],
            claude_heartbeat_seconds=data["claude_heartbeat_seconds"],
            idle_sleep_seconds=data["idle_sleep_seconds"],
            python_executable=data["python_executable"],
            protected_paths=tuple(data["protected_paths"]),
            protected_trades_hash=trades_hash,
            primary_model=primary,
            auxiliary_model=auxiliary,
            forbidden_model_substring=forbidden,
            max_budget_usd=budget,
            total_run_budget_usd=total_run,
            reviewer_model=data.get("reviewer_model"),
        )


POLICY_PATH = Path(__file__).resolve().parent / "policy.json"


def load_policy(path: Optional[Path] = None) -> Policy:
    """Load and validate the policy file (path resolved relative to this module).

    Missing or malformed policy raises a typed ConfigError (fail closed).
    """
    policy_file = Path(path) if path is not None else POLICY_PATH
    try:
        text = policy_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read policy file {policy_file}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"malformed policy JSON in {policy_file}: {exc}") from exc
    return Policy.from_dict(data)


# ---------------------------------------------------------------------------
# Adapters (injectable; tests use fakes)
# ---------------------------------------------------------------------------

@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    def ok(self) -> bool:
        return self.returncode == 0


class SubprocessRunner:
    """Runs argument arrays without a shell and owns child-process cleanup."""

    def run(
        self,
        args: Sequence[Any],
        cwd: Optional[Any] = None,
        timeout: Optional[float] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> CommandResult:
        try:
            proc = subprocess.run(
                [str(a) for a in args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(cwd) if cwd is not None else None,
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandTimeoutError(
                f"command timed out after {timeout}s: {args[0]}"
            ) from exc
        except OSError as exc:
            raise CommandError(f"cannot run {args[0]!r}: {exc}") from exc
        return CommandResult(proc.returncode, proc.stdout, proc.stderr)

    def run_with_heartbeat(
        self,
        args: Sequence[Any],
        cwd: Optional[Any] = None,
        timeout: Optional[float] = None,
        *,
        heartbeat_seconds: float,
        heartbeat: Callable[[float], None],
        env: Optional[Dict[str, str]] = None,
    ) -> CommandResult:
        """Run a long command, emitting heartbeats and killing it on interrupt.

        ``communicate`` drains both pipes, so a verbose Claude process cannot
        deadlock on a full stdout/stderr buffer.  A new process group makes the
        child independently terminable when the foreground PowerShell receives
        Ctrl+C. ``env`` (when given) is passed straight to ``subprocess.Popen``
        as the child's environment.
        """
        argv = [str(a) for a in args]
        popen_kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            popen_kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(cwd) if cwd is not None else None,
                env=env,
                **popen_kwargs,
            )
        except OSError as exc:
            raise CommandError(f"cannot run {args[0]!r}: {exc}") from exc

        started = time.monotonic()
        deadline = started + timeout if timeout is not None else None
        try:
            while True:
                elapsed = time.monotonic() - started
                if deadline is not None and time.monotonic() >= deadline:
                    self._terminate_process(proc)
                    raise CommandTimeoutError(
                        f"command timed out after {timeout}s: {args[0]}"
                    )
                wait_for = heartbeat_seconds
                if deadline is not None:
                    wait_for = min(wait_for, max(0.01, deadline - time.monotonic()))
                try:
                    stdout, stderr = proc.communicate(timeout=wait_for)
                except subprocess.TimeoutExpired:
                    heartbeat(time.monotonic() - started)
                    continue
                return CommandResult(proc.returncode, stdout or "", stderr or "")
        except KeyboardInterrupt:
            self._terminate_process(proc)
            raise

    @staticmethod
    def _terminate_process(proc: Any) -> None:
        """Best-effort graceful termination followed by a bounded kill."""
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
            return
        except (subprocess.TimeoutExpired, OSError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass


class GitAdapter:
    """Thin wrapper building `git` argument arrays for the shared runner."""

    def __init__(self, runner: SubprocessRunner, cwd: Path):
        self._runner = runner
        self._cwd = str(cwd)

    def run(self, *args: Any, timeout: Optional[float] = None) -> CommandResult:
        return self._runner.run(["git", *args], cwd=self._cwd, timeout=timeout)


class GhAdapter:
    """Thin wrapper building `gh` argument arrays anchored to a repository.

    Every call runs with cwd == repo root. Once the repository slug is known,
    commands that support it get ``--repo <slug>`` APPENDED at the end of the
    argv (``gh <command> ... --repo owner/repo``), which is the form the real
    gh CLI accepts. ``gh auth`` and ``gh api`` are exempt and never carry
    ``--repo``: ``auth`` targets the current login and ``api`` calls use a
    concrete ``repos/<owner>/<repo>/...`` endpoint built from the validated
    slug (no ``:owner/:repo`` placeholders). The bootstrap call that resolves
    the slug (``gh repo view --json nameWithOwner``) is likewise unanchored.
    """

    # gh subcommands that reject (or do not need) the --repo flag.
    _NO_REPO_COMMANDS = frozenset({"auth", "api"})

    def __init__(
        self,
        runner: SubprocessRunner,
        repo_root: Optional[Path] = None,
        repo_slug: Optional[str] = None,
    ):
        self._runner = runner
        self._repo_root = str(repo_root) if repo_root is not None else None
        self.repo_slug = repo_slug

    def run(self, *args: Any, timeout: Optional[float] = None) -> CommandResult:
        argv = ["gh"] + [str(a) for a in args]
        if (
            self.repo_slug
            and args
            and args[0] not in self._NO_REPO_COMMANDS
        ):
            argv += ["--repo", self.repo_slug]
        return self._runner.run(argv, cwd=self._repo_root, timeout=timeout)


class FsAdapter:
    """File IO: exclusive lock dir, atomic writes, JSON state, SHA-256."""

    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / "run.lock"

    def ensure_dirs(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def acquire_lock(self) -> None:
        """Create the lock directory exclusively; fail closed if it exists."""
        try:
            os.mkdir(self.lock_path)
        except FileExistsError as exc:
            raise LockError(
                f"lock directory exists ({self.lock_path}): another automation run "
                "is in progress, or a stale lock needs manual cleanup"
            ) from exc

    def release_lock(self) -> None:
        try:
            os.rmdir(self.lock_path)
        except OSError:
            # A stale lock fail-closes the NEXT run; never guess here.
            pass

    def exists(self, path: Any) -> bool:
        return Path(path).exists()

    def read_text(self, path: Any) -> str:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError:
            return ""

    def read_json(self, path: Any) -> Optional[dict]:
        p = Path(path)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StateError(f"cannot read state file {p}: {exc}") from exc
        if not isinstance(data, dict):
            raise StateError(f"state file {p} is not a JSON object")
        return data

    def atomic_write_text(self, path: Any, text: str) -> None:
        """Write via a temp file in the same directory + os.replace.

        A crash mid-write leaves the previous file intact.
        """
        p = Path(path)
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, p)

    def sha256_file(self, path: Any) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()


# ---------------------------------------------------------------------------
# Domain data
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str
    labels: Tuple[str, ...] = ()


@dataclass(frozen=True)
class PRData:
    number: int
    title: str
    body: str
    state: str
    is_draft: bool
    head_ref_name: str
    head_sha: str
    url: str
    files: Tuple[str, ...]


@dataclass(frozen=True)
class ValidationResult:
    branch: str
    head_sha: str
    pr: PRData
    diff: str
    evidence: List[dict]
    trading_reviewer_verdict: str


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

_VERDICT_TOKEN_RE = re.compile(
    r"\b(APPROVE|CHANGES_REQUESTED|BLOCKED)\b", re.IGNORECASE
)
_NEGATED_APPROVE_RE = re.compile(
    r"\b(?:not|no|never|without)\s+(?:an?\s+)?(?:reviewer\s+)?approv(?:e|al)\b",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _label_names(labels: Any) -> List[str]:
    """Normalize `gh --json labels` values (objects with `name`, or strings)."""
    if not isinstance(labels, list):
        return []
    names: List[str] = []
    for label in labels:
        if isinstance(label, str):
            names.append(label)
        elif isinstance(label, dict) and isinstance(label.get("name"), str):
            names.append(label["name"])
    return names


def _closes_match(body: str, issue_number: int) -> bool:
    return re.search(rf"(?i)\bcloses\s+#{issue_number}\b", body) is not None


def _trading_reviewer_verdict(body: str) -> Optional[str]:
    """Extract one unambiguous built-in trading-reviewer verdict.

    Accepts both the canonical ``verdict: APPROVE`` form and the wording the
    real `/work-issue` run used in PR #15 (``Independent trading-reviewer:
    APPROVE (...)``).  Negative, conflicting, or merely conversational uses
    of "approve" never count as approval.
    """
    found: List[str] = []
    for raw in body.splitlines():
        line = re.sub(r"^[\s>#*+\-`_]+", "", raw).strip().replace("`", "")
        lowered = line.lower()
        canonical = re.match(
            r"^(?:reviewer\s+)?verdict\s*[:\-]\s*(.*)$", line, re.IGNORECASE
        )
        trading = "trading-reviewer" in lowered and ":" in line
        if not canonical and not trading:
            continue
        value = canonical.group(1) if canonical else line.split(":", 1)[1]
        if _NEGATED_APPROVE_RE.search(value):
            return None
        tokens = {match.upper() for match in _VERDICT_TOKEN_RE.findall(value)}
        if len(tokens) != 1:
            return None
        found.append(next(iter(tokens)))
    if not found or len(set(found)) != 1:
        return None
    return found[0]


def _tail(text: str, limit: int = 2000) -> str:
    clean = text.strip()
    return clean if len(clean) <= limit else clean[-limit:]


@dataclass
class ClaudeStreamResult:
    ok: bool
    reason: str
    session_id: Optional[str] = None
    total_cost_usd: Optional[float] = None
    num_turns: Optional[int] = None
    cost_malformed: bool = False


def _parse_claude_stream(stdout: str) -> ClaudeStreamResult:
    """Strictly parse `claude --output-format stream-json` output.

    Rules (fail closed on any violation):
    - every non-empty output line must parse as JSON (object);
    - at least one ``type == "result"`` event must exist;
    - no result event may report ``is_error`` truthy;
    - the LAST result event must be successful (``is_error`` falsy and
      ``subtype == "success"``); unknown extra fields are ignored, error
      semantics are not;
    - ``session_id`` / ``total_cost_usd`` / ``num_turns`` are captured from
      the successful result event when present.
    - a PRESENT ``total_cost_usd`` that is non-numeric, non-finite, or
      negative marks ``cost_malformed`` (fail closed); an absent cost is
      simply ``None`` (logged as unknown, never a block by itself).
    """
    session_id: Optional[str] = None
    last_result: Optional[dict] = None
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            return ClaudeStreamResult(ok=False, reason="non-JSON line in claude output")
        if not isinstance(obj, dict):
            return ClaudeStreamResult(
                ok=False, reason="non-object JSON line in claude output"
            )
        if obj.get("type") == "result":
            last_result = obj
            if obj.get("is_error"):
                return ClaudeStreamResult(
                    ok=False, reason="claude result event reported an error"
                )
        sid = obj.get("session_id")
        if session_id is None and isinstance(sid, str) and sid:
            session_id = sid
    if last_result is None:
        return ClaudeStreamResult(
            ok=False, reason="no result event in claude output (missing or truncated)"
        )
    if last_result.get("subtype") != "success":
        return ClaudeStreamResult(
            ok=False,
            reason=f"claude result event not successful (subtype={last_result.get('subtype')!r})",
        )
    total = last_result.get("total_cost_usd")
    turns = last_result.get("num_turns")
    if "total_cost_usd" in last_result and (
        not isinstance(total, (int, float))
        or isinstance(total, bool)
        or not math.isfinite(float(total))
        or total < 0
    ):
        cost_malformed = True
        total = None
    else:
        cost_malformed = False
    return ClaudeStreamResult(
        ok=True,
        reason="",
        session_id=session_id,
        total_cost_usd=(
            total
            if isinstance(total, (int, float)) and not isinstance(total, bool)
            else None
        ),
        num_turns=(
            turns
            if isinstance(turns, int) and not isinstance(turns, bool)
            else None
        ),
        cost_malformed=cost_malformed,
    )


def _render_budget(value: float) -> str:
    """Render a budget value for the claude ``--max-budget-usd`` flag.

    Integral values render without a decimal suffix (``10`` not ``10.0``);
    fractional values keep their decimal form (``1.25``).
    """
    return str(int(value)) if float(value).is_integer() else str(value)


# Keys whose string values inside model-usage evidence carry a canonical model
# name and are checked against the forbidden substring. Both snake_case and
# camelCase spellings are recognized (compared lowercased): the real Claude
# Code schema camelCases consistently, and ``canonicalModel`` was observed in
# the real Issue #20 automation output.
_MODEL_NAME_KEYS = frozenset(
    {"model", "model_name", "modelname", "canonical_model", "canonicalmodel"}
)


def _usage_contains_forbidden(value: Any, needle: str) -> Optional[str]:
    """Recursively search model-usage evidence for the forbidden substring.

    Checks string values stored under keys named ``model`` / ``model_name`` /
    ``modelname`` / ``canonical_model`` / ``canonicalmodel`` (case-insensitive,
    so the camelCase ``canonicalModel`` is recognized too) at any nesting
    depth. Returns the offending string, or None when nothing matches.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if (
                isinstance(key, str)
                and key.lower() in _MODEL_NAME_KEYS
                and isinstance(item, str)
                and needle in item.lower()
            ):
                return item
            hit = _usage_contains_forbidden(item, needle)
            if hit is not None:
                return hit
    elif isinstance(value, list):
        for item in value:
            hit = _usage_contains_forbidden(item, needle)
            if hit is not None:
                return hit
    return None


def _model_usage_block_reason(stdout: str, forbidden: str) -> Optional[str]:
    """Fail-closed model-usage gate on the successful final result event.

    The exact installed Claude Code 2.1.227 result schema carries
    ``modelUsage`` (also accepted as ``model_usage``), so evidence is required:
    a non-empty dict whose keys are the used model IDs. Missing, empty, or
    malformed evidence fails closed, as does any used model ID (or canonical
    model string under the documented keys) containing the forbidden
    substring (case-insensitive). Returns a blocking reason, or None when the
    evidence proves Pro-only execution.
    """
    needle = forbidden.lower()
    if not needle:
        return None
    last_result: Optional[dict] = None
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            return "model-usage evidence unreadable: non-JSON line in claude output"
        if isinstance(obj, dict) and obj.get("type") == "result":
            last_result = obj
    if last_result is None:
        return "model-usage evidence missing: no result event in claude output"
    if last_result.get("is_error") or last_result.get("subtype") != "success":
        return "model-usage evidence unavailable: result event not successful"
    usage = last_result.get("modelUsage")
    if usage is None:
        usage = last_result.get("model_usage")
    if not isinstance(usage, dict):
        return "model-usage evidence malformed: not a JSON object"
    if not usage:
        return "model-usage evidence empty: no model recorded (fail closed)"
    for model_id in usage:
        text = model_id if isinstance(model_id, str) else str(model_id)
        if needle in text.lower():
            return f"forbidden model in model-usage evidence: {model_id!r}"
    hit = _usage_contains_forbidden(usage, needle)
    if hit is not None:
        return f"forbidden model in model-usage evidence: {hit!r}"
    return None


@dataclass(frozen=True)
class ShutdownPlan:
    should_schedule: bool
    reason: str


def shutdown_plan(
    requested: bool, exit_code: int, delay_seconds: int, mode: str
) -> ShutdownPlan:
    """Decide whether the launcher should schedule a Windows shutdown.

    Shutdown is strictly opt-in (``requested``), valid only for a continuous
    run (``mode == "continuous"``), and decided only after the orchestrator
    process has exited with a KNOWN code. Exit codes 0 (normal completion,
    queue exhaustion, READY_FOR_HUMAN) and 2 (runtime BLOCKED) may schedule a
    shutdown so an unattended laptop does not stay on all night. Exit 130
    (Ctrl+C) and exit 1 (startup/environment failure) never schedule one;
    unknown exit codes never schedule one either. The delay must be a bounded
    positive integer (1..86400 seconds). ``start.ps1`` mirrors this rule
    inline; this pure helper exists so tests can exercise the decision
    offline without ever executing shutdown.exe.
    """
    if not requested:
        return ShutdownPlan(False, "shutdown not requested")
    if mode != "continuous":
        return ShutdownPlan(
            False, f"shutdown is only valid for a continuous run (mode={mode!r})"
        )
    if (
        isinstance(delay_seconds, bool)
        or not isinstance(delay_seconds, int)
        or not (1 <= delay_seconds <= 86400)
    ):
        return ShutdownPlan(
            False, f"invalid shutdown delay: {delay_seconds!r} (must be 1..86400)"
        )
    if exit_code == 130:
        return ShutdownPlan(
            False, "interrupted by Ctrl+C (exit 130); shutdown never scheduled"
        )
    if exit_code == 1:
        return ShutdownPlan(
            False, "startup/environment failure (exit 1); shutdown never scheduled"
        )
    if exit_code == 0:
        return ShutdownPlan(
            True, "orchestrator completed normally (exit 0); scheduling shutdown"
        )
    if exit_code == 2:
        return ShutdownPlan(
            True, "orchestrator ended BLOCKED (exit 2); scheduling shutdown"
        )
    return ShutdownPlan(
        False,
        f"unexpected orchestrator exit code {exit_code}; shutdown never scheduled",
    )


# Strict owner/repo slug used to build concrete `gh api` endpoints. Dots and
# dashes are legal in GitHub owner/repo names; `..` is rejected separately so
# the slug can never traverse path segments when interpolated.
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _parse_name_with_owner(result: CommandResult) -> Optional[str]:
    """Extract and validate ``nameWithOwner`` from `gh repo view`.

    Returns the slug only when it is a strict ``owner/repo`` form with no
    ``..`` segment, so callers can safely interpolate it into `gh api`
    endpoints. None otherwise (failure, non-JSON, wrong type, malformed).
    """
    if not result.ok():
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    if (
        isinstance(data, dict)
        and isinstance(data.get("nameWithOwner"), str)
        and data["nameWithOwner"]
    ):
        slug = data["nameWithOwner"]
        if _SLUG_RE.fullmatch(slug) and ".." not in slug:
            return slug
    return None


def _parse_pr_list(result: CommandResult) -> List[dict]:
    if not result.ok():
        raise MalformedError(
            f"gh pr list failed (exit {result.returncode}): {(result.stderr or result.stdout).strip()[:200]}"
        )
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise MalformedError("gh pr list returned non-JSON output") from exc
    if not isinstance(data, list):
        raise MalformedError("gh pr list did not return a JSON array")
    out: List[dict] = []
    for item in data:
        if not isinstance(item, dict):
            raise MalformedError("malformed PR record: not an object")
        for key, typ in (
            ("number", int),
            ("isDraft", bool),
            ("state", str),
            ("title", str),
            ("body", str),
            ("headRefName", str),
            ("headRefOid", str),
        ):
            value = item.get(key)
            if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
                raise MalformedError(
                    f"malformed PR record: {key!r} missing or wrong type"
                )
        out.append(item)
    return out


def _parse_pr_view(result: CommandResult) -> PRData:
    if not result.ok():
        raise MalformedError(
            f"gh pr view failed (exit {result.returncode}): {(result.stderr or result.stdout).strip()[:200]}"
        )
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise MalformedError("gh pr view returned non-JSON output") from exc
    if not isinstance(data, dict):
        raise MalformedError("gh pr view did not return a JSON object")
    for key, typ in (
        ("number", int),
        ("title", str),
        ("body", str),
        ("state", str),
        ("isDraft", bool),
        ("headRefName", str),
        ("headRefOid", str),
        ("url", str),
    ):
        value = data.get(key)
        if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
            raise MalformedError(f"malformed PR view: {key!r} missing or wrong type")
    files = data.get("files")
    if not isinstance(files, list):
        raise MalformedError("malformed PR view: files field missing or wrong type")
    paths: List[str] = []
    for entry in files:
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            paths.append(entry["path"])
        elif isinstance(entry, str):
            paths.append(entry)
        else:
            raise MalformedError("malformed PR view: bad file entry")
    return PRData(
        number=data["number"],
        title=data["title"],
        body=data["body"],
        state=data["state"],
        is_draft=data["isDraft"],
        head_ref_name=data["headRefName"],
        head_sha=data["headRefOid"],
        url=data["url"],
        files=tuple(paths),
    )


def _parse_pr_state(result: CommandResult) -> Optional[str]:
    if not result.ok():
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    if isinstance(data, dict) and isinstance(data.get("state"), str):
        return data["state"]
    return None


def _normalize_findings(blockers: Sequence[str]) -> Tuple[str, ...]:
    return tuple(sorted({str(b).strip().lower() for b in blockers}))


def _is_protected(path: str, patterns: Sequence[str]) -> bool:
    """True when the path matches any protected pattern (fnmatch; `**` ~ `*`)."""
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def _default_review_request(api_key: str, payload: dict, timeout: float) -> _reviewer.ReviewResult:
    return _reviewer.request_review(api_key, payload, timeout=timeout)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

class Orchestrator:
    """Fail-closed issue-to-draft-PR orchestrator with injectable adapters."""

    def __init__(
        self,
        root: Path,
        policy: Policy,
        *,
        runner: Optional[Any] = None,
        git: Optional[Any] = None,
        gh: Optional[Any] = None,
        fs: Optional[FsAdapter] = None,
        state_dir: Optional[Path] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        which_fn: Callable[[str], Optional[str]] = shutil.which,
        review_request: Optional[Callable[[str, dict, float], _reviewer.ReviewResult]] = None,
        print_fn: Callable[[str], None] = print,
        per_call_budget_usd: Optional[float] = None,
        total_run_budget_usd: Optional[float] = None,
    ):
        self.root = Path(root).resolve()
        self.policy = policy
        self.state_dir = (
            Path(state_dir) if state_dir is not None else self.root / "tools" / "automation" / "state"
        )
        self.runner = runner if runner is not None else SubprocessRunner()
        self.git = git if git is not None else GitAdapter(self.runner, self.root)
        self.gh = (
            gh if gh is not None else GhAdapter(self.runner, repo_root=self.root)
        )
        self.fs = fs if fs is not None else FsAdapter(self.state_dir)
        self.sleep_fn = sleep_fn
        self.which_fn = which_fn
        self.print_fn = print_fn
        self._review_request = (
            review_request if review_request is not None else _default_review_request
        )
        self.run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
        self.state_path = self.state_dir / "run_state.json"
        self.pause_path = self.state_dir / "PAUSE"
        self.state: Dict[str, Any] = self._fresh_state()
        self._log_file: Optional[Any] = None
        # Effective budgets: CLI/launcher overrides win; the policy provides
        # the checked-in defaults (null = unlimited by the orchestrator).
        self.per_call_budget_usd = (
            policy.max_budget_usd
            if per_call_budget_usd is None
            else per_call_budget_usd
        )
        self.total_run_budget_usd = (
            policy.total_run_budget_usd
            if total_run_budget_usd is None
            else total_run_budget_usd
        )
        # Stale-queue race protection: in-memory per-run sets so a stale
        # queue-list response can never re-select an issue this run already
        # merged or already revalidated as no longer eligible.
        self._merged_issue_numbers: set = set()
        self._revalidated_ineligible: set = set()
        # Number of terminal-outcome reports written by this run so far.
        self._reports_written = 0

    # -- state helpers ------------------------------------------------------

    def _fresh_state(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "stage": RunState.IDLE.value,
            "started_at": _now_iso(),
            "updated_at": _now_iso(),
            "issue_number": None,
            "head_sha": None,
            "pr_number": None,
            "branch": None,
            "corrections": 0,
            "session_id": None,
            "claude": None,
            "review": None,
            "evidence": [],
            "total_cost_usd": 0.0,
            "interrupted": False,
        }

    def stage(self) -> RunState:
        try:
            return RunState(self.state["stage"])
        except (ValueError, KeyError):
            return RunState.BLOCKED

    def _persist_state(self) -> None:
        self.state["updated_at"] = _now_iso()
        self.fs.atomic_write_text(
            self.state_path, _reviewer.redact(json.dumps(self.state, indent=2))
        )

    def _transition(self, target: RunState) -> None:
        current = self.stage()
        allowed = TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise StateTransitionError(
                f"illegal transition {current.value} -> {target.value}"
            )
        self.state["stage"] = target.value
        self._persist_state()
        self._log(f"stage: {current.value} -> {target.value}")

    def _block(self, reason: str) -> NoReturn:
        self.state["evidence"].append(
            {"check": "block", "passed": False, "detail": reason, "ts": _now_iso()}
        )
        try:
            self._transition(RunState.BLOCKED)
        except StateTransitionError:
            self.state["stage"] = RunState.BLOCKED.value
            self._persist_state()
        # Every terminal outcome gets a fresh report; a write failure is
        # logged but never hides the original block reason.
        self._write_report_safely()
        self._log(f"BLOCKED: {reason}")
        raise RunBlocked(reason)

    def _evidence(self, name: str, passed: bool, detail: str) -> None:
        self.state["evidence"].append(
            {"check": name, "passed": bool(passed), "detail": detail, "ts": _now_iso()}
        )
        self._persist_state()

    def _log(self, message: str) -> None:
        line = f"{_now_iso()} {_reviewer.redact(message)}"
        if self._log_file is not None:
            try:
                self._log_file.write(line + "\n")
                self._log_file.flush()
            except OSError:
                pass
        self._print(line)

    def _print(self, message: str) -> None:
        self.print_fn(message)

    def _sleep(self) -> None:
        self.sleep_fn(self.policy.idle_sleep_seconds)

    def _venv_python(self) -> str:
        p = Path(self.policy.python_executable)
        return str(p if p.is_absolute() else self.root / p)

    # -- environment checks (read-only) ------------------------------------

    def _check_environment(self) -> None:
        missing = [tool for tool in ("git", "gh", "claude") if not self.which_fn(tool)]
        if missing:
            raise StartupError(
                f"required tools not found on PATH: {', '.join(missing)}"
            )
        try:
            auth = self.gh.run("auth", "status", timeout=self.policy.claude_timeout_seconds)
        except AutomationError as exc:
            raise StartupError(f"gh auth check failed: {exc}") from exc
        if not auth.ok():
            raise StartupError(
                f"gh is not authenticated: {(auth.stderr or auth.stdout).strip()[:200]}"
            )
        # Resolve the repository slug once. Commands that support it then get
        # `--repo <slug>` appended to their argv (the form the real gh CLI
        # accepts); `gh api` calls use a concrete repos/<owner>/<repo>/...
        # endpoint derived from the validated slug. cwd == repo root for
        # every gh call. This bootstrap call is the only gh command allowed
        # without `--repo`.
        try:
            repo_view = self.gh.run(
                "repo", "view", "--json", "nameWithOwner",
                timeout=self.policy.claude_timeout_seconds,
            )
        except AutomationError as exc:
            raise StartupError(f"gh repo view failed: {exc}") from exc
        if not repo_view.ok():
            raise StartupError(
                f"gh repo view failed: {(repo_view.stderr or repo_view.stdout).strip()[:200]}"
            )
        slug = _parse_name_with_owner(repo_view)
        if slug is None:
            raise StartupError(
                "gh repo view returned malformed output "
                "(nameWithOwner missing or not a strict owner/repo slug)"
            )
        self.gh.repo_slug = slug
        self._log(f"gh anchored to {slug}")
        try:
            top_result = self.git.run(
                "rev-parse", "--show-toplevel", timeout=self.policy.claude_timeout_seconds
            )
            origin_result = self.git.run(
                "remote", "get-url", "origin", timeout=self.policy.claude_timeout_seconds
            )
        except AutomationError as exc:
            raise StartupError(f"git repo check failed: {exc}") from exc
        if not top_result.ok():
            raise StartupError("not inside a git checkout (git rev-parse --show-toplevel failed)")
        top = Path(top_result.stdout.strip())
        if top.resolve() != self.root:
            raise StartupError(f"git toplevel {top} does not match expected repo {self.root}")
        origin_url = origin_result.stdout.strip() if origin_result.ok() else ""
        hint = self.policy.repo_root_hint.lower()
        if not (hint in origin_url.lower() or top.name.lower() == hint):
            raise StartupError(
                f"checkout does not look like {self.policy.repo_root_hint!r}: "
                f"toplevel={top}, origin={origin_url or '(none)'}"
            )
        try:
            status = self.git.run(
                "status", "--porcelain", timeout=self.policy.claude_timeout_seconds
            )
        except AutomationError as exc:
            raise StartupError(f"git status check failed: {exc}") from exc
        if not status.ok() or status.stdout.strip():
            raise StartupError(
                "working tree is not clean (git status --porcelain non-empty); refusing to start"
            )

    # -- startup / resume ---------------------------------------------------

    def _startup(self) -> None:
        self._check_environment()
        self.fs.ensure_dirs()
        try:
            self.fs.acquire_lock()
        except LockError as exc:
            raise StartupError(str(exc)) from exc
        self._resume_or_fresh()
        self._log_file = open(
            self.fs.logs_dir / f"run-{self.state['run_id']}.log", "a", encoding="utf-8"
        )
        self._log(f"startup ok (run_id {self.state['run_id']})")
        self._transition(RunState.STARTING)

    def _adopt_state(self, data: dict) -> None:
        fresh = self._fresh_state()
        for key in fresh:
            if key in data:
                fresh[key] = data[key]
        self.state = fresh

    def _resume_or_fresh(self) -> None:
        try:
            data = self.fs.read_json(self.state_path)
        except StateError as exc:
            self._mark_ambiguous(f"run_state.json unreadable: {exc}", None)
        if data is None:
            self._persist_state()
            self._print(f"fresh start; run_id {self.state['run_id']}")
            return
        stage = data.get("stage")
        run_id = data.get("run_id")
        issue_number = data.get("issue_number")
        if not isinstance(stage, str) or not isinstance(run_id, str) or not run_id:
            self._mark_ambiguous("run_state.json missing run_id/stage", issue_number)
        try:
            prior = RunState(stage)
        except ValueError:
            self._mark_ambiguous(f"run_state.json has unknown stage {stage!r}", issue_number)
        self._adopt_state(data)
        if prior == RunState.BLOCKED:
            pr_number = data.get("pr_number")
            if isinstance(pr_number, int) and self._pr_state(pr_number) == "MERGED":
                self.state = self._fresh_state()
                self._persist_state()
                self._print("prior blocked run's PR is already merged; starting fresh")
                return
            # Compatibility with the original false-negative validator: it
            # blocked Issue #14 before persisting pr_number.  A CLOSED issue
            # proves that this stale run no longer owns queued work, so a clean
            # checkout may safely start a fresh cycle without asking the user
            # to delete durable state by hand.
            if (
                pr_number is None
                and isinstance(issue_number, int)
                and not isinstance(issue_number, bool)
                and self._issue_state(issue_number) == "CLOSED"
            ):
                self.state = self._fresh_state()
                self._persist_state()
                self._print("prior blocked issue is already closed; starting fresh")
                return
            raise StopRun(
                "prior run ended BLOCKED; inspect logs under "
                f"{self.fs.logs_dir}; clear run_state.json to restart"
            )
        if prior in (RunState.READY_FOR_HUMAN, RunState.MERGED):
            pr_number = data.get("pr_number")
            if isinstance(pr_number, int) and self._pr_state(pr_number) == "MERGED":
                self.state = self._fresh_state()
                self._persist_state()
                self._print("prior run's PR is already merged; starting fresh")
                return
            raise StopRun(
                f"prior run ended {prior.value}; report under {self.fs.logs_dir}; "
                "human review required. Merge (or close) the PR, then clear "
                "run_state.json to restart unattended processing"
            )
        if prior in RESUMABLE_PRE_ISSUE and issue_number is None:
            self.state["stage"] = RunState.IDLE.value
            self._persist_state()
            self._print(f"resuming from unambiguous stage {prior.value}")
            return
        self._mark_ambiguous(
            f"ambiguous prior state: stage {stage!r} with issue {issue_number!r}", issue_number
        )

    def _mark_ambiguous(self, detail: str, issue_number: Any) -> NoReturn:
        self.state["stage"] = RunState.BLOCKED.value
        self.state["issue_number"] = issue_number
        self.state["evidence"].append(
            {"check": "resume", "passed": False, "detail": detail, "ts": _now_iso()}
        )
        try:
            self._persist_state()
        except Exception:
            pass
        raise StartupError(f"{detail}; manual inspection required (state marked BLOCKED)")

    # -- main loop ----------------------------------------------------------

    def _remaining_run_budget(self) -> Optional[float]:
        """Estimated USD still available under the total-run cap.

        Returns None when no total-run cap is configured (unlimited by the
        orchestrator).
        """
        if self.total_run_budget_usd is None:
            return None
        return self.total_run_budget_usd - (self.state.get("total_cost_usd") or 0.0)

    def _validate_effective_budgets(self) -> None:
        """Refuse to start a real run with invalid effective budget values.

        ``None`` is the valid "unlimited by the orchestrator" value. Any
        supplied budget must be a positive finite number and, when both are
        supplied, the per-call budget must not exceed the total-run budget.
        ``--dry-run`` deliberately skips this gate.
        """
        for label, value in (
            ("per-call", self.per_call_budget_usd),
            ("total-run", self.total_run_budget_usd),
        ):
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or value <= 0
            ):
                raise StartupError(
                    f"effective {label} budget invalid: "
                    "must be a finite number > 0 (or null for unlimited)"
                )
        if (
            self.per_call_budget_usd is not None
            and self.total_run_budget_usd is not None
            and self.per_call_budget_usd > self.total_run_budget_usd
        ):
            raise StartupError(
                "effective per-call budget must not exceed the total-run budget"
            )

    def run(self, once: bool = False, dry_run: bool = False) -> int:
        if dry_run:
            return self._run_dry()
        try:
            try:
                self._validate_effective_budgets()
                self._startup()
            except StopRun as exc:
                self._print(str(exc))
                return 0
            except StartupError as exc:
                self._print(f"startup failure: {exc}")
                self._log(str(exc))
                return 1
            try:
                self._loop(once)
            except StopRun as exc:
                self._print(str(exc))
            # A clean completion that never produced a terminal report (queue
            # empty, pause, budget-exhausted stop) still gets one; a run that
            # already reported a terminal outcome does not overwrite it.
            if self._reports_written == 0:
                self._write_report_safely()
            return 0
        except RunBlocked as exc:
            self._print(f"run BLOCKED: {exc}")
            return 2
        except KeyboardInterrupt:
            self.state["interrupted"] = True
            try:
                self._persist_state()
            except Exception:
                pass
            raise
        finally:
            self._shutdown()

    def _shutdown(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None
        try:
            self.fs.release_lock()
        except Exception:
            pass

    def _loop(self, once: bool) -> None:
        processed = 0
        while True:
            remaining = self._remaining_run_budget()
            if remaining is not None and remaining <= 0:
                self._log(
                    "total-run budget exhausted "
                    f"(spent ${self.state.get('total_cost_usd') or 0.0:.2f} of "
                    f"${self.total_run_budget_usd:.2f}); stopping before "
                    "selecting the next issue"
                )
                return
            self._transition(RunState.SELECTING)
            try:
                issue, status = self._select_issue()
            except SelectionError as exc:
                self._block(f"queue selection failed: {exc}")
            if status == "pause":
                self._transition(RunState.PAUSED)
                self._log(
                    "paused: not selecting new work (remove PAUSE file or close "
                    f"the open issue labelled {self.policy.pause_label!r} to resume)"
                )
                return
            if issue is None:
                self._transition(RunState.IDLE)
                self._log("no queued issue")
                if once or self.policy.stop_when_queue_empty:
                    return
                self._sleep()
                continue
            # Stale-queue race protection: immediately before invoking Claude,
            # re-fetch the selected issue's exact state. A closed or
            # de-labelled issue is skipped WITHOUT BLOCKED and the next
            # eligible issue is selected; a malformed/ambiguous response is
            # fail-closed (BLOCKED).
            try:
                still_queued = self._issue_still_queued(issue.number)
            except SelectionError as exc:
                self._block(f"selected issue revalidation failed: {exc}")
            if not still_queued:
                self._revalidated_ineligible.add(issue.number)
                self._log(
                    f"issue #{issue.number} is no longer OPEN or no longer "
                    f"carries the {self.policy.queue_label!r} label; skipping "
                    "without BLOCKED and reselecting the next eligible issue"
                )
                self._transition(RunState.IDLE)
                continue
            self._process_issue(issue)
            if self.stage() == RunState.MERGED:
                processed += 1
            if once:
                # --once: stop after the first fully processed issue regardless
                # of outcome (READY_FOR_HUMAN, BLOCKED, or MERGED). Correction
                # attempts happen inside _process_issue and are unaffected.
                return
            if self.stage() in (RunState.READY_FOR_HUMAN, RunState.BLOCKED):
                return
            if processed >= self.policy.max_issues_per_run:
                self._log(
                    f"run limit reached: {processed}/"
                    f"{self.policy.max_issues_per_run} issue(s) merged"
                )
                return
            # stage == MERGED: loop to select the next queued issue

    # -- queue selection ----------------------------------------------------

    def _remote_pause_requested(self) -> bool:
        """Pause only when an OPEN issue carries the configured pause label.

        Merely creating the repository label must not stop all automation.
        """
        result = self.gh.run(
            "issue", "list", "--label", self.policy.pause_label,
            "--state", "open", "--limit", "1", "--json", "number",
            timeout=self.policy.claude_timeout_seconds,
        )
        if not result.ok():
            raise AutomationError(
                "remote pause query failed: " + _tail(result.stderr or result.stdout, 300)
            )
        try:
            data = json.loads(result.stdout)
        except ValueError as exc:
            raise AutomationError("remote pause query returned non-JSON output") from exc
        if not isinstance(data, list):
            raise AutomationError("remote pause query did not return a JSON array")
        for item in data:
            if not (
                isinstance(item, dict)
                and isinstance(item.get("number"), int)
                and not isinstance(item.get("number"), bool)
            ):
                raise AutomationError("remote pause query returned a malformed issue")
        return bool(data)

    def _select_issue(self) -> Tuple[Optional[Issue], str]:
        """Return the lowest-numbered open issue with the queue label.

        ``status`` is one of "selected", "empty", "pause". Issues merged (or
        already revalidated as ineligible) during this run are excluded, so a
        stale queue-list response can never re-select them.
        """
        if self.fs.exists(self.pause_path):
            self._log("pause requested: PAUSE file present")
            return None, "pause"
        try:
            if self._remote_pause_requested():
                self._log(
                    "pause requested: open issue labelled "
                    f"{self.policy.pause_label!r} present"
                )
                return None, "pause"
        except AutomationError as exc:
            raise SelectionError(str(exc)) from exc
        result = self.gh.run(
            "issue", "list", "--label", self.policy.queue_label, "--state", "open",
            "--json", "number,title,body,labels",
            timeout=self.policy.claude_timeout_seconds,
        )
        issues = [
            item
            for item in self._parse_issue_list(result)
            if item.number not in self._merged_issue_numbers
            and item.number not in self._revalidated_ineligible
        ]
        if not issues:
            return None, "empty"
        issue = min(issues, key=lambda item: item.number)
        self._log(f"selected queued issue #{issue.number}: {issue.title}")
        return issue, "selected"

    def _issue_still_queued(self, number: int) -> bool:
        """Exact-state revalidation of the selected issue, immediately before
        the Claude invocation.

        Repo-anchored ``gh issue view <n> --json state,labels`` must return an
        explicit OPEN issue that still carries the queue label. True only for
        that exact state; a non-OPEN state or a missing queue label returns
        False (the caller skips without BLOCKED and reselects). Any failed
        call or malformed/ambiguous response raises ``SelectionError`` so the
        caller fails closed (BLOCKED) — never guessed.
        """
        result = self.gh.run(
            "issue", "view", str(number), "--json", "state,labels",
            timeout=self.policy.claude_timeout_seconds,
        )
        if not result.ok():
            raise SelectionError(
                f"gh issue view {number} failed (exit {result.returncode}): "
                f"{(result.stderr or result.stdout).strip()[:200]}"
            )
        try:
            data = json.loads(result.stdout)
        except ValueError as exc:
            raise SelectionError(
                "gh issue view returned non-JSON output"
            ) from exc
        if not isinstance(data, dict):
            raise SelectionError("gh issue view did not return a JSON object")
        state = data.get("state")
        labels = data.get("labels")
        if not isinstance(state, str) or not state:
            raise SelectionError(
                "gh issue view response missing a valid string state"
            )
        if not isinstance(labels, list):
            raise SelectionError(
                "gh issue view response missing a list labels field"
            )
        if state != "OPEN" or self.policy.queue_label not in _label_names(labels):
            return False
        return True

    def _parse_issue_list(self, result: CommandResult) -> List[Issue]:
        if not result.ok():
            raise SelectionError(
                f"gh issue list failed (exit {result.returncode}): "
                f"{(result.stderr or result.stdout).strip()[:200]}"
            )
        try:
            data = json.loads(result.stdout)
        except ValueError as exc:
            raise SelectionError("gh issue list returned non-JSON output") from exc
        if not isinstance(data, list):
            raise SelectionError("gh issue list did not return a JSON array")
        issues: List[Issue] = []
        for item in data:
            if not isinstance(item, dict):
                raise SelectionError("malformed issue record: not an object")
            number = item.get("number")
            title = item.get("title")
            body = item.get("body")
            if (
                not isinstance(number, int)
                or isinstance(number, bool)
                or not isinstance(title, str)
                or not isinstance(body, str)
            ):
                raise SelectionError(
                    "malformed issue record: number/title/body missing or wrong type"
                )
            names = _label_names(item.get("labels"))
            if self.policy.queue_label in names:
                issues.append(Issue(number, title, body, tuple(names)))
        return issues

    # -- git sync (before each issue) --------------------------------------

    def _ensure_main(self) -> None:
        try:
            current = self.git.run(
                "branch", "--show-current", timeout=self.policy.claude_timeout_seconds
            )
            if current.ok() and current.stdout.strip() != "main":
                switched = self.git.run(
                    "switch", "main", timeout=self.policy.claude_timeout_seconds
                )
                if not switched.ok():
                    self._block(
                        f"cannot switch to main: {switched.stderr.strip()[:200]}"
                    )
            pulled = self.git.run(
                "pull", "--ff-only", "origin", "main",
                timeout=self.policy.claude_timeout_seconds,
            )
            if not pulled.ok():
                self._block(
                    "git pull --ff-only origin main failed (divergence or network): "
                    f"{pulled.stderr.strip()[:200]}"
                )
        except AutomationError as exc:
            self._block(f"git sync failed: {exc}")
        self._log("on main; pull --ff-only origin main succeeded")

    # -- claude invocation --------------------------------------------------

    def _claude_env(self) -> Dict[str, str]:
        """Dedicated child environment for owned `claude -p` invocations.

        Every model-selection variable this setup uses is pinned to the
        policy's primary/auxiliary models; the parent ``os.environ`` is copied,
        never mutated. No fallback model is configured.
        ``CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`` disables Claude Code print
        mode's default 600s background-subagent wait ceiling so background
        agents are bounded only by the orchestrator's own
        ``claude_timeout_seconds`` hard wall-clock timeout.
        """
        auxiliary = self.policy.auxiliary_model
        return {
            **os.environ,
            "ANTHROPIC_MODEL": self.policy.primary_model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": auxiliary,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": auxiliary,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": auxiliary,
            "ANTHROPIC_SMALL_FAST_MODEL": auxiliary,
            "CLAUDE_CODE_SUBAGENT_MODEL": auxiliary,
            "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0",
        }

    def _account_cost(self, stream: ClaudeStreamResult) -> None:
        """Validate one invocation's reported cost and accumulate it durably.

        Claude's reported ``total_cost_usd`` is the automation's enforcement /
        accounting signal — not provider invoice certainty. A malformed,
        non-finite, or negative reported cost is fail-closed (BLOCKED); a
        merely absent cost contributes 0.0 and is logged as unknown (never
        blocks). The cumulative spend lives in ``state["total_cost_usd"]`` and
        survives resume via ``_adopt_state``.
        """
        if stream.cost_malformed:
            self._block(
                "claude reported malformed total_cost_usd "
                "(non-numeric, non-finite, or negative); fail closed"
            )
        value = stream.total_cost_usd
        if value is None:
            self._log("claude total_cost_usd missing; accounting as $0.00 (unknown)")
            added = 0.0
        else:
            added = value
        self.state["total_cost_usd"] = (
            self.state.get("total_cost_usd") or 0.0
        ) + added
        self._persist_state()

    def _invoke_claude(
        self, issue: Issue, blockers: Optional[Sequence[str]] = None
    ) -> None:
        prompt = f"Run the /work-issue skill for issue {issue.number}."
        if blockers:
            pr_number = self.state.get("pr_number")
            prompt += (
                f"\nThe project-manager review of PR #{pr_number if pr_number else '?'} "
                f"for issue {issue.number} returned CHANGES_REQUESTED. Address ONLY the "
                "concrete blockers below; keep the existing branch and PR and update "
                "them in place:"
                + "".join(f"\n- {b}" for b in blockers)
            )
        # Optional estimated-USD caps: with no caps the call is not budget
        # limited by the orchestrator. With a total-run cap, never begin a
        # call with no positive budget remaining. With both caps, clamp the
        # per-call cap to the remaining total; with a total-only cap, each
        # call is clamped to the remaining total.
        remaining = self._remaining_run_budget()
        if remaining is not None and remaining <= 0:
            raise StopRun(
                "total-run budget exhausted "
                f"(spent ${self.state.get('total_cost_usd') or 0.0:.2f} of "
                f"${self.total_run_budget_usd:.2f}); stopping cleanly"
            )
        cap: Optional[float] = None
        if self.per_call_budget_usd is not None:
            cap = self.per_call_budget_usd
            if remaining is not None:
                cap = min(cap, remaining)
        elif remaining is not None:
            cap = remaining
        args = [
            "claude", "-p", prompt,
            "--permission-mode", self.policy.permission_mode,
            "--output-format", "stream-json",
            "--verbose",
            "--max-turns", str(self.policy.max_turns),
            "--model", self.policy.primary_model,
        ]
        if cap is not None:
            args += ["--max-budget-usd", _render_budget(cap)]
        env = self._claude_env()
        budget_note = (
            f"call budget ${cap:.2f}" if cap is not None else "no estimated-USD cap"
        )
        self._log(
            f"invoking claude (timeout {self.policy.claude_timeout_seconds}s, "
            f"max_turns {self.policy.max_turns}, model {self.policy.primary_model}, "
            f"{budget_note}, cumulative spend "
            f"${self.state.get('total_cost_usd') or 0.0:.2f})"
        )
        started = time.monotonic()
        try:
            if hasattr(self.runner, "run_with_heartbeat"):
                result = self.runner.run_with_heartbeat(
                    args,
                    cwd=self.root,
                    timeout=self.policy.claude_timeout_seconds,
                    heartbeat_seconds=self.policy.claude_heartbeat_seconds,
                    heartbeat=lambda elapsed: self._log(
                        f"claude still running ({elapsed:.0f}s elapsed; "
                        "cumulative spend "
                        f"${self.state.get('total_cost_usd') or 0.0:.2f})"
                    ),
                    env=env,
                )
            else:  # backwards-compatible injectable test adapter
                result = self.runner.run(
                    args,
                    cwd=self.root,
                    timeout=self.policy.claude_timeout_seconds,
                    env=env,
                )
        except CommandTimeoutError:
            self._block(
                f"claude timed out after {self.policy.claude_timeout_seconds}s"
            )
        except AutomationError as exc:
            self._block(f"claude invocation failed: {_reviewer.redact(str(exc))}")
        duration = time.monotonic() - started
        if result.stderr.strip():
            self._log("claude stderr tail: " + _tail(result.stderr))
        if result.stdout.strip():
            self._log("claude stdout tail: " + _tail(result.stdout))
        stream = _parse_claude_stream(result.stdout)
        if result.returncode != 0:
            # Best-effort cost accounting BEFORE blocking: a failed terminal
            # result still reports usage, and cumulative spend must reflect it.
            if stream.ok:
                self._account_cost(stream)
            self._block(
                f"claude exited with code {result.returncode}: "
                f"{_tail(result.stderr or result.stdout)}"
            )
        if not stream.ok:
            self._block(
                f"claude produced invalid stream-json output: {stream.reason}"
            )
        # Cumulative spend first: a model-usage-gate block still has recoverable
        # usage from a parsed stream, so the cost must be accounted before any
        # terminal block (and _account_cost itself fails closed on malformed
        # cost — either outcome is a terminal block with cost already durable).
        self._account_cost(stream)
        usage_block = _model_usage_block_reason(
            result.stdout, self.policy.forbidden_model_substring
        )
        if usage_block is not None:
            self._block(f"model-usage gate: {usage_block}")
        self.state["claude"] = {
            "exit_code": result.returncode,
            "duration_seconds": round(duration, 3),
            "session_id": stream.session_id,
            "total_cost_usd": stream.total_cost_usd,
            "num_turns": stream.num_turns,
            "attempt": (self.state.get("corrections") or 0) + 1,
        }
        self._persist_state()
        self._log(
            f"claude ok: exit 0, {duration:.1f}s, "
            f"session {stream.session_id or 'unknown'}, "
            f"cost ${stream.total_cost_usd or 0.0}, turns {stream.num_turns or '?'}, "
            f"cumulative spend ${self.state.get('total_cost_usd') or 0.0:.2f}"
        )

    # -- independent deterministic validation ------------------------------

    def _validate(self, issue: Issue) -> ValidationResult:
        evidence: List[dict] = []
        cmd_timeout = self.policy.claude_timeout_seconds

        def check(name: str, passed: bool, detail: str) -> None:
            evidence.append(
                {"check": name, "passed": bool(passed), "detail": detail, "ts": _now_iso()}
            )

        branch = ""
        try:
            result = self.git.run("branch", "--show-current", timeout=cmd_timeout)
            branch = result.stdout.strip() if result.ok() else ""
        except AutomationError as exc:
            check("branch_is_not_main", False, f"git error: {exc}")
        check("branch_is_not_main", bool(branch) and branch != "main", f"current branch: {branch!r}")

        try:
            status = self.git.run("status", "--porcelain", timeout=cmd_timeout)
            porcelain = status.stdout.strip() if status.ok() else "<unreadable>"
        except AutomationError as exc:
            porcelain = f"<git error: {exc}>"
        check("working_tree_clean", porcelain == "", "porcelain: " + (porcelain or "(empty)"))

        local_sha = ""
        try:
            upstream_result = self.git.run(
                "rev-parse", "--abbrev-ref", "@{u}", timeout=cmd_timeout
            )
            upstream = upstream_result.stdout.strip() if upstream_result.ok() else None
            if upstream:
                upstream_sha_result = self.git.run("rev-parse", "@{u}", timeout=cmd_timeout)
                local_result = self.git.run("rev-parse", "HEAD", timeout=cmd_timeout)
                upstream_sha = upstream_sha_result.stdout.strip() if upstream_sha_result.ok() else ""
                local_sha = local_result.stdout.strip() if local_result.ok() else ""
                check(
                    "upstream_exists",
                    bool(upstream_sha),
                    f"upstream branch: {upstream!r}",
                )
                check(
                    "local_head_matches_upstream",
                    bool(local_sha and upstream_sha)
                    and upstream_sha.lower() == local_sha.lower(),
                    f"local {local_sha[:12]} vs upstream {upstream_sha[:12]}",
                )
            else:
                check("upstream_exists", False, "branch has no upstream (@{u} failed)")
                check("local_head_matches_upstream", False, "no upstream to compare")
        except AutomationError as exc:
            check("upstream_exists", False, f"git error: {exc}")
            check("local_head_matches_upstream", False, "no upstream to compare")

        prs: List[dict] = []
        try:
            prs = _parse_pr_list(
                self.gh.run(
                    "pr", "list", "--state", "open",
                    "--json", "number,isDraft,state,title,body,headRefName,headRefOid",
                    timeout=cmd_timeout,
                )
            )
        except AutomationError as exc:
            check("exactly_one_draft_pr", False, str(exc))
        candidates = [
            p
            for p in prs
            if p["isDraft"] and p["state"] == "OPEN" and _closes_match(p["body"], issue.number)
        ]
        check(
            "exactly_one_draft_pr",
            len(candidates) == 1,
            f"{len(candidates)} open draft PR(s) with 'Closes #{issue.number}'",
        )

        pr: Optional[PRData] = None
        reviewer_verdict: Optional[str] = None
        if len(candidates) == 1:
            try:
                pr = _parse_pr_view(
                    self.gh.run(
                        "pr", "view", str(candidates[0]["number"]),
                        "--json", "number,isDraft,state,headRefName,headRefOid,title,body,url,files",
                        timeout=cmd_timeout,
                    )
                )
            except AutomationError as exc:
                check("pr_head_ref_matches_branch", False, str(exc))
                check("pr_head_sha_matches_local", False, str(exc))
                check("pr_body_has_trading_reviewer_approve", False, str(exc))
        if pr is not None:
            # Persist the recoverable identity before any later deterministic
            # check can block. A false negative must still tell the operator
            # exactly which branch, SHA, and PR Claude produced.
            self.state["head_sha"] = local_sha or pr.head_sha
            self.state["branch"] = branch or pr.head_ref_name
            self.state["pr_number"] = pr.number
            self._persist_state()
            check(
                "pr_head_ref_matches_branch",
                pr.head_ref_name == branch,
                f"PR head {pr.head_ref_name!r} vs branch {branch!r}",
            )
            check(
                "pr_head_sha_matches_local",
                bool(local_sha) and pr.head_sha.lower() == local_sha.lower(),
                f"PR head {pr.head_sha[:12]} vs local {local_sha[:12]}",
            )
            reviewer_verdict = _trading_reviewer_verdict(pr.body)
            verdict_ok = reviewer_verdict == "APPROVE"
            check(
                "pr_body_has_trading_reviewer_approve",
                verdict_ok,
                "PR body records an unambiguous trading-reviewer APPROVE"
                if verdict_ok
                else (
                    "PR body trading-reviewer verdict is "
                    f"{reviewer_verdict or 'missing/ambiguous'}"
                ),
            )
        else:
            check("pr_head_ref_matches_branch", False, "no PR to check")
            check("pr_head_sha_matches_local", False, "no PR to check")
            check("pr_body_has_trading_reviewer_approve", False, "no PR to check")

        try:
            compile_result = self.runner.run(
                [self._venv_python(), "-m", "compileall", "-q",
                 str(self.root / "tools"), str(self.root / "trade_tool"),
                 str(self.root / "tests"), str(self.root / "app.py")],
                cwd=self.root,
                timeout=cmd_timeout,
            )
            check("compileall_passes", compile_result.ok(), f"compileall exit {compile_result.returncode}")
        except AutomationError as exc:
            check("compileall_passes", False, str(exc))

        try:
            pytest_result = self.runner.run(
                [self._venv_python(), "-m", "pytest", "-q"],
                cwd=self.root,
                timeout=cmd_timeout,
            )
            tail = (pytest_result.stdout or pytest_result.stderr or "").strip().splitlines()
            last = f"; last line: {tail[-1][:120]}" if tail else ""
            check(
                "full_pytest_passes",
                pytest_result.ok(),
                f"pytest exit {pytest_result.returncode}{last}",
            )
        except AutomationError as exc:
            check("full_pytest_passes", False, str(exc))

        try:
            actual = self.fs.sha256_file(self.root / "trades.json")
            check(
                "trades_json_hash_matches",
                actual.lower() == self.policy.protected_trades_hash.lower(),
                f"actual {actual[:16]}... vs protected {self.policy.protected_trades_hash[:16]}...",
            )
        except OSError as exc:
            check("trades_json_hash_matches", False, f"cannot read trades.json: {exc}")

        self.state["evidence"].extend(evidence)
        if not all(entry["passed"] for entry in evidence):
            self._persist_state()
            self._block("deterministic validation failed")

        assert pr is not None  # guaranteed: any failure above blocks
        diff = ""
        try:
            diff_result = self.git.run("diff", "main...HEAD", timeout=cmd_timeout)
            diff = diff_result.stdout if diff_result.ok() else ""
        except AutomationError:
            diff = ""
        self.state["head_sha"] = local_sha
        self.state["branch"] = branch
        self.state["pr_number"] = pr.number
        self._persist_state()
        self._log(f"validation passed: {len(evidence)} checks")
        return ValidationResult(
            branch=branch,
            head_sha=local_sha,
            pr=pr,
            diff=diff,
            evidence=evidence,
            trading_reviewer_verdict=reviewer_verdict or "",
        )

    # -- project-manager review ---------------------------------------------

    def _review(self, issue: Issue, v: ValidationResult) -> Tuple[Optional[str], bool, Optional[_reviewer.ReviewResult]]:
        """Run the SHA-bound review; returns (verdict, requested, result).

        Returns (None, False, None) when OPENAI_API_KEY is unset. Any
        unusable response or head-SHA mismatch blocks the run.
        """
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            self.state["evidence"].append(
                {
                    "check": "project_manager_review",
                    "passed": True,
                    "detail": "skipped: OPENAI_API_KEY not set (reviewer disabled)",
                    "ts": _now_iso(),
                }
            )
            self._log("project-manager review: skipped (OPENAI_API_KEY not set)")
            self._persist_state()
            return None, False, None
        claude_md = self.fs.read_text(self.root / "CLAUDE.md")
        architecture = self.fs.read_text(self.root / "ARCHITECTURE.md")
        payload = _reviewer.build_payload(
            issue_number=issue.number,
            issue_title=issue.title,
            issue_body=issue.body,
            pr_number=v.pr.number,
            pr_title=v.pr.title,
            pr_url=v.pr.url,
            head_sha=v.head_sha,
            diff=v.diff,
            evidence=v.evidence,
            claude_md=claude_md,
            architecture=_reviewer.extract_safety_and_workflow(architecture),
            model=self.policy.reviewer_model,
        )
        self._log("requesting project-manager review (SHA-bound)...")
        try:
            result = self._review_request(api_key, payload, timeout=self.policy.claude_timeout_seconds)
        except Exception as exc:
            self._block(f"review request failed: {_reviewer.redact(str(exc))}")
        self.state["review"] = {
            "valid": result.valid,
            "verdict": result.verdict,
            "head_sha": result.head_sha,
            "blockers": list(result.blockers),
            "reason": result.reason,
            "raw": result.raw,
            "ts": _now_iso(),
        }
        self._persist_state()
        if not result.valid:
            self._block(f"project-manager review invalid or refused: {result.reason}")
        if result.head_sha is None or result.head_sha.lower() != v.head_sha.lower():
            self._block(
                f"review head-SHA mismatch: reviewer echoed {result.head_sha!r}, "
                f"run head is {v.head_sha[:16]}..."
            )
        self._log(f"project-manager review: {result.verdict} for {v.head_sha[:16]}...")
        return result.verdict, True, result

    # -- issue processing and correction loop --------------------------------

    def _process_issue(self, issue: Issue) -> None:
        self.state["issue_number"] = issue.number
        self.state["corrections"] = 0
        self.state["head_sha"] = None
        self.state["pr_number"] = None
        self._persist_state()

        self._transition(RunState.SYNCING)
        self._ensure_main()

        self._transition(RunState.INVOKING_CLAUDE)
        self._invoke_claude(issue)

        self._transition(RunState.VALIDATING)
        validation = self._validate(issue)

        self._transition(RunState.REVIEWING)
        verdict, requested, result = self._review(issue, validation)

        previous_findings: Optional[Tuple[str, ...]] = None
        while verdict == "CHANGES_REQUESTED":
            if self.state["corrections"] >= self.policy.max_corrections:
                self._block(
                    f"CHANGES_REQUESTED after {self.state['corrections']} correction(s); "
                    f"max_corrections={self.policy.max_corrections} exhausted"
                )
            self._transition(RunState.CORRECTING)
            self.state["corrections"] += 1
            self._persist_state()
            self._transition(RunState.INVOKING_CLAUDE)
            self._invoke_claude(issue, blockers=(result.blockers if result else ()))
            self._transition(RunState.VALIDATING)
            corrected = self._validate(issue)
            self._transition(RunState.REVIEWING)
            verdict, requested, result = self._review(issue, corrected)
            if corrected.head_sha.lower() == validation.head_sha.lower():
                self._block("correction produced no new head SHA (no progress)")
            findings = _normalize_findings(result.blockers) if result else ()
            if previous_findings is not None and findings == previous_findings:
                self._block("reviewer repeated identical findings after correction (no progress)")
            previous_findings = findings
            validation = corrected

        if verdict == "BLOCKED":
            self._block("project-manager reviewer returned BLOCKED")
        self._merge_gate(issue, validation, verdict, requested)

    # -- merge gate ----------------------------------------------------------

    def _merge_gate(
        self,
        issue: Issue,
        v: ValidationResult,
        verdict: Optional[str],
        review_requested: bool,
    ) -> None:
        self._transition(RunState.MERGE_GATING)

        protected = [f for f in v.pr.files if _is_protected(f, self.policy.protected_paths)]
        self._evidence(
            "protected_paths_check",
            not protected,
            "protected paths touched: " + (", ".join(protected) if protected else "none"),
        )
        if protected:
            self._finish_ready(
                f"merge refused: PR touches protected path(s): {', '.join(protected)}"
            )
            return

        self._evidence(
            "auto_merge",
            self.policy.auto_merge,
            "auto_merge enabled in policy" if self.policy.auto_merge else "auto_merge disabled in policy",
        )
        if not self.policy.auto_merge:
            self._finish_ready(
                f"auto_merge is disabled; draft PR #{v.pr.number} left for human review"
            )
            return

        built_in_approved = v.trading_reviewer_verdict == "APPROVE"
        self._evidence(
            "trading_reviewer_approval",
            built_in_approved,
            f"built-in trading-reviewer verdict: {v.trading_reviewer_verdict or 'unavailable'}",
        )
        if not built_in_approved:
            self._finish_ready(
                "merge requires built-in trading-reviewer APPROVE; not satisfied"
            )
            return

        optional_review_ok = (not review_requested) or verdict == "APPROVE"
        self._evidence(
            "optional_project_manager_approval",
            optional_review_ok,
            (
                "not configured; built-in trading-reviewer is the merge review gate"
                if not review_requested
                else f"SHA-bound project-manager verdict: {verdict or 'unavailable'}"
            ),
        )
        if not optional_review_ok:
            self._finish_ready(
                "configured project-manager review did not return SHA-bound APPROVE"
            )
            return

        try:
            fresh = _parse_pr_view(
                self.gh.run(
                    "pr", "view", str(v.pr.number),
                    "--json", "number,isDraft,state,headRefName,headRefOid,title,body,url,files",
                    timeout=self.policy.claude_timeout_seconds,
                )
            )
        except AutomationError:
            fresh = None
        local_sha = self._local_head_sha()
        sha_ok = (
            fresh is not None
            and fresh.head_sha.lower() == v.head_sha.lower()
            and local_sha.lower() == v.head_sha.lower()
            and _trading_reviewer_verdict(fresh.body) == "APPROVE"
        )
        self._evidence(
            "head_sha_still_matches",
            sha_ok,
            f"PR head {fresh.head_sha[:16] if fresh else '?'} / local {local_sha[:16]} "
            f"vs reviewed {v.head_sha[:16]}; fresh trading-reviewer verdict "
            f"{_trading_reviewer_verdict(fresh.body) if fresh else 'unavailable'}",
        )
        if not sha_ok:
            self._finish_ready("head SHA changed after review; merge refused (stale approval)")
            return

        # Draft PRs cannot merge: mark the PR ready only now, after every
        # deterministic gate and the SHA-bound review passed.
        ready_result = self.gh.run(
            "pr", "ready", str(v.pr.number),
            timeout=self.policy.claude_timeout_seconds,
        )
        if not ready_result.ok():
            self._block(
                f"gh pr ready failed: {ready_result.stderr.strip()[:300]}"
            )
        self._evidence("pr_marked_ready", True, f"PR #{v.pr.number} marked ready")

        # Re-fetch and revalidate immediately before merging: state OPEN,
        # head SHA still == reviewed head SHA, headRefName == current branch.
        merge_state = self._fetch_pr_merge_state(v.pr.number)
        branch = self.state.get("branch") or v.branch
        revalidated = (
            merge_state is not None
            and merge_state["state"] == "OPEN"
            and merge_state["head_sha"].lower() == v.head_sha.lower()
            and merge_state["head_ref"] == branch
            and not merge_state["is_draft"]
        )
        self._evidence(
            "ready_revalidation",
            revalidated,
            f"after gh pr ready: state={merge_state['state'] if merge_state else '?'}, "
            f"head {merge_state['head_sha'][:16] if merge_state else '?'} "
            f"vs reviewed {v.head_sha[:16]}, "
            f"headRefName {merge_state['head_ref'] if merge_state else '?'} vs {branch!r}, "
            f"isDraft {merge_state['is_draft'] if merge_state else '?'}",
        )
        if not revalidated:
            self._block(
                "PR revalidation after `gh pr ready` failed "
                "(state/head SHA/head ref/draft); merge refused"
            )

        # Merge bound to the reviewed head commit (CLI-enforced race check).
        merge_result = self.gh.run(
            "pr", "merge", str(v.pr.number), "--merge",
            "--match-head-commit", v.head_sha,
            timeout=self.policy.claude_timeout_seconds,
        )
        if not merge_result.ok():
            self._block(
                f"gh pr merge failed: {merge_result.stderr.strip()[:300]}"
            )
        merged_state = self._pr_state(v.pr.number)
        if merged_state != "MERGED":
            self._block(
                f"GitHub does not report PR #{v.pr.number} as MERGED (state={merged_state!r})"
            )
        try:
            switched = self.git.run(
                "switch", "main", timeout=self.policy.claude_timeout_seconds
            )
            if not switched.ok():
                self._block(f"git switch main failed: {switched.stderr.strip()[:200]}")
            pulled = self.git.run(
                "pull", "--ff-only", "origin", "main",
                timeout=self.policy.claude_timeout_seconds,
            )
            if not pulled.ok():
                self._block(
                    f"git pull --ff-only origin main failed after merge: {pulled.stderr.strip()[:200]}"
                )
        except AutomationError as exc:
            self._block(f"post-merge sync failed: {exc}")
        self._evidence("merge_completed", True, f"PR #{v.pr.number} merged (normal merge commit)")
        # Stale-queue race protection: never select this issue again during
        # the current run, even if a later queue-list response is stale.
        self._merged_issue_numbers.add(issue.number)
        self._transition(RunState.MERGED)
        self._log(f"merged PR #{v.pr.number}; local main updated via ff-only pull")
        self._write_report_safely()

    def _local_head_sha(self) -> str:
        try:
            result = self.git.run(
                "rev-parse", "HEAD", timeout=self.policy.claude_timeout_seconds
            )
            return result.stdout.strip() if result.ok() else ""
        except AutomationError:
            return ""

    def _pr_state(self, number: int) -> Optional[str]:
        try:
            result = self.gh.run(
                "pr", "view", str(number), "--json", "state",
                timeout=self.policy.claude_timeout_seconds,
            )
            return _parse_pr_state(result)
        except AutomationError:
            return None

    def _issue_state(self, number: int) -> Optional[str]:
        try:
            result = self.gh.run(
                "issue", "view", str(number), "--json", "state",
                timeout=self.policy.claude_timeout_seconds,
            )
            return _parse_pr_state(result)
        except AutomationError:
            return None

    def _fetch_pr_merge_state(self, number: int) -> Optional[dict]:
        """Re-fetch a PR right before merging (`gh pr view --json
        state,isDraft,headRefOid,headRefName`). Returns None on any failure
        so the caller fails closed."""
        try:
            result = self.gh.run(
                "pr", "view", str(number),
                "--json", "state,isDraft,headRefOid,headRefName",
                timeout=self.policy.claude_timeout_seconds,
            )
        except AutomationError:
            return None
        if not result.ok():
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        state = data.get("state")
        is_draft = data.get("isDraft")
        head_sha = data.get("headRefOid")
        head_ref = data.get("headRefName")
        if not (
            isinstance(state, str)
            and isinstance(is_draft, bool)
            and isinstance(head_sha, str)
            and head_sha
            and isinstance(head_ref, str)
            and head_ref
        ):
            return None
        return {
            "state": state,
            "is_draft": is_draft,
            "head_sha": head_sha,
            "head_ref": head_ref,
        }

    def _finish_ready(self, reason: str) -> None:
        self._evidence("merge_gate", False, reason)
        self._transition(RunState.READY_FOR_HUMAN)
        self._write_report_safely()
        self._log(f"READY_FOR_HUMAN: {reason}")

    def _write_report_safely(self) -> None:
        """Write the current terminal-outcome report.

        A report-write failure is logged and never hides the original
        terminal reason: BLOCKED still blocks, READY_FOR_HUMAN/MERGED/no-work
        completions still reach their terminal state (all evidence remains in
        ``run_state.json``).
        """
        try:
            self._write_report()
        except Exception as exc:
            self._log(f"report write failed: {_reviewer.redact(str(exc))}")

    def _write_report(self) -> None:
        """Write a current redacted human-readable report for this run's
        terminal outcome.

        Every terminal outcome (MERGED, READY_FOR_HUMAN, BLOCKED) and a clean
        no-work completion produce a report. Each write gets a unique file
        name (``report-<run_id>-<n>.md`` with ``n`` = highest existing suffix
        for this run + 1), so a prior report — from this run or an earlier
        one — is never overwritten or misidentified.
        """
        s = self.state
        stage = s.get("stage")
        lines = [
            "# Automation run report",
            "",
            f"- run_id: {s['run_id']}",
            f"- outcome: {stage}",
            f"- started: {s['started_at']}",
        ]
        if s.get("issue_number") is not None:
            lines.append(f"- issue: #{s['issue_number']}")
        for key, label in (
            ("branch", "branch"),
            ("head_sha", "head_sha"),
            ("pr_number", "pr"),
        ):
            value = s.get(key)
            if value is not None:
                lines.append(f"- {label}: {value}")
        lines.append(f"- cumulative spend: ${s.get('total_cost_usd') or 0.0:.2f}")
        claude = s.get("claude")
        if claude:
            lines.append("")
            lines.append("## Claude invocation")
            lines.append(f"- exit_code: {claude.get('exit_code')}")
            lines.append(f"- duration_seconds: {claude.get('duration_seconds')}")
            lines.append(f"- session_id: {claude.get('session_id')}")
            lines.append(
                f"- reported total_cost_usd (telemetry): {claude.get('total_cost_usd')}"
            )
            lines.append(f"- num_turns: {claude.get('num_turns')}")
        lines.append("")
        lines.append("## Validation evidence")
        for entry in s.get("evidence", []):
            mark = "PASS" if entry.get("passed") else "FAIL"
            lines.append(f"- [{mark}] {entry.get('check')}: {entry.get('detail')}")
        review = s.get("review")
        if review:
            lines.append("")
            lines.append(
                f"## Project-manager review: {review.get('verdict')} "
                f"(head_sha {review.get('head_sha')})"
            )
        if stage == RunState.BLOCKED.value:
            reason = next(
                (
                    e.get("detail")
                    for e in reversed(s.get("evidence", []))
                    if e.get("check") == "block"
                ),
                "unknown",
            )
            lines.append("")
            lines.append("## Block")
            lines.append(f"- reason: {reason}")
            lines.append("")
            lines.append("## Recovery guidance (human)")
            lines.append(
                "- Inspect the run log and this report, fix the cause, then "
                "clear run_state.json (or let resume detect a merged/closed "
                "PR) to restart unattended processing."
            )
            lines.append(
                "- Merge or close any leftover draft PR manually; never "
                "stash, reset, clean, overwrite, or force-push."
            )
        elif stage == RunState.READY_FOR_HUMAN.value:
            lines.append("")
            lines.append("## Next steps (human)")
            lines.append(
                "- Review the draft PR locally or on GitHub; run the independent "
                "trading-reviewer if needed, then merge or close it."
            )
            lines.append(
                "- To restart unattended processing after the PR is merged (or closed), "
                "clear run_state.json (or let resume detect the merged PR)."
            )
        elif stage == RunState.MERGED.value:
            lines.append("")
            lines.append("## Outcome")
            lines.append(
                "- The PR was merged (normal merge commit); local main was "
                "updated via ff-only pull. The run continues with the next "
                "queued issue."
            )
        else:
            lines.append("")
            lines.append("## Outcome")
            lines.append(
                "- The run stopped cleanly without producing a terminal work "
                "outcome (queue empty, paused, budget-exhausted, or run "
                "limit reached)."
            )
        run_id = str(s["run_id"])
        seq = 0
        suffix = re.compile(rf"report-{re.escape(run_id)}-(\d+)\.md")
        for path in Path(self.fs.logs_dir).glob("report-*.md"):
            match = suffix.fullmatch(path.name)
            if match:
                seq = max(seq, int(match.group(1)))
        seq += 1
        path = self.fs.logs_dir / f"report-{run_id}-{seq:02d}.md"
        self.fs.atomic_write_text(path, _reviewer.redact("\n".join(lines) + "\n"))
        self._reports_written += 1
        self._log(f"report written: {path}")

    # -- dry run --------------------------------------------------------------

    def _run_dry(self) -> int:
        try:
            self._check_environment()
        except StartupError as exc:
            self._print(f"startup failure: {exc}")
            return 1
        self._print(f"repo: {self.root}")
        self._print(
            f"policy: {POLICY_PATH} (auto_merge={self.policy.auto_merge}, "
            f"max_issues_per_run={self.policy.max_issues_per_run}, "
            f"stop_when_queue_empty={self.policy.stop_when_queue_empty})"
        )
        try:
            issue, status = self._select_issue()
        except SelectionError as exc:
            self._print(f"queue check failed: {exc}")
            return 1
        if status == "pause" or issue is None:
            self._print("no queued issue (queue empty or paused); nothing to do")
            return 0
        self._print(f"queued issue: #{issue.number} - {issue.title}")
        self._print("plan:")
        self._print("  1. switch to main and `git pull --ff-only origin main`")
        if self.per_call_budget_usd is None:
            cap_flag = ""
            cap_note = "no estimated-USD cap"
        else:
            cap_flag = (
                f" --max-budget-usd {_render_budget(self.per_call_budget_usd)}"
            )
            cap_note = "estimated-USD cap applied"
        self._print(
            f"  2. invoke `claude -p 'Run the /work-issue skill for issue {issue.number}.' "
            f"--permission-mode {self.policy.permission_mode} --output-format stream-json "
            f"--verbose --max-turns {self.policy.max_turns} "
            f"--model {self.policy.primary_model}"
            f"{cap_flag}` (Pro-only model pin; {cap_note})"
        )
        per_text = (
            f"${self.per_call_budget_usd:.2f}"
            if self.per_call_budget_usd is not None
            else "unlimited (no cap)"
        )
        total_text = (
            f"${self.total_run_budget_usd:.2f}"
            if self.total_run_budget_usd is not None
            else "unlimited (no cap)"
        )
        self._print(
            f"budgets: per-call {per_text}, total-run {total_text} "
            "(claude-reported total_cost_usd is telemetry/list-price "
            "estimation, not provider invoice certainty)"
        )
        self._print(
            "  3. validate: branch/clean tree/upstream/draft PR with 'Closes #"
            f"{issue.number}'/verdict APPROVE/compileall/full pytest/trades.json hash"
        )
        if os.environ.get("OPENAI_API_KEY"):
            self._print("  4. request SHA-bound project-manager review (OPENAI_API_KEY set)")
        else:
            self._print(
                "  4. optional project-manager review disabled; built-in "
                "trading-reviewer APPROVE remains required"
            )
        if self.policy.auto_merge:
            self._print(
                "  5. auto_merge enabled: merge only after all deterministic gates + "
                "built-in trading-reviewer APPROVE (and optional SHA-bound review when "
                "configured; protected paths never merged)"
            )
        else:
            self._print("  5. auto_merge disabled: stop at READY_FOR_HUMAN (no merge)")
        self._print(
            "dry run: no lock, no state, no mutations; real run stops after "
            f"{self.policy.max_issues_per_run} merged issue(s) or an empty queue"
        )
        return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="automation-orchestrator",
        description=(
            "Unattended issue-to-draft-PR orchestrator for the trading-tool repository. "
            "Fail-closed: any unexpected situation stops the run."
        ),
    )
    parser.add_argument(
        "--repo", default=os.getcwd(),
        help="path to the trading-tool checkout (default: current directory)",
    )
    parser.add_argument(
        "--once", action="store_true",
        help="process at most one queued issue, then exit",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="validate environment, select the next issue, print the plan; no mutations",
    )
    parser.add_argument(
        "--per-call-budget-usd", type=float, default=None,
        help="per-Claude-call estimated-USD cap; omitted = policy value "
        "(null policy value = unlimited by the orchestrator)",
    )
    parser.add_argument(
        "--total-run-budget-usd", type=float, default=None,
        help="total-run estimated-USD cap; omitted = policy value "
        "(null policy value = unlimited by the orchestrator)",
    )
    args = parser.parse_args(argv)

    root = Path(args.repo)
    if not root.is_dir():
        print(f"fatal: --repo {args.repo} is not a directory", file=sys.stderr)
        return 1
    try:
        policy = load_policy()
    except ConfigError as exc:
        print(f"fatal: {exc}", file=sys.stderr)
        return 1
    orchestrator = Orchestrator(
        root, policy,
        per_call_budget_usd=args.per_call_budget_usd,
        total_run_budget_usd=args.total_run_budget_usd,
    )
    try:
        return orchestrator.run(once=args.once, dry_run=args.dry_run)
    except KeyboardInterrupt:
        print(
            "\ninterrupted: lock released, durable state preserved; "
            "resume semantics apply on restart",
            file=sys.stderr,
        )
        return 130


if __name__ == "__main__":
    sys.exit(main())
