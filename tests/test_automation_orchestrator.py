"""Tests for the automation orchestrator (issue #12).

Offline and deterministic: every adapter is a fake — zero network,
subprocess, gh, claude, or OpenAI calls are ever made. All state lives
under pytest tmp_path; the real `tools/automation/state/` directory is
never touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.error
from pathlib import Path

import pytest

from tools.automation import reviewer as reviewer_mod
from tools.automation.orchestrator import (
    CommandError,
    CommandResult,
    CommandTimeoutError,
    ConfigError,
    FsAdapter,
    GhAdapter,
    GitAdapter,
    Issue,
    LockError,
    Orchestrator,
    POLICY_PATH,
    Policy,
    RunState,
    ShutdownPlan,
    StateError,
    StateTransitionError,
    StartupError,
    StopRun,
    SubprocessRunner,
    TERMINAL_STATES,
    TRANSITIONS,
    _model_usage_block_reason,
    _parse_claude_stream,
    _parse_name_with_owner,
    _parse_pr_list,
    _parse_pr_view,
    _render_budget,
    _trading_reviewer_verdict,
    load_policy,
    shutdown_plan,
)

SHA = "ab" * 20  # 40-char hex head SHA
OTHER_SHA = "cd" * 20

# Anchoring: the real gh CLI takes `--repo <slug>` appended at the END of
# the argv; `gh auth` and `gh api` never carry it.
REPO_FLAG = ("--repo", "owner/trading-tool")


def gh_cmd(*args: str) -> tuple:
    """Exact argv GhAdapter builds for an anchored command:
    `gh <args> --repo <slug>`."""
    return ("gh",) + tuple(str(a) for a in args) + REPO_FLAG


def gh_api(*args: str) -> tuple:
    """Exact argv for `gh api` (no --repo flag): `gh api <endpoint>`."""
    return ("gh", "api") + tuple(str(a) for a in args)


PAUSE_ISSUE_CMD = gh_cmd(
    "issue", "list", "--label", "automation-paused", "--state", "open",
    "--limit", "1", "--json", "number",
)

# V2.1: the successful result event MUST carry non-empty model-usage evidence
# proving Pro-only execution (the installed Claude Code 2.1.227 result schema
# carries `modelUsage`; `model_usage` is also accepted defensively).
CLAUDE_STREAM = (
    '{"type":"system","subtype":"init","session_id":"sess_abc123","cwd":"/tmp"}\n'
    '{"type":"result","subtype":"success","is_error":false,"session_id":"sess_abc123",'
    '"total_cost_usd":0.42,"num_turns":3,'
    '"modelUsage":{"deepseek-v4-pro[1m]":{'
    '"model":"deepseek-v4-pro[1m]","input_tokens":42,"output_tokens":7}}}\n'
)

PRIMARY_MODEL = "deepseek-v4-pro[1m]"
AUXILIARY_MODEL = "deepseek-v4-pro"
FORBIDDEN_SUBSTRING = "flash"
PER_CALL_BUDGET = 10.0
TOTAL_RUN_BUDGET = 40.0

# The exact six environment overrides every owned `claude -p` child receives.
CLAUDE_ENV_OVERRIDES = {
    "ANTHROPIC_MODEL": PRIMARY_MODEL,
    "ANTHROPIC_DEFAULT_OPUS_MODEL": AUXILIARY_MODEL,
    "ANTHROPIC_DEFAULT_SONNET_MODEL": AUXILIARY_MODEL,
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": AUXILIARY_MODEL,
    "ANTHROPIC_SMALL_FAST_MODEL": AUXILIARY_MODEL,
    "CLAUDE_CODE_SUBAGENT_MODEL": AUXILIARY_MODEL,
}

START_PS1 = Path(__file__).resolve().parents[1] / "tools" / "automation" / "start.ps1"

PROTECTED_PATHS = [
    ".github/**",
    ".claude/**",
    "CLAUDE.md",
    "ARCHITECTURE.md",
    "requirements*.txt",
    "requirements*.in",
    "pyproject.toml",
    "Pipfile*",
    "poetry.lock",
    "uv.lock",
    "tools/automation/**",
]


# ===================================================================
# Fakes and helpers
# ===================================================================

class _EndLoop(Exception):
    """Raised by the injected sleep function to end a continuous loop."""


def _end_loop_sleep(seconds: float) -> None:
    raise _EndLoop(f"loop idled for {seconds}s")


class RaisingRunner:
    """Runner that always raises the configured exception."""

    def __init__(self, exc):
        self._exc = exc
        self.calls = []

    def run(self, args, cwd=None, timeout=None, env=None):
        self.calls.append((tuple(str(a) for a in args), cwd, timeout))
        raise self._exc


class FakeCommandRunner:
    """Canned subprocess runner.

    Exact-argument-key first, then longest registered prefix; list values are
    popped in call order. Any unexpected call raises AssertionError so an
    under-scripted test fails loudly instead of silently passing. The child
    environment passed for each call is recorded in the parallel ``self.envs``
    list so tests can assert the Pro-only env pin without disturbing the
    ``(key, cwd, timeout)`` 3-tuples in ``self.calls``.
    """

    def __init__(self, script=None):
        self._script = {}
        for key, results in (script or {}).items():
            self._script[tuple(str(a) for a in key)] = list(results)
        self.calls = []  # list of (key, cwd, timeout)
        self.envs = []  # parallel list: env dict (or None) per call

    def run(self, args, cwd=None, timeout=None, env=None):
        key = tuple(str(a) for a in args)
        self.calls.append((key, cwd, timeout))
        self.envs.append(env)
        results = self._match(key)
        if results is None or not results:
            raise AssertionError(
                f"unexpected command {args!r}; calls so far: "
                f"{[c[0] for c in self.calls]}"
            )
        return results.pop(0)

    def _match(self, key):
        if key in self._script:
            return self._script[key]
        best = None
        for registered in self._script:
            if len(registered) < len(key) and key[: len(registered)] == registered:
                if best is None or len(registered) > len(best):
                    best = registered
        return self._script.get(best) if best is not None else None


def ok(stdout="", stderr=""):
    return CommandResult(0, stdout, stderr)


def fail(returncode=1, stderr="boom", stdout=""):
    return CommandResult(returncode, stdout, stderr)


def make_policy(tmp_path: Path, trades_content: bytes = b'{"portfolio": {}}', **overrides) -> Policy:
    """Policy with defaults; writes trades.json so its hash matches by default."""
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    (root / "trades.json").write_bytes(trades_content)
    base = {
        "repo_root_hint": "trading-tool",
        "queue_label": "automation-ready",
        "pause_label": "automation-paused",
        "permission_mode": "auto",
        "primary_model": PRIMARY_MODEL,
        "auxiliary_model": AUXILIARY_MODEL,
        "forbidden_model_substring": FORBIDDEN_SUBSTRING,
        "claude_timeout_seconds": 60,
        "max_turns": 100,
        "max_corrections": 2,
        "auto_merge": False,
        "max_issues_per_run": 3,
        "stop_when_queue_empty": True,
        "claude_heartbeat_seconds": 30,
        "idle_sleep_seconds": 1,
        "python_executable": ".venv/Scripts/python.exe",
        "protected_paths": list(PROTECTED_PATHS),
        "protected_trades_hash": hashlib.sha256(trades_content).hexdigest(),
        "max_budget_usd": PER_CALL_BUDGET,
        "total_run_budget_usd": TOTAL_RUN_BUDGET,
    }
    base.update(overrides)
    return Policy.from_dict(base)


def pr_view_json(
    number: int,
    sha: str,
    branch: str,
    body: str | None = None,
    files: tuple[str, ...] = ("trade_tool/instruments.py",),
) -> dict:
    return {
        "number": number,
        "isDraft": True,
        "state": "OPEN",
        "title": "Test PR",
        "body": body if body is not None else f"Closes #{number}\n\nverdict: APPROVE",
        "headRefName": branch,
        "headRefOid": sha,
        "url": f"https://github.com/owner/trading-tool/pull/{number}",
        "files": [{"path": p} for p in files],
    }


def pr_list_entry(
    number: int, branch: str, sha: str, body: str | None = None, is_draft: bool = True
) -> dict:
    return {
        "number": number,
        "isDraft": is_draft,
        "state": "OPEN",
        "title": "Test PR",
        "body": body if body is not None else f"Closes #{number}\n\nverdict: APPROVE",
        "headRefName": branch,
        "headRefOid": sha,
    }


def issue_json(number, title="Fix the thing", body="Please implement it.", labels=("automation-ready",)):
    return {
        "number": number,
        "title": title,
        "body": body,
        "labels": [{"name": label} for label in labels],
    }


def happy_script(
    root: Path,
    *,
    sha: str = SHA,
    branch: str = "issue-7-test",
    issue_number: int = 7,
    pr_number: int = 7,
    n_rounds: int = 1,
    merge: bool = False,
    pr_body: str | None = None,
    pr_files: tuple[str, ...] = ("trade_tool/instruments.py",),
) -> dict:
    """Full canned script for a clean startup + issue processing run.

    ``n_rounds`` validation rounds (initial + corrections) each get their own
    canned results, popped in order. ``merge`` adds the merge-gate calls.
    """
    root = Path(root).resolve()
    python = str(root / ".venv" / "Scripts" / "python.exe")
    script = {
        ("git", "rev-parse", "--show-toplevel"): [ok(str(root.resolve()))],
        ("git", "remote", "get-url", "origin"): [
            ok("https://github.com/owner/trading-tool.git")
        ],
        ("git", "status", "--porcelain"): [ok("")] * (1 + n_rounds),
        ("git", "branch", "--show-current"): [ok("main")] + [ok(branch)] * n_rounds,
        ("git", "pull", "--ff-only", "origin", "main"): [ok()] * (1 + int(merge)),
        ("gh", "auth", "status"): [ok()],
        # Slug bootstrap: the only gh call without --repo.
        ("gh", "repo", "view", "--json", "nameWithOwner"): [
            ok('{"nameWithOwner": "owner/trading-tool"}')
        ],
        PAUSE_ISSUE_CMD: [ok("[]")] * 2,
        gh_cmd(
            "issue", "list", "--label", "automation-ready", "--state", "open",
            "--json", "number,title,body,labels",
        ): [
            ok(json.dumps([issue_json(issue_number)])),
            ok("[]"),
        ],
        # V2.2: exact-state revalidation of the selected issue immediately
        # before the Claude invocation.
        gh_cmd(
            "issue", "view", str(issue_number), "--json", "state,labels",
        ): [
            ok(json.dumps(
                {"state": "OPEN", "labels": [{"name": "automation-ready"}]}
            )),
        ],
        ("git", "rev-parse", "--abbrev-ref", "@{u}"): [ok(f"origin/{branch}")] * n_rounds,
        ("git", "rev-parse", "@{u}"): [ok(sha)] * n_rounds,
        ("git", "rev-parse", "HEAD"): [ok(sha)] * (n_rounds + int(merge)),
        gh_cmd(
            "pr", "list", "--state", "open", "--json",
            "number,isDraft,state,title,body,headRefName,headRefOid",
        ): [
            ok(json.dumps([pr_list_entry(pr_number, branch, sha, body=pr_body)]))
        ] * n_rounds,
        gh_cmd(
            "pr", "view", str(pr_number), "--json",
            "number,isDraft,state,headRefName,headRefOid,title,body,url,files",
        ): [ok(json.dumps(pr_view_json(pr_number, sha, branch, body=pr_body, files=pr_files)))]
        * (n_rounds + int(merge)),
        (
            python, "-m", "compileall", "-q",
            str(root / "tools"), str(root / "trade_tool"),
            str(root / "tests"), str(root / "app.py"),
        ): [ok()] * n_rounds,
        (python, "-m", "pytest", "-q"): [ok("916 passed in 1.2s")] * n_rounds,
        ("git", "diff", "main...HEAD"): [ok("+def new_feature(): pass\n")] * n_rounds,
        ("claude",): [ok(CLAUDE_STREAM)] * n_rounds,
    }
    if merge:
        script[gh_cmd("pr", "ready", str(pr_number))] = [ok()]
        script[
            gh_cmd("pr", "view", str(pr_number), "--json", "state,isDraft,headRefOid,headRefName")
        ] = [
            ok(json.dumps(
                {"state": "OPEN", "isDraft": False, "headRefOid": sha, "headRefName": branch}
            ))
        ]
        script[gh_cmd("pr", "merge", str(pr_number), "--merge", "--match-head-commit", sha)] = [
            ok()
        ]
        script[gh_cmd("pr", "view", str(pr_number), "--json", "state")] = [
            ok('{"state": "MERGED"}')
        ]
        script[("git", "switch", "main")] = [ok()]
    return script


def env_script(root: Path) -> dict:
    """The environment-check commands needed by any full run()."""
    root = Path(root).resolve()
    return {
        ("git", "rev-parse", "--show-toplevel"): [ok(str(root))],
        ("git", "remote", "get-url", "origin"): [
            ok("https://github.com/owner/trading-tool.git")
        ],
        ("git", "status", "--porcelain"): [ok("")],
        ("gh", "auth", "status"): [ok()],
        ("gh", "repo", "view", "--json", "nameWithOwner"): [
            ok('{"nameWithOwner": "owner/trading-tool"}')
        ],
    }


def build(
    tmp_path: Path,
    script: dict | None = None,
    *,
    policy: Policy | None = None,
    review=None,
    sleep=None,
    which=None,
    runner=None,
    per_call_budget_usd: float | None = None,
    total_run_budget_usd: float | None = None,
):
    """Construct an orchestrator with fakes; returns (orch, runner, lines, state_dir)."""
    root = tmp_path / "repo"
    root.mkdir(exist_ok=True)
    state_dir = tmp_path / "state"
    fake_runner = runner if runner is not None else FakeCommandRunner(script or {})
    lines: list = []
    orch = Orchestrator(
        root,
        policy if policy is not None else make_policy(tmp_path),
        runner=fake_runner,
        state_dir=state_dir,
        sleep_fn=sleep if sleep is not None else _end_loop_sleep,
        which_fn=which if which is not None else (lambda name: f"/fake/{name}"),
        review_request=review,
        print_fn=lines.append,
        per_call_budget_usd=per_call_budget_usd,
        total_run_budget_usd=total_run_budget_usd,
    )
    return orch, fake_runner, lines, state_dir


def make_review(verdict="APPROVE", sha=SHA, blockers=(), valid=True, reason=""):
    """Fake reviewer; returns (review_fn, calls)."""
    calls = []

    def review_fn(api_key, payload, timeout):
        calls.append((api_key, payload, timeout))
        return reviewer_mod.ReviewResult(
            valid, verdict=verdict, head_sha=sha, blockers=tuple(blockers), reason=reason
        )

    return review_fn, calls


_SHA_IN_PROMPT = re.compile(
    r"PR head SHA \(must be echoed exactly in your response\): ([0-9a-fA-F]{40})"
)


def echoing_review(verdict="CHANGES_REQUESTED", blockers=("fix everything",)):
    """Fake reviewer that echoes the head SHA from the payload it receives.

    The orchestrator requires the reviewer's echoed head SHA to equal the
    validated head, which changes across correction rounds; echoing from the
    prompt keeps every round's review valid. Returns (review_fn, calls).
    """

    calls = []

    def review_fn(api_key, payload, timeout):
        calls.append((api_key, payload, timeout))
        match = _SHA_IN_PROMPT.search(payload["input"])
        head_sha = match.group(1) if match else SHA
        return reviewer_mod.ReviewResult(
            True, verdict=verdict, head_sha=head_sha, blockers=tuple(blockers)
        )

    return review_fn, calls


def _advance_shas(script: dict, shas: tuple) -> None:
    """Override round-N validation results so each round sees a new head SHA."""
    script[("git", "rev-parse", "HEAD")] = [ok(sha) for sha in shas]
    script[("git", "rev-parse", "@{u}")] = [ok(sha) for sha in shas]
    script[
        gh_cmd("pr", "view", "7", "--json",
         "number,isDraft,state,headRefName,headRefOid,title,body,url,files")
    ] = [ok(json.dumps(pr_view_json(7, sha, "issue-7-test"))) for sha in shas]


def merge_calls(runner) -> list:
    """All recorded `gh pr merge` argument lists (anchored or not)."""
    out = []
    for key, _, _ in runner.calls:
        if key[0] == "gh":
            try:
                i = key.index("pr")
            except ValueError:
                continue
            if i + 1 < len(key) and key[i + 1] == "merge":
                out.append(key)
    return out


def read_state(state_dir: Path) -> dict:
    return json.loads((state_dir / "run_state.json").read_text(encoding="utf-8"))


def evidence_map(state_dir: Path) -> dict:
    return {e["check"]: e for e in read_state(state_dir)["evidence"]}


# ===================================================================
# Policy parsing
# ===================================================================

class TestPolicy:
    def test_from_dict_accepts_valid_defaults(self, tmp_path):
        policy = make_policy(tmp_path)
        assert policy.queue_label == "automation-ready"
        assert policy.auto_merge is False
        assert policy.max_corrections == 2
        assert policy.max_issues_per_run == 3
        assert policy.stop_when_queue_empty is True
        assert policy.claude_heartbeat_seconds == 30
        assert policy.primary_model == PRIMARY_MODEL
        assert policy.auxiliary_model == AUXILIARY_MODEL
        assert policy.forbidden_model_substring == FORBIDDEN_SUBSTRING
        assert policy.max_budget_usd == PER_CALL_BUDGET
        assert policy.total_run_budget_usd == TOTAL_RUN_BUDGET
        assert policy.reviewer_model is None

    def test_missing_required_key_rejected(self):
        with pytest.raises(ConfigError, match="missing"):
            Policy.from_dict({})

    def test_wrong_type_rejected(self):
        data = make_policy_d().copy()
        data["max_turns"] = "one hundred"
        with pytest.raises(ConfigError, match="wrong type"):
            Policy.from_dict(data)

    def test_bool_is_not_accepted_as_int(self):
        data = make_policy_d()
        data["max_turns"] = True
        with pytest.raises(ConfigError, match="wrong type"):
            Policy.from_dict(data)

    def test_bad_trades_hash_rejected(self):
        data = make_policy_d()
        data["protected_trades_hash"] = "not-a-hash"
        with pytest.raises(ConfigError, match="64-char hex"):
            Policy.from_dict(data)

    def test_non_positive_timeouts_rejected(self):
        data = make_policy_d()
        data["idle_sleep_seconds"] = 0
        with pytest.raises(ConfigError, match="positive"):
            Policy.from_dict(data)

    def test_max_turns_zero_rejected(self):
        data = make_policy_d()
        data["max_turns"] = 0
        with pytest.raises(ConfigError, match="max_turns"):
            Policy.from_dict(data)

    def test_max_issues_per_run_zero_rejected(self):
        data = make_policy_d()
        data["max_issues_per_run"] = 0
        with pytest.raises(ConfigError, match="max_issues_per_run"):
            Policy.from_dict(data)

    def test_non_positive_heartbeat_rejected(self):
        data = make_policy_d()
        data["claude_heartbeat_seconds"] = 0
        with pytest.raises(ConfigError, match="positive"):
            Policy.from_dict(data)

    def test_bad_protected_paths_rejected(self):
        data = make_policy_d()
        data["protected_paths"] = ["ok", 42]
        with pytest.raises(ConfigError, match="protected_paths"):
            Policy.from_dict(data)

    def test_non_positive_budget_rejected(self):
        data = make_policy_d()
        data["max_budget_usd"] = -5
        with pytest.raises(ConfigError, match="max_budget_usd"):
            Policy.from_dict(data)

    def test_zero_budget_rejected(self):
        data = make_policy_d()
        data["max_budget_usd"] = 0
        with pytest.raises(ConfigError, match="max_budget_usd"):
            Policy.from_dict(data)

    def test_infinite_budget_rejected(self):
        data = make_policy_d()
        data["max_budget_usd"] = float("inf")
        with pytest.raises(ConfigError, match="max_budget_usd"):
            Policy.from_dict(data)

    def test_bool_budget_rejected(self):
        data = make_policy_d()
        data["max_budget_usd"] = True
        with pytest.raises(ConfigError, match="wrong type"):
            Policy.from_dict(data)

    def test_obsolete_budget_ceiling_key_rejected(self):
        # The pre-review flag name must not silently keep working.
        data = make_policy_d()
        data["budget_ceiling"] = 5000
        with pytest.raises(ConfigError, match="obsolete"):
            Policy.from_dict(data)

    def test_optional_overrides_accepted(self):
        data = make_policy_d()
        data["max_budget_usd"] = 5000
        data["total_run_budget_usd"] = 6000
        data["reviewer_model"] = "gpt-4.1-mini"
        policy = Policy.from_dict(data)
        assert policy.max_budget_usd == 5000
        assert policy.total_run_budget_usd == 6000
        assert policy.reviewer_model == "gpt-4.1-mini"

    def test_null_budgets_mean_unlimited(self):
        # V2.2: null caps mean "unlimited by the orchestrator" — the checked-in
        # default has no estimated-price cutoff.
        data = make_policy_d()
        data["max_budget_usd"] = None
        data["total_run_budget_usd"] = None
        policy = Policy.from_dict(data)
        assert policy.max_budget_usd is None
        assert policy.total_run_budget_usd is None

    def test_null_total_run_with_positive_per_call_accepted(self):
        # Independent optionality: per-call-only caps are valid.
        data = make_policy_d()
        data["max_budget_usd"] = 5.0
        data["total_run_budget_usd"] = None
        policy = Policy.from_dict(data)
        assert policy.max_budget_usd == 5.0
        assert policy.total_run_budget_usd is None

    def test_null_per_call_with_positive_total_run_accepted(self):
        # Independent optionality: total-only caps are valid.
        data = make_policy_d()
        data["max_budget_usd"] = None
        data["total_run_budget_usd"] = 40.0
        policy = Policy.from_dict(data)
        assert policy.max_budget_usd is None
        assert policy.total_run_budget_usd == 40.0

    def test_blank_primary_model_rejected(self):
        data = make_policy_d()
        data["primary_model"] = "   "
        with pytest.raises(ConfigError, match="non-empty"):
            Policy.from_dict(data)

    def test_blank_auxiliary_model_rejected(self):
        data = make_policy_d()
        data["auxiliary_model"] = ""
        with pytest.raises(ConfigError, match="non-empty"):
            Policy.from_dict(data)

    def test_blank_forbidden_substring_rejected(self):
        data = make_policy_d()
        data["forbidden_model_substring"] = "  "
        with pytest.raises(ConfigError, match="non-empty"):
            Policy.from_dict(data)

    def test_primary_model_containing_forbidden_substring_rejected(self):
        data = make_policy_d()
        data["primary_model"] = "deepseek-v4-flash"
        with pytest.raises(ConfigError, match="forbidden"):
            Policy.from_dict(data)

    def test_auxiliary_model_containing_forbidden_substring_rejected(self):
        data = make_policy_d()
        data["auxiliary_model"] = "flash-pro"
        with pytest.raises(ConfigError, match="forbidden"):
            Policy.from_dict(data)

    def test_forbidden_substring_check_is_case_insensitive(self):
        data = make_policy_d()
        data["primary_model"] = "deepseek-v4-Flash"
        with pytest.raises(ConfigError, match="forbidden"):
            Policy.from_dict(data)

    def test_missing_model_key_rejected(self):
        data = make_policy_d()
        del data["primary_model"]
        with pytest.raises(ConfigError, match="missing"):
            Policy.from_dict(data)

    def test_omitted_budgets_mean_unlimited(self):
        # V2.2: omitted budget keys default to "unlimited by the orchestrator".
        data = make_policy_d()
        del data["max_budget_usd"]
        del data["total_run_budget_usd"]
        policy = Policy.from_dict(data)
        assert policy.max_budget_usd is None
        assert policy.total_run_budget_usd is None

    def test_total_run_budget_non_positive_rejected(self):
        data = make_policy_d()
        data["total_run_budget_usd"] = 0
        with pytest.raises(ConfigError, match="total_run_budget_usd"):
            Policy.from_dict(data)

    def test_total_run_budget_infinite_rejected(self):
        data = make_policy_d()
        data["total_run_budget_usd"] = float("inf")
        with pytest.raises(ConfigError, match="total_run_budget_usd"):
            Policy.from_dict(data)

    def test_per_call_exceeding_total_run_rejected(self):
        data = make_policy_d()
        data["max_budget_usd"] = 50.0
        data["total_run_budget_usd"] = 10.0
        with pytest.raises(ConfigError, match="must not exceed"):
            Policy.from_dict(data)

    def test_load_policy_from_file(self, tmp_path):
        path = tmp_path / "policy.json"
        path.write_text(json.dumps(make_policy_d()), encoding="utf-8")
        policy = load_policy(path)
        assert policy.queue_label == "automation-ready"

    def test_load_policy_missing_file(self, tmp_path):
        with pytest.raises(ConfigError, match="cannot read"):
            load_policy(tmp_path / "nope.json")

    def test_load_policy_corrupt_json(self, tmp_path):
        path = tmp_path / "policy.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(ConfigError, match="malformed"):
            load_policy(path)


def make_policy_d() -> dict:
    """Plain dict of valid policy values (no file IO)."""
    return {
        "repo_root_hint": "trading-tool",
        "queue_label": "automation-ready",
        "pause_label": "automation-paused",
        "permission_mode": "auto",
        "primary_model": PRIMARY_MODEL,
        "auxiliary_model": AUXILIARY_MODEL,
        "forbidden_model_substring": FORBIDDEN_SUBSTRING,
        "claude_timeout_seconds": 60,
        "max_turns": 100,
        "max_corrections": 2,
        "auto_merge": False,
        "max_issues_per_run": 3,
        "stop_when_queue_empty": True,
        "claude_heartbeat_seconds": 30,
        "idle_sleep_seconds": 1,
        "python_executable": ".venv/Scripts/python.exe",
        "protected_paths": list(PROTECTED_PATHS),
        "protected_trades_hash": "ab" * 32,
        "max_budget_usd": PER_CALL_BUDGET,
        "total_run_budget_usd": TOTAL_RUN_BUDGET,
    }


# ===================================================================
# Redaction
# ===================================================================

class TestRedact:
    def test_github_token_redacted(self):
        assert "gho_" not in reviewer_mod.redact("token gho_AbCdEfGhIjKlM123456789")

    def test_openai_key_redacted(self):
        out = reviewer_mod.redact("key sk-proj-abcdefghijklmnopqrstuvwxyz123456")
        assert "sk-proj" not in out
        assert "[REDACTED]" in out

    def test_bearer_redacted(self):
        out = reviewer_mod.redact("Authorization: Bearer abcdefghijklmnop")
        assert "Bearer abcdefghijklmnop" not in out
        assert "[REDACTED]" in out

    def test_key_equals_value_redacted(self):
        out = reviewer_mod.redact("OPENAI_API_KEY=sk-super-secret-value-12345")
        assert "super-secret" not in out
        assert "[REDACTED]" in out

    def test_quoted_json_values_not_corrupted(self):
        original = json.dumps({"api_key": "secret-value", "token": "t-123"})
        out = reviewer_mod.redact(original)
        # Redaction must not match quoted values, so the JSON stays valid.
        assert json.loads(out) == json.loads(original)

    def test_plain_word_not_redacted(self):
        assert "api_key" in reviewer_mod.redact("the api_key is a concept, not a value")

    def test_authorization_header_redacted(self):
        out = reviewer_mod.redact("Authorization: abcdefghijklmnopqrst")
        assert "[REDACTED]" in out


# ===================================================================
# State machine
# ===================================================================

class TestRunStateTransitions:
    def test_blocked_reachable_from_every_non_terminal_state(self):
        for state in RunState:
            if state in TERMINAL_STATES:
                continue
            assert RunState.BLOCKED in TRANSITIONS[state], state

    def test_terminal_states_absorb(self):
        assert TRANSITIONS[RunState.READY_FOR_HUMAN] == frozenset()
        assert TRANSITIONS[RunState.BLOCKED] == frozenset()

    def test_merged_loops_to_selecting(self):
        assert RunState.SELECTING in TRANSITIONS[RunState.MERGED]

    def test_illegal_transition_raises(self, tmp_path):
        orch, _, _, state_dir = build(tmp_path, {})
        orch.fs.ensure_dirs()
        orch._transition(RunState.SELECTING)
        with pytest.raises(StateTransitionError):
            orch._transition(RunState.MERGED)

    def test_happy_path_chain_is_legal(self):
        chain = [
            RunState.IDLE, RunState.STARTING, RunState.SELECTING, RunState.SYNCING,
            RunState.INVOKING_CLAUDE, RunState.VALIDATING, RunState.REVIEWING,
            RunState.MERGE_GATING, RunState.READY_FOR_HUMAN,
        ]
        for current, nxt in zip(chain, chain[1:]):
            assert nxt in TRANSITIONS[current], (current, nxt)


# ===================================================================
# FsAdapter
# ===================================================================

class TestFsAdapter:
    def test_ensure_and_lock_exclusive(self, tmp_path):
        fs = FsAdapter(tmp_path / "state")
        fs.ensure_dirs()
        assert fs.state_dir.is_dir()
        fs.acquire_lock()
        with pytest.raises(LockError):
            fs.acquire_lock()
        fs.release_lock()
        fs.acquire_lock()  # released: lockable again
        fs.release_lock()

    def test_atomic_write_no_tmp_left(self, tmp_path):
        fs = FsAdapter(tmp_path / "state")
        fs.ensure_dirs()
        target = tmp_path / "state" / "run_state.json"
        fs.atomic_write_text(target, '{"a": 1}')
        assert not (tmp_path / "state" / "run_state.json.tmp").exists()
        fs.atomic_write_text(target, '{"a": 2}')
        assert json.loads(target.read_text(encoding="utf-8")) == {"a": 2}

    def test_read_json_missing_returns_none(self, tmp_path):
        fs = FsAdapter(tmp_path / "state")
        assert fs.read_json(tmp_path / "state" / "run_state.json") is None

    def test_read_json_malformed_raises_state_error(self, tmp_path):
        fs = FsAdapter(tmp_path / "state")
        fs.ensure_dirs()
        target = tmp_path / "state" / "run_state.json"
        target.write_text("{oops", encoding="utf-8")
        with pytest.raises(StateError):
            fs.read_json(target)

    def test_sha256_deterministic(self, tmp_path):
        fs = FsAdapter(tmp_path / "state")
        target = tmp_path / "blob.bin"
        target.write_bytes(b"hello world")
        assert fs.sha256_file(target) == hashlib.sha256(b"hello world").hexdigest()


# ===================================================================
# Reviewer module
# ===================================================================

class TestReviewer:
    def test_build_payload_redacts_fragments(self):
        payload = reviewer_mod.build_payload(
            issue_number=7,
            issue_title="Fix it",
            issue_body="Use key gho_AbCdEfGhIjKlM123456789 in the report",
            pr_number=42,
            pr_title="PR",
            pr_url="https://github.com/owner/trading-tool/pull/42",
            head_sha=SHA,
            diff="+change",
            evidence=[{"check": "x", "passed": True, "detail": "ok"}],
            claude_md="# Instructions",
            architecture="## 4. Absolute Safety Rules\nsafe",
            model="gpt-4.1-mini",
        )
        assert payload["model"] == "gpt-4.1-mini"
        assert "gho_AbCdEfGhIjKlM123456789" not in payload["input"]
        assert "[REDACTED]" in payload["input"]
        assert "sk-" not in json.dumps(payload)

    def test_build_payload_default_model(self):
        payload = reviewer_mod.build_payload(
            issue_number=1, issue_title="t", issue_body="b", pr_number=2,
            pr_title="p", pr_url="u", head_sha=SHA, diff="",
            evidence=[], claude_md="", architecture="",
        )
        assert payload["model"] == reviewer_mod.REVIEWER_MODEL

    def test_extract_safety_and_workflow(self):
        doc = (
            "intro\n## 4. Absolute Safety Rules\nrule one\n## 34. Development Workflow\nstep a\n"
            "## 99. Other\nrest"
        )
        out = reviewer_mod.extract_safety_and_workflow(doc)
        assert "## 4. Absolute Safety Rules" in out
        assert "## 34. Development Workflow" in out
        assert "Other" not in out

    def test_extract_missing_sections_empty(self):
        assert reviewer_mod.extract_safety_and_workflow("nothing here") == ""

    def test_parse_output_text_happy(self):
        body = {
            "output_text": json.dumps(
                {"verdict": "APPROVE", "head_sha": SHA, "blockers": [], "summary": "ok"}
            )
        }
        result = reviewer_mod.parse_review_response(body)
        assert result.valid and result.verdict == "APPROVE"
        assert result.head_sha == SHA

    def test_parse_nested_output_blocks(self):
        body = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {"verdict": "CHANGES_REQUESTED", "head_sha": SHA,
                                 "blockers": ["fix x"], "summary": "s"}
                            ),
                        }
                    ],
                }
            ]
        }
        result = reviewer_mod.parse_review_response(body)
        assert result.valid and result.verdict == "CHANGES_REQUESTED"
        assert result.blockers == ("fix x",)

    def test_parse_missing_verdict_invalid(self):
        result = reviewer_mod.parse_review_response(
            {"output_text": json.dumps({"head_sha": SHA, "blockers": []})}
        )
        assert not result.valid

    def test_parse_unknown_verdict_invalid(self):
        result = reviewer_mod.parse_review_response(
            {"output_text": json.dumps({"verdict": "MAYBE", "head_sha": SHA})}
        )
        assert not result.valid

    def test_parse_missing_head_sha_invalid(self):
        result = reviewer_mod.parse_review_response(
            {"output_text": json.dumps({"verdict": "APPROVE", "head_sha": ""})}
        )
        assert not result.valid

    def test_parse_garbage_invalid(self):
        result = reviewer_mod.parse_review_response({"output_text": "not json at all"})
        assert not result.valid

    def test_parse_non_dict_body_invalid(self):
        assert not reviewer_mod.parse_review_response([1, 2, 3]).valid


class FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, payload: bytes):
        self._payload = payload
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        return FakeResponse(self._payload)


class TestRequestReview:
    def test_success_sends_authorization_and_parses(self):
        body = {"output_text": json.dumps(
            {"verdict": "APPROVE", "head_sha": SHA, "blockers": [], "summary": "ok"}
        )}
        opener = FakeOpener(json.dumps(body).encode("utf-8"))
        result = reviewer_mod.request_review("sk-test-key-abcdefghijklm", {}, opener=opener)
        assert result.valid and result.verdict == "APPROVE"
        request, _ = opener.requests[0]
        assert request.get_header("Authorization") == "Bearer sk-test-key-abcdefghijklm"
        assert request.full_url == reviewer_mod.API_URL

    def test_transport_failure_is_invalid_never_approval(self):
        def opener(request, timeout=None):
            raise urllib.error.URLError("connection refused")

        result = reviewer_mod.request_review("sk-test-key-abcdefghijklm", {}, opener=opener)
        assert not result.valid
        assert "URLError" in result.reason

    def test_http_error_is_invalid(self):
        def opener(request, timeout=None):
            raise urllib.error.HTTPError("url", 429, "rate", None, None)

        result = reviewer_mod.request_review("sk-test-key-abcdefghijklm", {}, opener=opener)
        assert not result.valid

    def test_timeout_is_invalid(self):
        def opener(request, timeout=None):
            raise TimeoutError("timed out")

        result = reviewer_mod.request_review("sk-test-key-abcdefghijklm", {}, opener=opener)
        assert not result.valid
        assert "TimeoutError" in result.reason

    def test_malformed_body_is_invalid(self):
        opener = FakeOpener(b"<html>gateway error</html>")
        result = reviewer_mod.request_review("sk-test-key-abcdefghijklm", {}, opener=opener)
        assert not result.valid


# ===================================================================
# Adapters
# ===================================================================

class TestAdapters:
    def test_git_adapter_builds_git_args_and_passes_cwd(self, tmp_path):
        runner = FakeCommandRunner({("git", "branch", "--show-current"): [ok("main")]})
        git = GitAdapter(runner, tmp_path)
        result = git.run("branch", "--show-current")
        assert result.stdout == "main"
        key, cwd, _ = runner.calls[0]
        assert key == ("git", "branch", "--show-current")
        assert cwd == str(tmp_path)

    def test_gh_adapter_builds_gh_args(self):
        runner = FakeCommandRunner({("gh", "auth", "status"): [ok()]})
        gh = GhAdapter(runner)
        assert gh.run("auth", "status").ok()
        assert runner.calls[0][0] == ("gh", "auth", "status")

    def test_gh_adapter_anchored_with_repo_and_cwd(self, tmp_path):
        runner = FakeCommandRunner(
            {
                ("gh", "pr", "list", "--state", "open", "--repo", "owner/trading-tool"): [ok()],
            }
        )
        gh = GhAdapter(runner, repo_root=tmp_path, repo_slug="owner/trading-tool")
        assert gh.run("pr", "list", "--state", "open").ok()
        key, cwd, _ = runner.calls[0]
        assert key == ("gh", "pr", "list", "--state", "open", "--repo", "owner/trading-tool")
        assert cwd == str(tmp_path)

    def test_gh_adapter_auth_and_api_never_carry_repo_flag(self, tmp_path):
        runner = FakeCommandRunner(
            {
                ("gh", "auth", "status"): [ok()],
                ("gh", "api", "repos/owner/trading-tool/labels/automation-paused"): [fail(1)],
            }
        )
        gh = GhAdapter(runner, repo_root=tmp_path, repo_slug="owner/trading-tool")
        gh.run("auth", "status")
        gh.run("api", "repos/owner/trading-tool/labels/automation-paused")
        for key, cwd, _ in runner.calls:
            assert "--repo" not in key, key
            assert cwd == str(tmp_path)

    def test_gh_adapter_no_repo_flag_before_slug_known(self, tmp_path):
        runner = FakeCommandRunner(
            {("gh", "pr", "list", "--state", "open"): [ok()]}
        )
        gh = GhAdapter(runner, repo_root=tmp_path)  # slug not resolved yet
        gh.run("pr", "list", "--state", "open")
        assert runner.calls[0][0] == ("gh", "pr", "list", "--state", "open")

    def test_timeout_propagates_to_runner(self, tmp_path):
        runner = FakeCommandRunner({("gh", "pr", "view", "7", "--json", "state"): [ok()]})
        gh = GhAdapter(runner)
        gh.run("pr", "view", "7", "--json", "state", timeout=12)
        assert runner.calls[0][2] == 12

    def test_runner_timeout_wraps_as_command_timeout(self, tmp_path):
        git = GitAdapter(RaisingRunner(CommandTimeoutError("timeout")), tmp_path)
        with pytest.raises(CommandTimeoutError):
            git.run("status", "--porcelain")

    def test_runner_error_wraps_as_command_error(self, tmp_path):
        runner = RaisingRunner(CommandError("cannot run git"))
        git = GitAdapter(runner, tmp_path)
        with pytest.raises(CommandError):
            git.run("status", "--porcelain")

    def test_command_error_is_automation_error(self):
        assert issubclass(CommandError, Exception)
        assert issubclass(CommandTimeoutError, Exception)

    def test_subprocess_runner_is_injectable_directly(self, tmp_path):
        # Constructor only: real subprocesses are never invoked in tests.
        runner = SubprocessRunner()
        assert runner is not None

    def test_long_runner_terminates_child_on_keyboard_interrupt(self, monkeypatch):
        class FakeProcess:
            returncode = None

            def __init__(self):
                self.terminated = False
                self.killed = False
                self.communicate_calls = 0

            def communicate(self, timeout=None):
                self.communicate_calls += 1
                if self.communicate_calls == 1:
                    raise KeyboardInterrupt
                self.returncode = 130
                return "", ""

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.killed = True

        fake = FakeProcess()
        monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: fake)
        runner = SubprocessRunner()
        with pytest.raises(KeyboardInterrupt):
            runner.run_with_heartbeat(
                ["claude", "-p", "x"],
                timeout=60,
                heartbeat_seconds=1,
                heartbeat=lambda elapsed: None,
            )
        assert fake.terminated is True
        assert fake.communicate_calls >= 2


# ===================================================================
# Parse helpers
# ===================================================================

class TestParseHelpers:
    @pytest.mark.parametrize(
        "body",
        [
            "Closes #15\n\nverdict: APPROVE",
            "Closes #14\n\nIndependent trading-reviewer: APPROVE (22 focused tests)",
            "**Independent trading-reviewer:** `APPROVE` (full suite green)",
        ],
    )
    def test_trading_reviewer_approve_forms(self, body):
        assert _trading_reviewer_verdict(body) == "APPROVE"

    @pytest.mark.parametrize(
        "body",
        [
            "Independent trading-reviewer: not APPROVE",
            "verdict: APPROVE or BLOCKED",
            "looks good, approved by hand",
            "Reviewer verdict\nNo structured result here",
            "verdict: APPROVE\nIndependent trading-reviewer: BLOCKED",
        ],
    )
    def test_trading_reviewer_rejects_negative_conflicting_or_ambiguous(self, body):
        assert _trading_reviewer_verdict(body) is None

    def test_trading_reviewer_non_approve_verdict_is_extracted(self):
        assert _trading_reviewer_verdict(
            "Independent trading-reviewer: CHANGES_REQUESTED"
        ) == "CHANGES_REQUESTED"

    def test_parse_pr_list_happy(self):
        result = ok(json.dumps([pr_list_entry(7, "issue-7-test", SHA)]))
        prs = _parse_pr_list(result)
        assert len(prs) == 1 and prs[0]["number"] == 7

    def test_parse_pr_list_non_json(self):
        with pytest.raises(Exception, match="non-JSON"):
            _parse_pr_list(fail(0, stdout="nope"))

    def test_parse_pr_list_bad_record(self):
        with pytest.raises(Exception, match="malformed"):
            _parse_pr_list(ok(json.dumps([{"number": "seven"} ])))

    def test_parse_pr_view_happy(self):
        pr = _parse_pr_view(ok(json.dumps(pr_view_json(7, SHA, "issue-7-test"))))
        assert pr.number == 7 and pr.head_sha == SHA
        assert pr.files == ("trade_tool/instruments.py",)

    def test_parse_pr_view_missing_files(self):
        data = pr_view_json(7, SHA, "issue-7-test")
        del data["files"]
        with pytest.raises(Exception, match="malformed"):
            _parse_pr_view(ok(json.dumps(data)))

    def test_parse_claude_stream_success(self):
        stream = _parse_claude_stream(CLAUDE_STREAM)
        assert stream.ok
        assert stream.session_id == "sess_abc123"
        assert stream.total_cost_usd == 0.42
        assert stream.num_turns == 3

    def test_parse_claude_stream_garbage(self):
        stream = _parse_claude_stream("plain text, no JSON")
        assert not stream.ok
        assert "non-JSON line" in stream.reason

    def test_parse_claude_stream_non_json_line(self):
        stream = _parse_claude_stream(
            '{"type":"system","subtype":"init","session_id":"s"}\nnot json\n'
        )
        assert not stream.ok
        assert "non-JSON line" in stream.reason

    def test_parse_claude_stream_result_error_rejected(self):
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"error","is_error":true,'
            '"session_id":"s","total_cost_usd":0.1,"num_turns":1}\n'
        )
        assert not stream.ok
        assert "reported an error" in stream.reason

    def test_parse_claude_stream_missing_result_rejected(self):
        stream = _parse_claude_stream(
            '{"type":"system","subtype":"init","session_id":"s"}\n'
        )
        assert not stream.ok
        assert "no result event" in stream.reason

    def test_parse_claude_stream_truncated_rejected(self):
        # Truncated output ends before the final result event.
        stream = _parse_claude_stream(
            '{"type":"system","subtype":"init","session_id":"s"}\n'
            '{"type":"assistant","message":{"content":'
            '[{"type":"text","text":"still working"}]}}\n'
        )
        assert not stream.ok
        assert "no result event" in stream.reason

    def test_parse_claude_stream_non_success_subtype_rejected(self):
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"error_guardrail","is_error":false,'
            '"session_id":"s","total_cost_usd":0.0,"num_turns":1}\n'
        )
        assert not stream.ok
        assert "not successful" in stream.reason

    def test_parse_claude_stream_any_error_result_rejects_immediately(self):
        # Even when a later line would be a success, an earlier error result
        # is a fail-closed condition.
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"error","is_error":true,'
            '"session_id":"s","total_cost_usd":0.1,"num_turns":1}\n'
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"s","total_cost_usd":0.2,"num_turns":2}\n'
        )
        assert not stream.ok

    def test_parse_claude_stream_last_success_result_captured(self):
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"sess_first","total_cost_usd":0.1,"num_turns":2}\n'
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"sess_second","total_cost_usd":0.5,"num_turns":7}\n'
        )
        assert stream.ok
        assert stream.session_id == "sess_first"  # first session id seen wins
        assert stream.total_cost_usd == 0.5  # last success result's figures
        assert stream.num_turns == 7

    def test_parse_claude_stream_unknown_extra_fields_lenient(self):
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"s","total_cost_usd":0.3,"num_turns":4,'
            '"some_future_field":{"nested":true}}\n'
        )
        assert stream.ok
        assert stream.total_cost_usd == 0.3

    def test_parse_claude_stream_missing_cost_and_turns_allowed(self):
        stream = _parse_claude_stream(
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"s"}\n'
        )
        assert stream.ok
        assert stream.total_cost_usd is None
        assert stream.num_turns is None

    def test_parse_name_with_owner_happy(self):
        slug = _parse_name_with_owner(ok('{"nameWithOwner": "owner/trading-tool"}'))
        assert slug == "owner/trading-tool"

    def test_parse_name_with_owner_failures_return_none(self):
        assert _parse_name_with_owner(fail(1)) is None
        assert _parse_name_with_owner(ok("not json")) is None
        assert _parse_name_with_owner(ok('{"nameWithOwner": 42}')) is None
        assert _parse_name_with_owner(ok('{"nameWithOwner": ""}')) is None
        assert _parse_name_with_owner(ok("[]")) is None

    @pytest.mark.parametrize(
        "bad",
        [
            '"bad slug"',     # space is not legal in an owner/repo slug
            '"no-slash"',     # missing the owner/repo separator
            '"owner/.."',     # path-traversal segment
            '"owner/../evil"',  # extra slash + traversal
            '"owner/trading-tool/"',  # empty repo part
        ],
    )
    def test_parse_name_with_owner_rejects_unsafe_slugs(self, bad):
        assert _parse_name_with_owner(ok('{"nameWithOwner": ' + bad + "}")) is None


# ===================================================================
# Orchestrator startup / environment
# ===================================================================

class TestOrchestratorStartup:
    def test_missing_tool_fails_before_any_command(self, tmp_path):
        orch, runner, lines, _ = build(
            tmp_path,
            {},
            which=lambda name: None if name == "claude" else f"/fake/{name}",
        )
        assert orch.run(once=True) == 1
        assert runner.calls == []
        assert any("required tools not found" in line for line in lines)

    def test_gh_auth_failure_is_startup_failure(self, tmp_path):
        script = {
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "repo").resolve()))],
            ("git", "remote", "get-url", "origin"): [ok("https://github.com/owner/trading-tool.git")],
            ("git", "status", "--porcelain"): [ok("")],
            ("gh", "auth", "status"): [fail(1, "not logged in")],
        }
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("not authenticated" in line for line in lines)
        assert not (state_dir / "run.lock").exists()

    def test_not_a_git_repo_fails(self, tmp_path):
        script = {
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [
                ok('{"nameWithOwner": "owner/trading-tool"}')
            ],
            ("git", "rev-parse", "--show-toplevel"): [fail(128, "not a git repository")],
            ("git", "remote", "get-url", "origin"): [fail(128, "no remote")],
        }
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("not inside a git checkout" in line for line in lines)

    def test_wrong_repo_fails(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "elsewhere").resolve()))],
            ("git", "remote", "get-url", "origin"): [ok("https://github.com/owner/other-thing.git")],
            ("git", "status", "--porcelain"): [ok("")],
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [
                ok('{"nameWithOwner": "owner/trading-tool"}')
            ],
        }
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("does not match expected repo" in line for line in lines)

    def test_dirty_tree_fails(self, tmp_path):
        script = {
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "repo").resolve()))],
            ("git", "remote", "get-url", "origin"): [ok("https://github.com/owner/trading-tool.git")],
            ("git", "status", "--porcelain"): [ok(" M app.py\n")],
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [
                ok('{"nameWithOwner": "owner/trading-tool"}')
            ],
        }
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("not clean" in line for line in lines)
        assert not (state_dir / "run.lock").exists()

    def test_lock_contention_fails(self, tmp_path):
        orch, runner, lines, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run.lock").mkdir()
        assert orch.run(once=True) == 1
        assert any("lock" in line.lower() for line in lines)

    def test_bootstrap_slug_resolution_failure_is_startup_failure(self, tmp_path):
        script = {
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [
                fail(1, "repository not found")
            ],
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "repo").resolve()))],
            ("git", "remote", "get-url", "origin"): [
                ok("https://github.com/owner/trading-tool.git")
            ],
            ("git", "status", "--porcelain"): [ok("")],
        }
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("repo view failed" in line for line in lines)
        assert not (state_dir / "run.lock").exists()

    @pytest.mark.parametrize(
        "bad_slug",
        [
            "not json",
            "bad slug",
            "no-slash",
            "owner/..",
            "owner/../evil",
            '{"nameWithOwner": 42}',
        ],
    )
    def test_bootstrap_malformed_slug_is_startup_failure(self, tmp_path, bad_slug):
        script = {
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [ok(bad_slug)],
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "repo").resolve()))],
            ("git", "remote", "get-url", "origin"): [
                ok("https://github.com/owner/trading-tool.git")
            ],
            ("git", "status", "--porcelain"): [ok("")],
        }
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 1
        assert any("malformed" in line for line in lines)
        assert not (state_dir / "run.lock").exists()

    def test_clean_startup_takes_lock_and_writes_state(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok("[]")],
        }
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 0
        # The lock is released by _shutdown, so a fresh acquisition succeeds.
        orch.fs.acquire_lock()
        orch.fs.release_lock()
        data = read_state(state_dir)
        assert data["stage"] == "idle"
        assert data["run_id"] == orch.run_id


# ===================================================================
# gh anchoring
# ===================================================================

class TestGhAnchoring:
    def test_every_gh_call_anchored_and_run_from_repo_root(self, tmp_path):
        """Finding 5: launched from any directory, every gh call after the
        bootstrap carries `--repo <slug>` and cwd == the repository root."""
        # The orchestrator is "launched" from tmp_path while the repo lives
        # under tmp_path/repo — a different directory.
        root = tmp_path / "repo"
        root.mkdir(exist_ok=True)
        runner = FakeCommandRunner(happy_script(root))
        orch = Orchestrator(
            root,
            make_policy(tmp_path),
            runner=runner,
            state_dir=tmp_path / "state",
            sleep_fn=_end_loop_sleep,
            which_fn=lambda name: f"/fake/{name}",
        )
        assert orch.run(once=True) == 0

        gh_calls = [c for c in runner.calls if c[0][0] == "gh"]
        assert gh_calls  # the run really used gh
        for key, cwd, _ in gh_calls:
            assert cwd == str(root.resolve())
            if key[1:3] == ("repo", "view"):
                # Bootstrap: the one unanchored gh call (no --repo).
                assert key == ("gh", "repo", "view", "--json", "nameWithOwner")
            elif key[1] in ("auth", "api"):
                # auth/api never carry --repo (api uses concrete endpoints).
                assert "--repo" not in key, key
            else:
                assert key[-2:] == ("--repo", "owner/trading-tool"), key

    def test_exact_gh_argv_forms(self, tmp_path, monkeypatch):
        """The exact argv the adapter builds, verbatim (new finding on
        `--repo` placement): appended at the END, auth/api exempt, api uses a
        concrete endpoint — all with cwd == the repository root."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        orch, runner, _, _ = build(
            tmp_path, script,
            policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0

        expected = {
            gh_cmd("pr", "list", "--state", "open", "--json",
                   "number,isDraft,state,title,body,headRefName,headRefOid"),
            gh_cmd("issue", "list", "--label", "automation-ready", "--state", "open",
                   "--json", "number,title,body,labels"),
            gh_cmd("pr", "view", "7", "--json",
                   "number,isDraft,state,headRefName,headRefOid,title,body,url,files"),
            gh_cmd("pr", "ready", "7"),
            gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA),
            gh_cmd("pr", "view", "7", "--json", "state,isDraft,headRefOid,headRefName"),
            ("gh", "auth", "status"),
            PAUSE_ISSUE_CMD,
            ("gh", "repo", "view", "--json", "nameWithOwner"),
        }
        recorded = {c[0] for c in runner.calls}
        assert expected <= recorded, f"missing: {expected - recorded}"

        # Every gh call runs from the repository root.
        root = (tmp_path / "repo").resolve()
        for key, cwd, _ in runner.calls:
            if key[0] == "gh":
                assert cwd == str(root)
        # The anchored forms carry --repo exactly once, at the end.
        for key in recorded:
            if key[0] == "gh" and key[1] not in ("auth", "api", "repo"):
                assert key[-2:] == ("--repo", "owner/trading-tool"), key
                assert "--repo" not in key[:-2], key

    def test_anchored_commands_never_hardcode_repo_positionally(self, tmp_path):
        """The repo slug only ever appears as the `--repo` flag value or
        inside the concrete `gh api` endpoint — never as a positional."""
        root = tmp_path / "repo"
        root.mkdir(exist_ok=True)
        runner = FakeCommandRunner(happy_script(root))
        orch = Orchestrator(
            root,
            make_policy(tmp_path),
            runner=runner,
            state_dir=tmp_path / "state",
            sleep_fn=_end_loop_sleep,
            which_fn=lambda name: f"/fake/{name}",
        )
        assert orch.run(once=True) == 0
        for key, _, _ in runner.calls:
            if key[0] != "gh":
                continue
            if key[1:3] == ("repo", "view") or key[1] == "auth":
                continue  # unanchored by design
            assert "owner/trading-tool" not in key[3:-2], key


# ===================================================================
# Queue selection
# ===================================================================

class TestQueueSelection:
    def test_selects_lowest_numbered_issue(self, tmp_path):
        script = {
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([issue_json(9), issue_json(3)]))],
        }
        orch, runner, _, _ = build(tmp_path, script)
        orch.gh.repo_slug = "owner/trading-tool"  # what startup resolves
        issue, status = orch._select_issue()
        assert status == "selected"
        assert issue.number == 3
        assert issue.title == "Fix the thing"

    def test_issue_without_queue_label_not_selected(self, tmp_path):
        script = {
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([issue_json(5, labels=("other-label",))]))],
        }
        orch, runner, _, _ = build(tmp_path, script)
        orch.gh.repo_slug = "owner/trading-tool"
        issue, status = orch._select_issue()
        assert issue is None and status == "empty"

    def test_empty_queue(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok("[]")],
        }
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(once=True) == 0
        assert any("no queued issue" in line for line in lines)

    def test_existing_pause_label_without_open_pause_issue_does_not_pause(self, tmp_path):
        """The label definition may exist forever; only labelled open issues pause."""
        script = {
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([issue_json(4)]))],
        }
        orch, runner, _, _ = build(tmp_path, script)
        orch.gh.repo_slug = "owner/trading-tool"
        issue, status = orch._select_issue()
        assert status == "selected" and issue.number == 4

    def test_pause_query_failure_blocks_instead_of_guessing(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [fail(1, "GitHub unavailable")],
        }
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"

    def test_malformed_issue_list_blocks_run(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [fail(0, stdout="not json")],
        }
        orch, runner, _, _ = build(tmp_path, script)
        assert orch.run(once=True) == 2

    def test_bad_issue_record_blocks_run(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([{"number": "seven", "title": "x", "body": "y"}]))],
        }
        orch, runner, _, _ = build(tmp_path, script)
        assert orch.run(once=True) == 2

    def test_pause_file_stops_new_work(self, tmp_path):
        root = tmp_path / "repo"
        orch, runner, lines, state_dir = build(tmp_path, env_script(root))
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "PAUSE").write_text("hold", encoding="utf-8")
        assert orch.run(once=True) == 0
        assert any("PAUSE" in line for line in lines)
        assert all(c[0][0] != "claude" for c in runner.calls)

    def test_pause_label_stops_new_work(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok('[{"number": 999}]')],
        }
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(once=True) == 0
        assert any("automation-paused" in line for line in lines)

    def test_continuous_loop_sleeps_between_idle_cycles(self, tmp_path):
        sleeps = []

        def sleep_fn(seconds):
            sleeps.append(seconds)
            raise _EndLoop()

        root = tmp_path / "repo"
        orch, runner, _, _ = build(
            tmp_path,
            {
                **env_script(root),
                PAUSE_ISSUE_CMD: [ok("[]"), ok("[]")],
                gh_cmd(
                    "issue", "list", "--label", "automation-ready", "--state", "open",
                    "--json", "number,title,body,labels",
                ): [ok("[]"), ok("[]")],
            },
            policy=make_policy(tmp_path, stop_when_queue_empty=False),
            sleep=sleep_fn,
        )
        with pytest.raises(_EndLoop):
            orch.run(once=False)
        assert sleeps == [1]  # idle_sleep_seconds from policy

    def test_run_stops_after_configured_issue_limit(self, tmp_path, monkeypatch):
        orch, runner, lines, _ = build(
            tmp_path,
            {},
            policy=make_policy(tmp_path, max_issues_per_run=3),
        )
        orch.fs.ensure_dirs()
        selected = []

        def select_issue():
            number = len(selected) + 1
            selected.append(number)
            return Issue(number, f"Issue {number}", "body"), "selected"

        def process_issue(issue):
            orch.state["issue_number"] = issue.number
            orch.state["stage"] = RunState.MERGED.value

        from tools.automation.orchestrator import Issue

        monkeypatch.setattr(orch, "_select_issue", select_issue)
        monkeypatch.setattr(orch, "_process_issue", process_issue)
        monkeypatch.setattr(orch, "_issue_still_queued", lambda number: True)
        orch._loop(once=False)
        assert selected == [1, 2, 3]
        assert any("run limit reached: 3/3" in line for line in lines)


# ===================================================================
# V2.2: stale-queue race protection
# ===================================================================

class TestStaleQueueProtection:
    def test_merged_issue_excluded_from_same_run(self, tmp_path):
        # A stale queue-list response that still lists the just-merged issue
        # can never re-select it during the same run: the in-memory merged
        # set excludes it and the run then stops on the (filtered) empty
        # queue without ever invoking Claude again.
        root = tmp_path / "repo"
        script = happy_script(root, merge=True)
        script[
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            )
        ] = [ok(json.dumps([issue_json(7)]))] * 2
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True)
        )
        assert orch.run(once=False) == 0
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 1  # never re-invoked for the merged issue
        assert merge_calls(runner) == [
            gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA)
        ]
        assert orch._merged_issue_numbers == {7}
        assert read_state(state_dir)["stage"] == "idle"

    @pytest.mark.parametrize(
        "exact_state",
        [
            {"state": "CLOSED", "labels": [{"name": "automation-ready"}]},
            {"state": "OPEN", "labels": [{"name": "other-label"}]},
        ],
    )
    def test_selected_issue_no_longer_queued_is_skipped_and_reselects(
        self, tmp_path, exact_state
    ):
        # The selected issue changed between list and invoke (closed or
        # de-labelled): skipped WITHOUT BLOCKED, permanently excluded from
        # this run, and the next eligible issue is selected and processed.
        root = tmp_path / "repo"
        script = happy_script(
            root, issue_number=5, pr_body="Closes #5\n\nverdict: APPROVE"
        )
        script[
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            )
        ] = [ok(json.dumps([issue_json(3), issue_json(5)]))] * 2
        script[gh_cmd("issue", "view", "3", "--json", "state,labels")] = [
            ok(json.dumps(exact_state))
        ]
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=False) == 0
        views = [c[0] for c in runner.calls if c[0][:3] == gh_cmd("issue", "view")[:3]]
        assert gh_cmd("issue", "view", "3", "--json", "state,labels") in views
        assert gh_cmd("issue", "view", "5", "--json", "state,labels") in views
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 1
        assert "Run the /work-issue skill for issue 5." in claude_calls[0][2]
        assert orch._revalidated_ineligible == {3}
        assert not any(
            line.strip().startswith("BLOCKED:") or "run BLOCKED:" in line
            for line in lines
        )
        data = read_state(state_dir)
        assert data["stage"] == "ready_for_human"
        assert data["issue_number"] == 5
        assert not any(e["check"] == "block" for e in data["evidence"])

    @pytest.mark.parametrize(
        "response",
        [
            ok("not json"),
            ok('{"state": "OPEN"}'),  # missing labels
            ok('{"state": "OPEN", "labels": "not-a-list"}'),
            ok('{"state": 42, "labels": []}'),
            fail(1, "gh boom"),
        ],
    )
    def test_malformed_exact_state_response_blocks(self, tmp_path, response):
        # An ambiguous exact-state response is fail-closed: BLOCK, never a
        # guess, and Claude is never invoked for the unverified issue.
        root = tmp_path / "repo"
        script = happy_script(root)
        script[gh_cmd("issue", "view", "7", "--json", "state,labels")] = [response]
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        assert all(c[0][0] != "claude" for c in runner.calls)
        data = read_state(state_dir)
        assert data["stage"] == "blocked"
        block = [e for e in data["evidence"] if e["check"] == "block"][0]
        assert "revalidation" in block["detail"]
        assert any("BLOCKED" in line for line in lines)


# ===================================================================
# Claude invocation
# ===================================================================

class TestClaudeInvocation:
    def test_heartbeat_is_logged_while_claude_runs(self, tmp_path):
        script = happy_script(tmp_path / "repo")

        class HeartbeatRunner(FakeCommandRunner):
            def run_with_heartbeat(
                self, args, cwd=None, timeout=None, *,
                heartbeat_seconds, heartbeat, env=None
            ):
                key = tuple(str(a) for a in args)
                self.calls.append((key, cwd, timeout))
                self.envs.append(env)
                assert heartbeat_seconds == 30
                heartbeat(30.2)
                results = self._match(key)
                return results.pop(0)

        runner = HeartbeatRunner(script)
        orch, _, lines, _ = build(tmp_path, script, runner=runner)
        assert orch.run(once=True) == 0
        assert any(
            "claude still running (30s elapsed; cumulative spend $0.00)" in line
            for line in lines
        )

    def test_claude_invoked_with_argument_array_no_shell(self, tmp_path):
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 1
        key = claude_calls[0]
        assert key[0] == "claude" and key[1] == "-p"
        assert "Run the /work-issue skill for issue 7." in key[2]
        assert "--permission-mode" in key and "auto" in key
        assert "--output-format" in key and "stream-json" in key
        assert "--verbose" in key
        assert "--max-turns" in key and "100" in key
        assert "--bare" not in key and "--bypassPermissions" not in key

    def test_exact_claude_argv_with_verbose(self, tmp_path):
        """The full documented argv, asserted exactly (finding 3).

        V2.1: `--model <primary>` and `--max-budget-usd <cap>` are always
        present (Pro-only pin + bounded spend; no fallback, never unlimited).
        """
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        assert list(claude_call) == [
            "claude", "-p", "Run the /work-issue skill for issue 7.",
            "--permission-mode", "auto",
            "--output-format", "stream-json",
            "--verbose",
            "--max-turns", "100",
            "--model", PRIMARY_MODEL,
            "--max-budget-usd", _render_budget(PER_CALL_BUDGET),
        ]
        # The runner was given the repository root as cwd and the policy timeout.
        claude_record = [c for c in runner.calls if c[0][0] == "claude"][0]
        assert claude_record[1] == (tmp_path / "repo").resolve()
        assert claude_record[2] == 60

    def test_model_flag_always_present_including_corrections(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(
            verdict="CHANGES_REQUESTED", blockers=("fix the fee bug",)
        )
        approve, _ = echoing_review(verdict="APPROVE")

        def two_stage_review(api_key, payload, timeout):
            if len(calls) == 0:
                return review(api_key, payload, timeout)
            return approve(api_key, payload, timeout)

        script = happy_script(tmp_path / "repo", n_rounds=2)
        _advance_shas(script, (SHA, OTHER_SHA))
        orch, runner, _, _ = build(tmp_path, script, review=two_stage_review)
        assert orch.run(once=True) == 0
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 2  # initial + correction
        for call in claude_calls:
            idx = call.index("--model")
            assert call[idx + 1] == PRIMARY_MODEL
            assert "flash" not in " ".join(call).lower()

    def test_budget_flag_passed_when_configured(self, tmp_path):
        policy = make_policy(
            tmp_path, max_budget_usd=5000, total_run_budget_usd=6000
        )
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"), policy=policy)
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        assert "--max-budget-usd" in claude_call
        assert "5000" in claude_call

    def test_budget_flag_integer_rendered_without_decimal(self, tmp_path):
        policy = make_policy(
            tmp_path, max_budget_usd=5000.0, total_run_budget_usd=6000
        )
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"), policy=policy)
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "5000"

    def test_budget_flag_fractional_budget_rendered(self, tmp_path):
        policy = make_policy(tmp_path, max_budget_usd=1.25)
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"), policy=policy)
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "1.25"

    def test_budget_flag_always_present_never_unlimited(self, tmp_path):
        # V2.1: the flag is mandatory; an unattended run is never unbounded.
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == _render_budget(PER_CALL_BUDGET)
        assert "--set-token-budget" not in claude_call

    def test_session_id_recorded_in_state(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude = read_state(state_dir)["claude"]
        assert claude["session_id"] == "sess_abc123"
        assert claude["total_cost_usd"] == 0.42
        assert claude["num_turns"] == 3

    def test_non_zero_exit_blocks(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [fail(3, stderr="fatal: permission denied")]
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"

    def test_non_zero_exit_reports_useful_tail_not_init_head(self, tmp_path):
        init = '{"type":"system","subtype":"init","tools":["x"]}'
        auth = "Not logged in - Please run /login"
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [fail(1, stdout=init + "\n" + ("x" * 2500) + auth)]
        orch, runner, lines, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        assert any(auth in line for line in lines)
        assert read_state(state_dir)["stage"] == "blocked"

    def test_timeout_blocks(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [fail(0)]  # unused: runner raises instead

        class TimeoutRunner(FakeCommandRunner):
            def run(self, args, cwd=None, timeout=None, env=None):
                key = tuple(str(a) for a in args)
                if key[0] == "claude":
                    raise CommandTimeoutError("claude timed out")
                return super().run(args, cwd=cwd, timeout=timeout, env=env)

        orch, runner, lines, state_dir = build(tmp_path, script, runner=TimeoutRunner(script))
        assert orch.run(once=True) == 2
        assert any("timed out" in line for line in lines)
        assert read_state(state_dir)["stage"] == "blocked"

    def _assert_stream_block(self, tmp_path, stream_text: str, expected: str):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [ok(stream_text)]
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert any(
            expected in e.get("detail", "") for e in read_state(state_dir)["evidence"]
        )

    def test_malformed_stream_output_blocks(self, tmp_path):
        self._assert_stream_block(tmp_path, "no json here", "invalid stream-json")

    def test_non_json_line_blocks(self, tmp_path):
        self._assert_stream_block(
            tmp_path,
            '{"type":"system","subtype":"init","session_id":"s"}\nbroken line\n',
            "non-JSON line",
        )

    def test_error_result_event_blocks(self, tmp_path):
        self._assert_stream_block(
            tmp_path,
            '{"type":"result","subtype":"error","is_error":true,'
            '"session_id":"s","total_cost_usd":0.1,"num_turns":1}\n',
            "reported an error",
        )

    def test_missing_result_event_blocks(self, tmp_path):
        self._assert_stream_block(
            tmp_path,
            '{"type":"system","subtype":"init","session_id":"s"}\n',
            "no result event",
        )

    def test_truncated_stream_blocks(self, tmp_path):
        self._assert_stream_block(
            tmp_path,
            '{"type":"system","subtype":"init","session_id":"s"}\n'
            '{"type":"assistant","message":{"content":[{"type":"text","text":"cut off"}]}}\n',
            "no result event",
        )

    def test_non_success_subtype_blocks(self, tmp_path):
        self._assert_stream_block(
            tmp_path,
            '{"type":"result","subtype":"error_guardrail","is_error":false,'
            '"session_id":"s","total_cost_usd":0.0,"num_turns":1}\n',
            "not successful",
        )

    def test_claude_runner_error_blocks(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [fail(0)]

        class ErrorRunner(FakeCommandRunner):
            def run(self, args, cwd=None, timeout=None, env=None):
                key = tuple(str(a) for a in args)
                if key[0] == "claude":
                    raise CommandError("cannot run claude")
                return super().run(args, cwd=cwd, timeout=timeout, env=env)

        orch, runner, _, _ = build(tmp_path, script, runner=ErrorRunner(script))
        assert orch.run(once=True) == 2


# ===================================================================
# Deterministic validation
# ===================================================================

class TestDeterministicValidation:
    def _run_blocked(self, tmp_path, script, **policy_overrides):
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, **policy_overrides)
        )
        assert orch.run(once=True) == 2
        return state_dir

    def test_all_checks_pass_reaches_ready_for_human(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        checks = evidence_map(state_dir)
        assert read_state(state_dir)["stage"] == "ready_for_human"
        for name in (
            "branch_is_not_main",
            "working_tree_clean",
            "upstream_exists",
            "local_head_matches_upstream",
            "exactly_one_draft_pr",
            "pr_head_ref_matches_branch",
            "pr_head_sha_matches_local",
            "pr_body_has_trading_reviewer_approve",
            "compileall_passes",
            "full_pytest_passes",
            "trades_json_hash_matches",
        ):
            assert name in checks, name
            assert checks[name]["passed"] is True, name
        # report file written
        reports = list((state_dir / "logs").glob("report-*.md"))
        assert len(reports) == 1

    def test_branch_is_main_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("git", "branch", "--show-current")] = [ok("main"), ok("main")]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["branch_is_not_main"]["passed"] is False

    def test_dirty_tree_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("git", "status", "--porcelain")] = [ok(""), ok(" M app.py")]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["working_tree_clean"]["passed"] is False

    def test_no_upstream_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("git", "rev-parse", "--abbrev-ref", "@{u}")] = [
            fail(128, "fatal: no upstream configured for branch")
        ]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["upstream_exists"]["passed"] is False

    def test_upstream_sha_mismatch_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("git", "rev-parse", "@{u}")] = [ok(OTHER_SHA)]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["local_head_matches_upstream"]["passed"] is False

    def test_zero_draft_prs_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[
            gh_cmd("pr", "list", "--state", "open", "--json",
             "number,isDraft,state,title,body,headRefName,headRefOid")
        ] = [ok("[]")]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["exactly_one_draft_pr"]["passed"] is False

    def test_multiple_draft_prs_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        second = pr_list_entry(8, "issue-8-test", SHA)
        second["body"] = "Also closes #7"  # both PRs claim the same issue
        script[
            gh_cmd("pr", "list", "--state", "open", "--json",
             "number,isDraft,state,title,body,headRefName,headRefOid")
        ] = [ok(json.dumps([pr_list_entry(7, "issue-7-test", SHA), second]))]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["exactly_one_draft_pr"]["passed"] is False

    def test_non_draft_pr_not_accepted(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[
            gh_cmd("pr", "list", "--state", "open", "--json",
             "number,isDraft,state,title,body,headRefName,headRefOid")
        ] = [ok(json.dumps([pr_list_entry(7, "issue-7-test", SHA, is_draft=False)]))]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["exactly_one_draft_pr"]["passed"] is False

    def test_pr_head_ref_mismatch_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[
            gh_cmd("pr", "view", "7", "--json",
             "number,isDraft,state,headRefName,headRefOid,title,body,url,files")
        ] = [ok(json.dumps(pr_view_json(7, SHA, "some-other-branch")))]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["pr_head_ref_matches_branch"]["passed"] is False

    def test_pr_head_sha_mismatch_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[
            gh_cmd("pr", "view", "7", "--json",
             "number,isDraft,state,headRefName,headRefOid,title,body,url,files")
        ] = [ok(json.dumps(pr_view_json(7, OTHER_SHA, "issue-7-test")))]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["pr_head_sha_matches_local"]["passed"] is False

    def test_pr_body_missing_verdict_approve_fails(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[
            gh_cmd("pr", "list", "--state", "open", "--json",
             "number,isDraft,state,title,body,headRefName,headRefOid")
        ] = [ok(json.dumps([pr_list_entry(7, "issue-7-test", SHA, body="Closes #7\n\nApproved by hand.")]))]
        script[
            gh_cmd("pr", "view", "7", "--json",
             "number,isDraft,state,headRefName,headRefOid,title,body,url,files")
        ] = [ok(json.dumps(pr_view_json(7, SHA, "issue-7-test", body="Closes #7\n\nApproved by hand.")))]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["pr_body_has_trading_reviewer_approve"]["passed"] is False

    def test_validation_block_preserves_branch_pr_and_head_identity(self, tmp_path):
        script = happy_script(
            tmp_path / "repo", pr_body="Closes #7\n\nApproved by hand."
        )
        state_dir = self._run_blocked(tmp_path, script)
        state = read_state(state_dir)
        assert state["branch"] == "issue-7-test"
        assert state["head_sha"] == SHA
        assert state["pr_number"] == 7

    def test_compileall_failure_fails(self, tmp_path):
        root = (tmp_path / "repo").resolve()
        script = happy_script(tmp_path / "repo")
        python = str(root / ".venv" / "Scripts" / "python.exe")
        script[
            (python, "-m", "compileall", "-q", str(root / "tools"),
             str(root / "trade_tool"), str(root / "tests"), str(root / "app.py"))
        ] = [fail(1, stderr="SyntaxError in app.py")]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["compileall_passes"]["passed"] is False

    def test_pytest_failure_fails(self, tmp_path):
        root = (tmp_path / "repo").resolve()
        script = happy_script(tmp_path / "repo")
        python = str(root / ".venv" / "Scripts" / "python.exe")
        script[(python, "-m", "pytest", "-q")] = [fail(1, stdout="1 failed, 915 passed")]
        state_dir = self._run_blocked(tmp_path, script)
        assert evidence_map(state_dir)["full_pytest_passes"]["passed"] is False

    def test_trades_json_hash_mismatch_fails(self, tmp_path):
        state_dir = self._run_blocked(
            tmp_path, happy_script(tmp_path / "repo"), protected_trades_hash="0" * 64
        )
        assert evidence_map(state_dir)["trades_json_hash_matches"]["passed"] is False


# ===================================================================
# Project-manager review gate
# ===================================================================

class TestReviewerGate:
    def test_reviewer_skipped_without_api_key(self, tmp_path, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        assert evidence_map(state_dir)["project_manager_review"]["passed"] is True
        assert read_state(state_dir)["review"] is None

    def test_invalid_review_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = make_review(valid=False, reason="malformed: no verdict")
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"), review=review)
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert len(calls) == 1

    def test_head_sha_mismatch_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = make_review(verdict="APPROVE", sha=OTHER_SHA)
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"), review=review)
        assert orch.run(once=True) == 2
        assert any(
            "head-SHA mismatch" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )
        assert read_state(state_dir)["review"]["head_sha"] == OTHER_SHA

    def test_reviewer_blocked_verdict_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = make_review(verdict="BLOCKED")
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"), review=review)
        assert orch.run(once=True) == 2

    def test_approve_with_auto_merge_disabled_reaches_ready(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = make_review(verdict="APPROVE", sha=SHA)
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"), review=review)
        assert orch.run(once=True) == 0
        data = read_state(state_dir)
        assert data["stage"] == "ready_for_human"
        assert data["review"]["verdict"] == "APPROVE"

    def test_review_http_failure_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")

        def broken_review(api_key, payload, timeout):
            raise urllib.error.URLError("connection refused")

        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"), review=broken_review)
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"


# ===================================================================
# Correction loop
# ===================================================================

class TestCorrectionLoop:
    def test_one_correction_round_then_approve(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(
            verdict="CHANGES_REQUESTED", blockers=("fix the fee bug", "add a test")
        )
        approve, _ = echoing_review(verdict="APPROVE")

        def two_stage_review(api_key, payload, timeout):
            if len(calls) == 0:
                return review(api_key, payload, timeout)
            return approve(api_key, payload, timeout)

        script = happy_script(tmp_path / "repo", n_rounds=2)
        _advance_shas(script, (SHA, OTHER_SHA))
        orch, runner, _, state_dir = build(tmp_path, script, review=two_stage_review)
        assert orch.run(once=True) == 0
        data = read_state(state_dir)
        assert data["corrections"] == 1
        assert data["stage"] == "ready_for_human"
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 2
        assert "fix the fee bug" in claude_calls[1][2]
        assert "Run the /work-issue skill for issue 7." in claude_calls[1][2]

    def test_corrections_exhausted_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        calls: list = []

        def always_cr(api_key, payload, timeout):
            calls.append(1)
            match = _SHA_IN_PROMPT.search(payload["input"])
            return reviewer_mod.ReviewResult(
                True,
                verdict="CHANGES_REQUESTED",
                head_sha=match.group(1) if match else SHA,
                blockers=(f"new-blocker-{len(calls)}",),  # distinct each round
            )

        script = happy_script(tmp_path / "repo", n_rounds=3)
        _advance_shas(script, (SHA, OTHER_SHA, "ef" * 20))
        orch, runner, _, state_dir = build(tmp_path, script, review=always_cr)
        assert orch.run(once=True) == 2
        data = read_state(state_dir)
        assert data["stage"] == "blocked"
        assert data["corrections"] == 2  # max_corrections reached
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 3  # initial + 2 corrections

    def test_max_corrections_zero_blocks_immediately(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = make_review(verdict="CHANGES_REQUESTED", blockers=("x",))
        orch, runner, _, state_dir = build(
            tmp_path,
            happy_script(tmp_path / "repo"),
            policy=make_policy(tmp_path, max_corrections=0),
            review=review,
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["corrections"] == 0
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 1

    def test_no_progress_head_sha_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(verdict="CHANGES_REQUESTED", blockers=("x",))
        script = happy_script(tmp_path / "repo", n_rounds=2)
        # Both rounds report the same local HEAD: no progress.
        script[("git", "rev-parse", "HEAD")] = [ok(SHA), ok(SHA)]
        script[("git", "rev-parse", "@{u}")] = [ok(SHA), ok(SHA)]
        orch, runner, _, state_dir = build(tmp_path, script, review=review)
        assert orch.run(once=True) == 2
        assert any("no progress" in e.get("detail", "") for e in read_state(state_dir)["evidence"])

    def test_identical_findings_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(blockers=("same finding again",))
        script = happy_script(tmp_path / "repo", n_rounds=3)
        _advance_shas(script, (SHA, OTHER_SHA, "ef" * 20))
        orch, runner, _, state_dir = build(tmp_path, script, review=review)
        assert orch.run(once=True) == 2
        assert any(
            "identical findings" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )


# ===================================================================
# Merge gate
# ===================================================================

class TestMergeGate:
    def test_protected_path_touched_never_merged(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(
            tmp_path / "repo",
            pr_files=("CLAUDE.md", "trade_tool/instruments.py"),
            merge=True,
        )
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        checks = evidence_map(state_dir)
        assert checks["protected_paths_check"]["passed"] is False
        assert read_state(state_dir)["stage"] == "ready_for_human"
        assert merge_calls(runner) == []

    def test_auto_merge_disabled_stops_ready_for_human(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        assert evidence_map(state_dir)["auto_merge"]["passed"] is False
        assert read_state(state_dir)["stage"] == "ready_for_human"
        assert merge_calls(runner) == []

    def test_auto_merge_enabled_without_optional_reviewer_merges(self, tmp_path, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo", merge=True),
            policy=make_policy(tmp_path, auto_merge=True),
        )
        assert orch.run(once=True) == 0
        checks = evidence_map(state_dir)
        assert checks["trading_reviewer_approval"]["passed"] is True
        assert checks["optional_project_manager_approval"]["passed"] is True
        assert checks["merge_completed"]["passed"] is True

    def test_all_gates_pass_merges_with_head_sha_match(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        orch, runner, _, state_dir = build(
            tmp_path,
            happy_script(tmp_path / "repo", merge=True),
            policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        # The loop continues after MERGED and, finding the queue empty, ends
        # back in IDLE — the merge itself is proven by its calls + evidence.
        assert merge_calls(runner) == [
            gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA)
        ]
        keys = [c[0] for c in runner.calls]
        assert gh_cmd("pr", "ready", "7") in keys
        assert ("git", "switch", "main") in keys
        assert ("git", "pull", "--ff-only", "origin", "main") in keys
        assert evidence_map(state_dir)["merge_completed"]["passed"] is True
        assert evidence_map(state_dir)["pr_marked_ready"]["passed"] is True
        assert evidence_map(state_dir)["ready_revalidation"]["passed"] is True

    def test_once_stops_after_merged_issue_even_with_more_queued(self, tmp_path, monkeypatch):
        """--once must stop after the first issue even when it ends MERGED.

        A second, non-empty queue pass must never run: the loop returns right
        after _process_issue when once=True, so issue #9 is never selected,
        claude is invoked exactly once, and queue selection happens once.
        """
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        # A second queue pass would find ANOTHER queued issue.
        script[
            gh_cmd("issue", "list", "--label", "automation-ready", "--state", "open",
             "--json", "number,title,body,labels")
        ] = [ok(json.dumps([issue_json(7), issue_json(9)]))]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        # Issue 7 was merged...
        assert merge_calls(runner) == [
            gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA)
        ]
        assert evidence_map(state_dir)["merge_completed"]["passed"] is True
        # ...but the loop exited before any second queue selection.
        issue_list_calls = [
            c for c in runner.calls
            if c[0][0] == "gh" and "automation-ready" in c[0]
        ]
        assert len(issue_list_calls) == 1
        claude_calls = [c[0] for c in runner.calls if c[0][0] == "claude"]
        assert len(claude_calls) == 1
        assert read_state(state_dir)["issue_number"] == 7

    def test_merge_uses_merge_not_squash_or_rebase(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        orch, runner, _, _ = build(
            tmp_path,
            happy_script(tmp_path / "repo", merge=True),
            policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        assert merge_calls(runner) == [
            gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA)
        ]

    def test_merge_command_binds_reviewed_head_sha(self, tmp_path, monkeypatch):
        """The merge is bound to the reviewed head commit (finding 2)."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        orch, runner, _, _ = build(
            tmp_path,
            happy_script(tmp_path / "repo", merge=True),
            policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        calls = merge_calls(runner)
        assert len(calls) == 1
        argv = calls[0]
        assert "--merge" in argv and "--squash" not in argv and "--rebase" not in argv
        i = argv.index("--match-head-commit")
        assert argv[i + 1] == SHA  # the reviewed, not just current, head

    def test_changed_head_sha_after_review_prevents_merge(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        # Fresh PR view at merge time shows a different head SHA.
        script[
            gh_cmd("pr", "view", "7", "--json",
             "number,isDraft,state,headRefName,headRefOid,title,body,url,files")
        ] = [ok(json.dumps(pr_view_json(7, SHA, "issue-7-test"))),
             ok(json.dumps(pr_view_json(7, OTHER_SHA, "issue-7-test")))]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 0
        checks = evidence_map(state_dir)
        assert checks["head_sha_still_matches"]["passed"] is False
        assert read_state(state_dir)["stage"] == "ready_for_human"
        assert merge_calls(runner) == []
        # The PR is never marked ready when the head changed.
        assert gh_cmd("pr", "ready", "7") not in [c[0] for c in runner.calls]

    def test_merge_command_failure_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[gh_cmd("pr", "merge", "7", "--merge", "--match-head-commit", SHA)] = [
            fail(1, "merge failed")
        ]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"

    def test_pr_ready_failure_blocks(self, tmp_path, monkeypatch):
        """`gh pr ready` failing is BLOCKED, never a silent skip (finding 1)."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[gh_cmd("pr", "ready", "7")] = [fail(1, "cannot mark ready")]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert merge_calls(runner) == []
        assert any("pr ready failed" in e.get("detail", "")
                   for e in read_state(state_dir)["evidence"])

    def test_ready_revalidation_still_draft_blocks(self, tmp_path, monkeypatch):
        """After gh pr ready, GitHub must report the PR as no longer draft."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[
            gh_cmd("pr", "view", "7", "--json", "state,isDraft,headRefOid,headRefName")
        ] = [
            ok(json.dumps(
                {"state": "OPEN", "isDraft": True, "headRefOid": SHA,
                 "headRefName": "issue-7-test"}
            ))
        ]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert evidence_map(state_dir)["ready_revalidation"]["passed"] is False
        assert merge_calls(runner) == []

    def test_ready_revalidation_sha_changed_blocks(self, tmp_path, monkeypatch):
        """Revalidation must re-bind to the reviewed SHA (finding 1)."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[
            gh_cmd("pr", "view", "7", "--json", "state,isDraft,headRefOid,headRefName")
        ] = [
            ok(json.dumps(
                {"state": "OPEN", "isDraft": False, "headRefOid": OTHER_SHA,
                 "headRefName": "issue-7-test"}
            ))
        ]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert evidence_map(state_dir)["ready_revalidation"]["passed"] is False
        assert merge_calls(runner) == []

    def test_ready_revalidation_view_failure_blocks(self, tmp_path, monkeypatch):
        """An unreadable revalidation view fails closed (finding 1)."""
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[
            gh_cmd("pr", "view", "7", "--json", "state,isDraft,headRefOid,headRefName")
        ] = [fail(1, "boom")]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert read_state(state_dir)["stage"] == "blocked"
        assert merge_calls(runner) == []

    def test_github_not_merged_after_merge_blocks(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        script = happy_script(tmp_path / "repo", merge=True)
        script[gh_cmd("pr", "view", "7", "--json", "state")] = [
            ok('{"state": "OPEN"}')
        ]
        orch, runner, _, state_dir = build(
            tmp_path, script, policy=make_policy(tmp_path, auto_merge=True),
            review=make_review(verdict="APPROVE", sha=SHA)[0],
        )
        assert orch.run(once=True) == 2
        assert any("not report" in e.get("detail", "") or "MERGED" in e.get("detail", "")
                   for e in read_state(state_dir)["evidence"])


# ===================================================================
# Durable state / resume
# ===================================================================

class TestStateRecovery:
    def _prior_state(self, state_dir: Path, **overrides) -> dict:
        base = {
            "run_id": "prior-run-0001",
            "stage": "selecting",
            "started_at": "2026-08-14T00:00:00+00:00",
            "updated_at": "2026-08-14T00:00:00+00:00",
            "issue_number": None,
            "head_sha": None,
            "pr_number": None,
            "branch": None,
            "corrections": 0,
            "session_id": None,
            "claude": None,
            "review": None,
            "evidence": [],
            "interrupted": False,
        }
        base.update(overrides)
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(json.dumps(base), encoding="utf-8")
        return base

    def test_fresh_start_writes_idle_state(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, {})
        # Just run the resume machinery without the full loop.
        orch.fs.ensure_dirs()
        orch._resume_or_fresh()
        data = read_state(state_dir)
        assert data["stage"] == "idle"
        assert data["run_id"] == orch.run_id

    def test_unambiguous_pre_issue_resume_continues(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        self._prior_state(state_dir, stage="starting")
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["run_id"] == "prior-run-0001"
        assert read_state(state_dir)["stage"] == "ready_for_human"

    def test_ambiguous_stage_blocks_and_marks_state(self, tmp_path):
        orch, runner, lines, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        self._prior_state(state_dir, stage="validating", issue_number=7)
        assert orch.run(once=True) == 1
        assert read_state(state_dir)["stage"] == "blocked"
        assert any("ambiguous" in line for line in lines)

    def test_unknown_stage_blocks(self, tmp_path):
        orch, runner, lines, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        self._prior_state(state_dir, stage="teleporting")
        assert orch.run(once=True) == 1
        assert read_state(state_dir)["stage"] == "blocked"

    def test_prior_blocked_stops_cleanly(self, tmp_path):
        orch, runner, lines, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        self._prior_state(state_dir, stage="blocked")
        assert orch.run(once=True) == 0
        assert any("BLOCKED" in line for line in lines)

    def test_prior_blocked_with_already_merged_pr_starts_fresh(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[gh_cmd("pr", "view", "7", "--json", "state")] = [
            ok('{"state": "MERGED"}')
        ]
        orch, runner, lines, state_dir = build(tmp_path, script)
        self._prior_state(
            state_dir,
            stage="blocked",
            issue_number=7,
            pr_number=7,
            branch="issue-7-test",
            head_sha=SHA,
        )
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["run_id"] != "prior-run-0001"
        assert any("already merged" in line for line in lines)

    def test_legacy_blocked_closed_issue_without_pr_identity_starts_fresh(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[gh_cmd("issue", "view", "14", "--json", "state")] = [
            ok('{"state": "CLOSED"}')
        ]
        orch, runner, lines, state_dir = build(tmp_path, script)
        self._prior_state(
            state_dir,
            stage="blocked",
            issue_number=14,
            pr_number=None,
            branch=None,
            head_sha=None,
        )
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["run_id"] != "prior-run-0001"
        assert any("blocked issue is already closed" in line for line in lines)

    def test_prior_ready_for_human_with_open_pr_stops(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[gh_cmd("pr", "view", "7", "--json", "state")] = [ok('{"state": "OPEN"}')]
        orch, runner, lines, state_dir = build(tmp_path, script)
        self._prior_state(
            state_dir, stage="ready_for_human", pr_number=7,
            branch="issue-7-test", head_sha=SHA,
        )
        assert orch.run(once=True) == 0
        assert any("human review required" in line for line in lines)

    def test_prior_ready_for_human_merged_pr_starts_fresh(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[gh_cmd("pr", "view", "7", "--json", "state")] = [ok('{"state": "MERGED"}')]
        orch, runner, lines, state_dir = build(tmp_path, script)
        self._prior_state(
            state_dir, stage="ready_for_human", pr_number=7,
            branch="issue-7-test", head_sha=SHA,
        )
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["stage"] == "ready_for_human"
        assert read_state(state_dir)["run_id"] != "prior-run-0001"

    def test_malformed_run_state_marks_blocked(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text("{not json", encoding="utf-8")
        assert orch.run(once=True) == 1
        assert read_state(state_dir)["stage"] == "blocked"

    def test_state_write_is_atomic_no_tmp_left(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        assert not (state_dir / "run_state.json.tmp").exists()


# ===================================================================
# Dry run
# ===================================================================

class TestDryRun:
    def _env_script(self, tmp_path) -> dict:
        return {
            ("git", "rev-parse", "--show-toplevel"): [ok(str((tmp_path / "repo").resolve()))],
            ("git", "remote", "get-url", "origin"): [ok("https://github.com/owner/trading-tool.git")],
            ("git", "status", "--porcelain"): [ok("")],
            ("gh", "auth", "status"): [ok()],
            ("gh", "repo", "view", "--json", "nameWithOwner"): [
                ok('{"nameWithOwner": "owner/trading-tool"}')
            ],
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([issue_json(7)]))],
        }

    def test_dry_run_no_mutation(self, tmp_path):
        orch, runner, lines, state_dir = build(tmp_path, self._env_script(tmp_path))
        assert orch.run(dry_run=True) == 0
        assert any("queued issue: #7" in line for line in lines)
        assert any("dry run: no lock, no state, no mutations" in line for line in lines)
        assert not (state_dir / "run.lock").exists()
        assert not (state_dir / "run_state.json").exists()
        assert all(c[0][0] != "claude" for c in runner.calls)

    def test_dry_run_prints_plan(self, tmp_path):
        orch, runner, lines, _ = build(tmp_path, self._env_script(tmp_path))
        assert orch.run(dry_run=True) == 0
        assert any("git pull --ff-only origin main" in line for line in lines)
        assert any("verdict APPROVE" in line for line in lines)
        assert any("auto_merge disabled" in line for line in lines)

    def test_dry_run_dirty_tree_fails(self, tmp_path):
        script = self._env_script(tmp_path)
        script[("git", "status", "--porcelain")] = [ok(" M app.py")]
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(dry_run=True) == 1

    def test_dry_run_empty_queue(self, tmp_path):
        script = self._env_script(tmp_path)
        script[
            gh_cmd("issue", "list", "--label", "automation-ready", "--state", "open",
             "--json", "number,title,body,labels")
        ] = [ok("[]")]
        orch, runner, lines, _ = build(tmp_path, script)
        assert orch.run(dry_run=True) == 0
        assert any("nothing to do" in line for line in lines)


# ===================================================================
# Secrets and logs
# ===================================================================

class TestSecretsAndLogs:
    def test_state_and_logs_redact_token_like_values(self, tmp_path):
        secret_gh = "gho_AbCdEfGhIjKlM123456789"
        secret_key = "api_key=super-secret-value-12345"
        # Strict stream parsing requires a successful final result event
        # carrying Pro-only model-usage evidence.
        secret_stream = (
            f'{{"type":"system","subtype":"init","session_id":"sess_sec","cwd":"/tmp"}}\n'
            f'{{"type":"note","note":"{secret_gh} {secret_key}"}}\n'
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"sess_sec","total_cost_usd":0.01,"num_turns":1,'
            '"modelUsage":{"deepseek-v4-pro[1m]":{"model":"deepseek-v4-pro[1m]",'
            '"input_tokens":1}}}\n'
        )
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [ok(secret_stream)]
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 0

        log_files = list((state_dir / "logs").glob("run-*.log"))
        assert len(log_files) == 1
        log_text = log_files[0].read_text(encoding="utf-8")
        assert secret_gh not in log_text
        assert "super-secret-value-12345" not in log_text
        assert "[REDACTED]" in log_text

        state_text = (state_dir / "run_state.json").read_text(encoding="utf-8")
        assert secret_gh not in state_text
        assert "super-secret-value-12345" not in state_text
        # Redaction must never corrupt the state JSON.
        json.loads(state_text)

        report = list((state_dir / "logs").glob("report-*.md"))[0].read_text(encoding="utf-8")
        assert secret_gh not in report

    def test_block_reason_redacted_in_state(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [
            fail(1, stderr="fatal: token sk-abcdefghijklmnopqrstuvwxyz123456789 rejected")
        ]
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        state_text = (state_dir / "run_state.json").read_text(encoding="utf-8")
        assert "sk-abcdefghijklmnopqrstuvwxyz123456789" not in state_text
        json.loads(state_text)


# ===================================================================
# CLI wiring
# ===================================================================

class TestMain:
    def test_main_missing_repo_dir(self, tmp_path, monkeypatch):
        from tools.automation import orchestrator as orch_module

        assert orch_module.main(["--repo", str(tmp_path / "missing")]) == 1

    def test_main_loads_real_policy_and_runs_dry(self, tmp_path, monkeypatch):
        # The real policy.json lives next to the orchestrator; verify the CLI
        # path loads it (dry-run against a repo fake is exercised elsewhere).
        from tools.automation import orchestrator as orch_module

        assert POLICY_PATH.is_file()
        policy = load_policy(POLICY_PATH)
        assert policy.queue_label == "automation-ready"
        assert policy.auto_merge is True
        assert policy.max_issues_per_run == 3
        assert policy.stop_when_queue_empty is True
        assert policy.primary_model == PRIMARY_MODEL
        assert policy.auxiliary_model == AUXILIARY_MODEL
        assert policy.forbidden_model_substring == FORBIDDEN_SUBSTRING
        # V2.2: the checked-in caps are null = unlimited by the orchestrator.
        assert policy.max_budget_usd is None
        assert policy.total_run_budget_usd is None


# ===================================================================
# V2.1: model-usage evidence gate (fail closed)
# ===================================================================

PRO_USAGE = (
    '{"deepseek-v4-pro[1m]":{"model":"deepseek-v4-pro[1m]",'
    '"input_tokens":42,"output_tokens":7}}'
)


def _run_with_claude_stream(tmp_path, stream_text):
    """Run a full happy-issue run whose single claude call returns stream_text.

    Returns (exit_code, state_dir).
    """
    script = happy_script(tmp_path / "repo")
    script[("claude",)] = [ok(stream_text)]
    orch, runner, _, state_dir = build(tmp_path, script)
    code = orch.run(once=True)
    return code, state_dir


def _usage_stream(usage: str, key: str = "modelUsage") -> str:
    """Successful result event whose usage evidence is the raw JSON `usage`."""
    return (
        '{"type":"system","subtype":"init","session_id":"s"}\n'
        '{"type":"result","subtype":"success","is_error":false,'
        '"session_id":"s","total_cost_usd":0.1,"num_turns":1,'
        f'"{key}":{usage}}}\n'
    )


def _no_usage_stream() -> str:
    return (
        '{"type":"system","subtype":"init","session_id":"s"}\n'
        '{"type":"result","subtype":"success","is_error":false,'
        '"session_id":"s","total_cost_usd":0.1,"num_turns":1}\n'
    )


class TestModelUsageGate:
    def test_pro_usage_passes(self):
        assert _model_usage_block_reason(
            _usage_stream(PRO_USAGE), FORBIDDEN_SUBSTRING
        ) is None

    def test_snake_case_model_usage_accepted(self):
        assert _model_usage_block_reason(
            _usage_stream(PRO_USAGE, key="model_usage"), FORBIDDEN_SUBSTRING
        ) is None

    @pytest.mark.parametrize(
        "usage",
        [
            '{"deepseek-v4-flash":{"model":"deepseek-v4-flash"}}',
            '{"DeepSeek-V4-FLASH":{"model":"DeepSeek-V4-FLASH"}}',
        ],
    )
    def test_forbidden_model_id_blocks(self, usage):
        reason = _model_usage_block_reason(_usage_stream(usage), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "forbidden model" in reason

    def test_nested_canonical_model_string_blocks(self):
        usage = '{"deepseek-v4-pro[1m]":{"canonical_model":"deepseek-v4-flash"}}'
        reason = _model_usage_block_reason(_usage_stream(usage), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "forbidden model" in reason

    def test_nested_model_name_string_blocks(self):
        usage = '{"deepseek-v4-pro[1m]":{"model_name":"flash-8b"}}'
        reason = _model_usage_block_reason(_usage_stream(usage), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "forbidden model" in reason

    def test_camel_case_canonical_model_blocks(self):
        # The exact payload seen in the real Issue #20 automation output:
        # the camelCase `canonicalModel` key must not evade the gate.
        usage = '{"deepseek-v4-pro[1m]":{"canonicalModel":"deepseek-v4-flash"}}'
        reason = _model_usage_block_reason(_usage_stream(usage), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "forbidden model" in reason

    def test_camel_case_canonical_model_blocks_at_depth(self):
        # The same camelCase key nested deeper (dict inside a list) is still
        # recognized at every nesting depth.
        usage = (
            '{"deepseek-v4-pro[1m]":{"nested":[{"label":"usage",'
            '"details":{"canonicalModel":"deepseek-v4-flash"}}]}}'
        )
        reason = _model_usage_block_reason(_usage_stream(usage), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "forbidden model" in reason

    def test_missing_usage_blocks(self):
        # Absent modelUsage/model_usage evidence fails closed (the key is
        # absent, so the gate reports malformed evidence rather than a block).
        reason = _model_usage_block_reason(_no_usage_stream(), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "model-usage evidence" in reason

    def test_empty_usage_blocks(self):
        reason = _model_usage_block_reason(_usage_stream("{}"), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "empty" in reason

    def test_malformed_usage_blocks(self):
        reason = _model_usage_block_reason(_usage_stream("[]"), FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "not a JSON object" in reason

    def test_no_result_event_blocks(self):
        reason = _model_usage_block_reason(
            '{"type":"system","subtype":"init","session_id":"s"}\n',
            FORBIDDEN_SUBSTRING,
        )
        assert reason is not None
        assert "no result event" in reason

    def test_non_success_result_blocks(self):
        stream = (
            '{"type":"result","subtype":"error","is_error":true,'
            '"session_id":"s"}\n'
        )
        reason = _model_usage_block_reason(stream, FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "not successful" in reason

    def test_non_json_line_blocks(self):
        reason = _model_usage_block_reason("not json at all\n", FORBIDDEN_SUBSTRING)
        assert reason is not None
        assert "unreadable" in reason

    # -- run-level: the gate blocks the whole run ---------------------------
    def test_forbidden_model_usage_blocks_run(self, tmp_path):
        code, state_dir = _run_with_claude_stream(
            tmp_path, _usage_stream('{"deepseek-v4-flash":{"model":"deepseek-v4-flash"}}')
        )
        assert code == 2
        assert any(
            "model-usage gate" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )

    def test_missing_model_usage_blocks_run(self, tmp_path):
        code, state_dir = _run_with_claude_stream(tmp_path, _no_usage_stream())
        assert code == 2
        assert any(
            "model-usage gate" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )

    def test_gate_block_still_accounts_recoverable_cost(self, tmp_path):
        # A model-usage-gate block has recoverable usage: cumulative spend
        # ($0.10 here) must be durable BEFORE the terminal block, so the run
        # ends BLOCKED with total_cost_usd == 0.1 persisted.
        code, state_dir = _run_with_claude_stream(
            tmp_path, _usage_stream('{"deepseek-v4-flash":{"model":"deepseek-v4-flash"}}')
        )
        assert code == 2
        assert read_state(state_dir)["total_cost_usd"] == 0.1
        assert any(
            "model-usage gate" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )

    def test_camel_case_canonical_model_blocks_run(self, tmp_path):
        # The real Issue #20 camelCase payload BLOCKED at run level: exit 2
        # with "model-usage gate" evidence, cost still accounted durably.
        usage = '{"deepseek-v4-pro[1m]":{"canonicalModel":"deepseek-v4-flash"}}'
        code, state_dir = _run_with_claude_stream(tmp_path, _usage_stream(usage))
        assert code == 2
        assert read_state(state_dir)["total_cost_usd"] == 0.1
        assert any(
            "model-usage gate" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )

    def test_clean_pro_usage_passes_run(self, tmp_path):
        code, state_dir = _run_with_claude_stream(tmp_path, _usage_stream(PRO_USAGE))
        assert code == 0
        assert read_state(state_dir)["stage"] == "ready_for_human"


# ===================================================================
# V2.1: Pro-only child environment
# ===================================================================

class TestClaudeEnv:
    def test_child_env_pins_all_six_model_selection_variables(self, tmp_path):
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude_index = [i for i, c in enumerate(runner.calls) if c[0][0] == "claude"][0]
        env = runner.envs[claude_index]
        assert env is not None
        for key, value in CLAUDE_ENV_OVERRIDES.items():
            assert env.get(key) == value, key

    def test_parent_os_environ_never_mutated(self, tmp_path, monkeypatch):
        for key in CLAUDE_ENV_OVERRIDES:
            monkeypatch.setenv(key, f"parent-value-{key}")
        before = {key: os.environ.get(key) for key in CLAUDE_ENV_OVERRIDES}
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        after = {key: os.environ.get(key) for key in CLAUDE_ENV_OVERRIDES}
        assert after == before
        # The parent values are still the untouched originals.
        for key, value in before.items():
            assert value == f"parent-value-{key}", key

    def test_env_values_never_logged_or_persisted(self, tmp_path, monkeypatch):
        for key in CLAUDE_ENV_OVERRIDES:
            monkeypatch.setenv(key, f"secret-value-{key}")
        orch, runner, lines, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        log_text = "\n".join(lines)
        state_text = (state_dir / "run_state.json").read_text(encoding="utf-8")
        for key in CLAUDE_ENV_OVERRIDES:
            assert f"secret-value-{key}" not in log_text, key
            assert key not in log_text, key
            assert f"secret-value-{key}" not in state_text, key
            assert key not in state_text, key

    def test_bg_wait_ceiling_env_on_initial_and_correction_calls(self, tmp_path, monkeypatch):
        # V2.2: every owned `claude -p` child — the initial invocation AND
        # correction invocations — receives CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0
        # so a background subagent wait can never extend the wall-clock time
        # past the orchestrator's authoritative claude_timeout_seconds.
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(
            verdict="CHANGES_REQUESTED", blockers=("fix everything",)
        )
        approve, _ = echoing_review(verdict="APPROVE")

        def two_stage_review(api_key, payload, timeout):
            if len(calls) == 0:
                return review(api_key, payload, timeout)
            return approve(api_key, payload, timeout)

        script = happy_script(tmp_path / "repo", n_rounds=2)
        _advance_shas(script, (SHA, OTHER_SHA))
        orch, runner, _, _ = build(tmp_path, script, review=two_stage_review)
        assert orch.run(once=True) == 0
        claude_indexes = [i for i, c in enumerate(runner.calls) if c[0][0] == "claude"]
        assert len(claude_indexes) == 2  # initial + one correction
        for i in claude_indexes:
            assert runner.envs[i] is not None
            assert runner.envs[i].get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS") == "0"

    def test_bg_wait_env_parent_environment_unchanged(self, tmp_path, monkeypatch):
        # The child override is composed locally: the parent process
        # environment keeps its own value untouched.
        monkeypatch.setenv("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "600000")
        orch, runner, _, _ = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        claude_index = [i for i, c in enumerate(runner.calls) if c[0][0] == "claude"][0]
        assert runner.envs[claude_index].get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS") == "0"
        assert os.environ.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS") == "600000"


# ===================================================================
# V2.1: budget envelope
# ===================================================================

class TestBudgetEnvelope:
    @pytest.mark.parametrize(
        "kwargs,expected",
        [
            ({"per_call_budget_usd": 0}, "per-call"),
            ({"per_call_budget_usd": -1}, "per-call"),
            ({"per_call_budget_usd": float("inf")}, "per-call"),
            ({"total_run_budget_usd": 0}, "total-run"),
            ({"total_run_budget_usd": float("nan")}, "total-run"),
            ({"per_call_budget_usd": 50.0, "total_run_budget_usd": 10.0},
             "must not exceed"),
        ],
    )
    def test_invalid_effective_budgets_refuse_startup(self, tmp_path, kwargs, expected):
        orch, runner, lines, _ = build(tmp_path, {}, **kwargs)
        assert orch.run(once=True) == 1
        assert runner.calls == []  # refused before any command
        assert any(expected in line for line in lines)

    def test_clamp_caps_call_budget_to_remaining_run_budget(self, tmp_path):
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"),
            per_call_budget_usd=10.0, total_run_budget_usd=10.0,
        )
        # Prior durable spend leaves only $2.50 of the total-run budget.
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(
            json.dumps({
                "run_id": "prior-run-0001",
                "stage": "selecting",
                "started_at": "2026-08-15T00:00:00+00:00",
                "updated_at": "2026-08-15T00:00:00+00:00",
                "issue_number": None,
                "head_sha": None,
                "pr_number": None,
                "branch": None,
                "corrections": 0,
                "session_id": None,
                "claude": None,
                "review": None,
                "evidence": [],
                "total_cost_usd": 7.5,
                "interrupted": False,
            }),
            encoding="utf-8",
        )
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "2.5"

    def test_run_budget_exhausted_stops_cleanly_before_next_issue(self, tmp_path):
        orch, runner, lines, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"),
            total_run_budget_usd=10.0,
        )
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(
            json.dumps({
                "run_id": "prior-run-0001",
                "stage": "selecting",
                "started_at": "2026-08-15T00:00:00+00:00",
                "updated_at": "2026-08-15T00:00:00+00:00",
                "issue_number": None,
                "head_sha": None,
                "pr_number": None,
                "branch": None,
                "corrections": 0,
                "session_id": None,
                "claude": None,
                "review": None,
                "evidence": [],
                "total_cost_usd": 10.0,
                "interrupted": False,
            }),
            encoding="utf-8",
        )
        assert orch.run(once=True) == 0
        assert all(c[0][0] != "claude" for c in runner.calls)
        assert any("budget" in line for line in lines)

    def test_invoke_claude_refuses_when_budget_exhausted(self, tmp_path):
        orch, runner, _, _ = build(tmp_path, {}, total_run_budget_usd=10.0)
        orch.state["total_cost_usd"] = 10.0
        with pytest.raises(StopRun):
            orch._invoke_claude(Issue(7, "Title", "Body"))
        assert runner.calls == []

    def test_dry_run_needs_no_budgets(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok(json.dumps([issue_json(7)]))],
        }
        # An invalid effective budget is skipped entirely for --dry-run.
        orch, runner, lines, _ = build(tmp_path, script, per_call_budget_usd=0)
        assert orch.run(dry_run=True) == 0
        assert all(c[0][0] != "claude" for c in runner.calls)
        assert any("per-call $0.00" in line for line in lines)

    def test_no_caps_no_max_budget_flag_and_telemetry_recorded(self, tmp_path):
        # V2.2: with neither cap, no --max-budget-usd is passed and issue
        # selection never stops on cumulative estimated USD; the reported
        # cost is still parsed, validated, persisted, and reported.
        policy = make_policy(tmp_path, max_budget_usd=None, total_run_budget_usd=None)
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy
        )
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        assert "--max-budget-usd" not in claude_call
        state = read_state(state_dir)
        assert state["total_cost_usd"] == 0.42
        assert state["claude"]["total_cost_usd"] == 0.42
        assert state["claude"]["session_id"] == "sess_abc123"
        assert state["stage"] == "ready_for_human"

    def test_total_only_cap_clamps_each_call_to_remaining(self, tmp_path):
        # V2.2: a total-only cap clamps every call to the remaining total and
        # therefore passes --max-budget-usd <remaining>.
        policy = make_policy(tmp_path, max_budget_usd=None, total_run_budget_usd=10.0)
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy
        )
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(
            json.dumps({
                "run_id": "prior-run-0001",
                "stage": "selecting",
                "started_at": "2026-08-15T00:00:00+00:00",
                "updated_at": "2026-08-15T00:00:00+00:00",
                "issue_number": None,
                "head_sha": None,
                "pr_number": None,
                "branch": None,
                "corrections": 0,
                "session_id": None,
                "claude": None,
                "review": None,
                "evidence": [],
                "total_cost_usd": 7.5,
                "interrupted": False,
            }),
            encoding="utf-8",
        )
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "2.5"

    def test_per_call_only_cap_passes_flag_without_total_run_cap(self, tmp_path):
        # Independent optionality: a per-call-only cap is passed as-is and no
        # cumulative exhaustion stop exists without a total-run cap.
        policy = make_policy(tmp_path, max_budget_usd=5.0, total_run_budget_usd=None)
        orch, runner, _, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy
        )
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "5"
        # Reported spend exceeds nothing: no budget-stop, cost still durable.
        assert read_state(state_dir)["total_cost_usd"] == 0.42

    def test_total_only_budget_exhaustion_stops_cleanly(self, tmp_path):
        policy = make_policy(tmp_path, max_budget_usd=None, total_run_budget_usd=10.0)
        orch, runner, lines, state_dir = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy
        )
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(
            json.dumps({
                "run_id": "prior-run-0001",
                "stage": "selecting",
                "started_at": "2026-08-15T00:00:00+00:00",
                "updated_at": "2026-08-15T00:00:00+00:00",
                "issue_number": None,
                "head_sha": None,
                "pr_number": None,
                "branch": None,
                "corrections": 0,
                "session_id": None,
                "claude": None,
                "review": None,
                "evidence": [],
                "total_cost_usd": 10.0,
                "interrupted": False,
            }),
            encoding="utf-8",
        )
        assert orch.run(once=True) == 0
        assert all(c[0][0] != "claude" for c in runner.calls)
        assert any("budget" in line for line in lines)

    def test_cli_override_wins_over_null_policy_caps(self, tmp_path):
        # CLI/launcher values override nullable policy values; omitted values
        # fall back to the policy (null = unlimited).
        policy = make_policy(tmp_path, max_budget_usd=None, total_run_budget_usd=None)
        orch, runner, _, _ = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy,
            per_call_budget_usd=3.0,
        )
        assert orch.per_call_budget_usd == 3.0
        assert orch.total_run_budget_usd is None
        assert orch.run(once=True) == 0
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "3"

    def test_omitted_cli_override_inherits_null_policy_caps(self, tmp_path):
        policy = make_policy(tmp_path, max_budget_usd=None, total_run_budget_usd=8.0)
        orch, runner, _, _ = build(
            tmp_path, happy_script(tmp_path / "repo"), policy=policy
        )
        assert orch.per_call_budget_usd is None
        assert orch.total_run_budget_usd == 8.0
        assert orch.run(once=True) == 0
        # Total-only inheritance: the call is clamped to the remaining total.
        claude_call = [c[0] for c in runner.calls if c[0][0] == "claude"][0]
        idx = claude_call.index("--max-budget-usd")
        assert claude_call[idx + 1] == "8"


# ===================================================================
# V2.1: cumulative cost accounting
# ===================================================================

class TestCostAccounting:
    def test_cost_accumulated_and_persisted(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["total_cost_usd"] == 0.42

    def test_cost_accumulated_across_corrections(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, calls = echoing_review(
            verdict="CHANGES_REQUESTED", blockers=("fix the fee bug",)
        )
        approve, _ = echoing_review(verdict="APPROVE")

        def two_stage_review(api_key, payload, timeout):
            if len(calls) == 0:
                return review(api_key, payload, timeout)
            return approve(api_key, payload, timeout)

        script = happy_script(tmp_path / "repo", n_rounds=2)
        _advance_shas(script, (SHA, OTHER_SHA))
        orch, runner, _, state_dir = build(tmp_path, script, review=two_stage_review)
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["total_cost_usd"] == pytest.approx(0.84)

    def test_non_zero_exit_cost_still_accounted_before_block(self, tmp_path):
        script = happy_script(tmp_path / "repo")
        script[("claude",)] = [fail(3, stdout=CLAUDE_STREAM)]
        orch, runner, _, state_dir = build(tmp_path, script)
        assert orch.run(once=True) == 2
        # A failed terminal result still reported usage; spend is accounted.
        assert read_state(state_dir)["total_cost_usd"] == 0.42

    def test_missing_cost_accounts_as_zero(self, tmp_path):
        stream = (
            '{"type":"system","subtype":"init","session_id":"s"}\n'
            '{"type":"result","subtype":"success","is_error":false,'
            '"session_id":"s","num_turns":1,'
            '"modelUsage":{"deepseek-v4-pro[1m]":{"model":"deepseek-v4-pro[1m]"}}}\n'
        )
        code, state_dir = _run_with_claude_stream(tmp_path, stream)
        assert code == 0
        assert read_state(state_dir)["total_cost_usd"] == 0.0

    @pytest.mark.parametrize("cost", ['"abc"', '"NaN"', "-1", "1e999"])
    def test_malformed_cost_blocks(self, tmp_path, cost):
        stream = (
            '{"type":"system","subtype":"init","session_id":"s"}\n'
            '{"type":"result","subtype":"success","is_error":false,'
            f'"session_id":"s","total_cost_usd":{cost},"num_turns":1,'
            '"modelUsage":{"deepseek-v4-pro[1m]":{"model":"deepseek-v4-pro[1m]"}}}\n'
        )
        code, state_dir = _run_with_claude_stream(tmp_path, stream)
        assert code == 2
        assert any(
            "malformed total_cost_usd" in e.get("detail", "")
            for e in read_state(state_dir)["evidence"]
        )

    def test_cumulative_spend_survives_resume(self, tmp_path):
        orch, runner, _, state_dir = build(tmp_path, happy_script(tmp_path / "repo"))
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "run_state.json").write_text(
            json.dumps({
                "run_id": "prior-run-0001",
                "stage": "selecting",
                "started_at": "2026-08-15T00:00:00+00:00",
                "updated_at": "2026-08-15T00:00:00+00:00",
                "issue_number": None,
                "head_sha": None,
                "pr_number": None,
                "branch": None,
                "corrections": 0,
                "session_id": None,
                "claude": None,
                "review": None,
                "evidence": [],
                "total_cost_usd": 2.0,
                "interrupted": False,
            }),
            encoding="utf-8",
        )
        assert orch.run(once=True) == 0
        assert read_state(state_dir)["total_cost_usd"] == pytest.approx(2.42)


# ===================================================================
# V2.2: terminal reports
# ===================================================================

class TestTerminalReports:
    def _reports(self, orch):
        return sorted(orch.fs.logs_dir.glob(f"report-{orch.run_id}-*.md"))

    def test_blocked_report_is_current_and_never_overwrites_prior(self, tmp_path):
        # A BLOCKED terminal report is freshly named (never overwrites an
        # earlier report for the same run) and carries redacted actionable
        # evidence: run id, issue, stage, exact block reason, validation
        # evidence, Claude telemetry, and branch/PR/SHA.
        root = tmp_path / "repo"
        script = happy_script(root)
        script[("git", "status", "--porcelain")] = [ok(""), ok(" M app.py")]
        orch, runner, _, state_dir = build(tmp_path, script)
        orch.fs.ensure_dirs()
        stale_path = orch.fs.logs_dir / f"report-{orch.run_id}-01.md"
        stale_content = "# stale prior outcome: MERGED\n"
        stale_path.write_text(stale_content, encoding="utf-8")
        assert orch.run(once=True) == 2
        reports = self._reports(orch)
        assert len(reports) == 2  # the stale file plus one fresh report
        assert stale_path.read_text(encoding="utf-8") == stale_content
        new_report = reports[-1].read_text(encoding="utf-8")
        assert "- outcome: blocked" in new_report
        assert f"- run_id: {orch.run_id}" in new_report
        assert "- issue: #7" in new_report
        # The pre-existing draft PR was adopted before the failing check, so
        # branch/PR/SHA are available and included truthfully.
        assert "- branch: issue-7-test" in new_report
        assert f"- head_sha: {SHA}" in new_report
        assert "- pr: 7" in new_report
        assert "## Claude invocation" in new_report
        assert "sess_abc123" in new_report
        assert "reported total_cost_usd (telemetry): 0.42" in new_report
        assert "## Validation evidence" in new_report
        assert "[FAIL] working_tree_clean" in new_report
        assert "## Block" in new_report
        assert "deterministic validation failed" in new_report
        assert "## Recovery guidance (human)" in new_report
        assert "clear run_state.json" in new_report
        for key in CLAUDE_ENV_OVERRIDES:
            assert key not in new_report, key

    def test_report_write_failure_does_not_hide_block_reason(self, tmp_path, monkeypatch):
        root = tmp_path / "repo"
        script = happy_script(root)
        script[("git", "status", "--porcelain")] = [ok(""), ok(" M app.py")]
        orch, runner, lines, state_dir = build(tmp_path, script)

        def boom():
            raise OSError("disk full")

        monkeypatch.setattr(orch, "_write_report", boom)
        assert orch.run(once=True) == 2
        data = read_state(state_dir)
        assert data["stage"] == "blocked"
        block = [e for e in data["evidence"] if e["check"] == "block"][0]
        assert block["detail"] == "deterministic validation failed"
        assert any("report write failed" in line for line in lines)
        assert any("run BLOCKED: deterministic validation failed" in line for line in lines)

    def test_merged_run_writes_report(self, tmp_path):
        root = tmp_path / "repo"
        orch, runner, _, _ = build(
            tmp_path,
            happy_script(root, merge=True),
            policy=make_policy(tmp_path, auto_merge=True),
        )
        assert orch.run(once=True) == 0
        reports = self._reports(orch)
        assert len(reports) == 1
        text = reports[0].read_text(encoding="utf-8")
        assert "- outcome: merged" in text
        assert "## Outcome" in text
        assert "The PR was merged (normal merge commit)" in text
        assert f"- run_id: {orch.run_id}" in text
        assert "[PASS] merge_completed" in text
        assert "- branch: issue-7-test" in text
        assert f"- head_sha: {SHA}" in text
        assert "- pr: 7" in text
        assert orch._reports_written == 1

    def test_ready_for_human_report_content(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key-abcdefghijklm")
        review, _ = make_review(verdict="APPROVE", sha=SHA)
        orch, runner, _, _ = build(
            tmp_path, happy_script(tmp_path / "repo"), review=review
        )
        assert orch.run(once=True) == 0
        reports = self._reports(orch)
        assert len(reports) == 1
        text = reports[0].read_text(encoding="utf-8")
        assert "- outcome: ready_for_human" in text
        assert "## Next steps (human)" in text
        assert "sess_abc123" in text
        assert f"## Project-manager review: APPROVE (head_sha {SHA})" in text
        # Validation passed, so branch/PR/SHA are available and included.
        assert "- branch: issue-7-test" in text
        assert f"- head_sha: {SHA}" in text
        assert "- pr: 7" in text

    def test_no_work_completion_report(self, tmp_path):
        root = tmp_path / "repo"
        script = {
            **env_script(root),
            PAUSE_ISSUE_CMD: [ok("[]")],
            gh_cmd(
                "issue", "list", "--label", "automation-ready", "--state", "open",
                "--json", "number,title,body,labels",
            ): [ok("[]")],
        }
        orch, runner, _, _ = build(tmp_path, script)
        assert orch.run(once=True) == 0
        reports = self._reports(orch)
        assert len(reports) == 1
        text = reports[0].read_text(encoding="utf-8")
        assert "- outcome: idle" in text
        assert f"- run_id: {orch.run_id}" in text
        assert "stopped cleanly without producing a terminal work outcome" in text


# ===================================================================
# V2.1: optional delayed Windows shutdown
# ===================================================================

class TestShutdownPlan:
    def test_not_requested_never_schedules(self):
        plan = shutdown_plan(False, 0, 120, "continuous")
        assert plan.should_schedule is False
        assert "not requested" in plan.reason

    def test_only_continuous_mode_schedules(self):
        for mode in ("once", "dry-run", "continuous-ish"):
            plan = shutdown_plan(True, 0, 120, mode)
            assert plan.should_schedule is False
            assert "continuous" in plan.reason

    @pytest.mark.parametrize("delay", [0, -5, 86401, 60.5, True])
    def test_invalid_delay_never_schedules(self, delay):
        plan = shutdown_plan(True, 0, delay, "continuous")
        assert plan.should_schedule is False
        assert "delay" in plan.reason

    def test_exit_zero_schedules(self):
        plan = shutdown_plan(True, 0, 120, "continuous")
        assert plan.should_schedule is True
        assert "scheduling" in plan.reason

    def test_exit_two_schedules(self):
        plan = shutdown_plan(True, 2, 120, "continuous")
        assert plan.should_schedule is True

    def test_exit_130_never_schedules(self):
        plan = shutdown_plan(True, 130, 120, "continuous")
        assert plan.should_schedule is False
        assert "Ctrl+C" in plan.reason

    def test_exit_one_never_schedules(self):
        plan = shutdown_plan(True, 1, 120, "continuous")
        assert plan.should_schedule is False
        assert "startup" in plan.reason

    def test_unknown_exit_code_never_schedules(self):
        plan = shutdown_plan(True, 3, 120, "continuous")
        assert plan.should_schedule is False
        assert "unexpected" in plan.reason


@pytest.fixture(scope="module")
def start_ps1_text() -> str:
    return START_PS1.read_text(encoding="utf-8")


class TestStartPs1:
    """Static assertions on start.ps1 — shutdown.exe is never executed."""

    def test_declares_budget_and_shutdown_params(self, start_ps1_text):
        assert "[double]$PerCallBudgetUsd" in start_ps1_text
        assert "[double]$TotalRunBudgetUsd" in start_ps1_text
        assert "[switch]$ShutdownAfterRun" in start_ps1_text
        assert "[int]$ShutdownDelaySeconds = 120" in start_ps1_text

    def test_continuous_run_without_budgets_is_allowed(self, start_ps1_text):
        # V2.2: caps are optional — omitted parameters fall through to the
        # nullable policy values (null = unlimited by the orchestrator).
        assert (
            "a continuous run requires -PerCallBudgetUsd and "
            "-TotalRunBudgetUsd explicitly" not in start_ps1_text
        )
        assert "if (-not $perCallGiven -or -not $totalGiven)" not in start_ps1_text
        assert "$isContinuous" in start_ps1_text  # still used by the shutdown decision

    def test_omitted_budget_params_fall_through_to_policy(self, start_ps1_text):
        # Only GIVEN budgets are forwarded; an omitted parameter never becomes
        # a CLI argument, so the orchestrator falls back to the policy value.
        assert "if ($perCallGiven) { $scriptArgs += \"--per-call-budget-usd\"" in start_ps1_text
        assert "if ($totalGiven) { $scriptArgs += \"--total-run-budget-usd\"" in start_ps1_text
        assert "if ($perCallGiven -and -not (Test-PositiveFiniteDouble" in start_ps1_text
        assert "if ($totalGiven -and -not (Test-PositiveFiniteDouble" in start_ps1_text

    def test_budget_values_forwarded_to_orchestrator(self, start_ps1_text):
        assert "--per-call-budget-usd" in start_ps1_text
        assert "--total-run-budget-usd" in start_ps1_text

    def test_budget_givenness_detected_via_bound_parameters(self, start_ps1_text):
        # An unbound [double] parameter is 0.0 in PowerShell, never $null, so
        # "was the parameter given?" must come from $PSBoundParameters.
        assert "$PSBoundParameters.ContainsKey('PerCallBudgetUsd')" in start_ps1_text
        assert "$PSBoundParameters.ContainsKey('TotalRunBudgetUsd')" in start_ps1_text

    def test_only_given_budgets_validated_and_forwarded(self, start_ps1_text):
        # Positive-finite validation and argv forwarding must gate on the Given
        # flags, not on $null comparisons that never fire for [double].
        assert "if ($perCallGiven -and -not (Test-PositiveFiniteDouble" in start_ps1_text
        assert "if ($totalGiven -and -not (Test-PositiveFiniteDouble" in start_ps1_text
        assert "if ($perCallGiven) { $scriptArgs += \"--per-call-budget-usd\"" in start_ps1_text
        assert "if ($totalGiven) { $scriptArgs += \"--total-run-budget-usd\"" in start_ps1_text
        # The obsolete $null-based detection must not creep back.
        assert "$null -ne $PerCallBudgetUsd" not in start_ps1_text
        assert "$null -ne $TotalRunBudgetUsd" not in start_ps1_text

    def test_caps_remain_optional_params_not_mandatory_switches(self, start_ps1_text):
        # The launcher must not reintroduce a mandatory-budget gate: both
        # parameters stay plain optional [double] parameters (no mandatory
        # attribute, no positional requirement).
        assert "[double]$PerCallBudgetUsd" in start_ps1_text
        assert "[double]$TotalRunBudgetUsd" in start_ps1_text
        assert "[Parameter(Mandatory" not in start_ps1_text
        assert "a continuous run requires" not in start_ps1_text

    def test_shutdown_incompatible_with_once_and_dry_run(self, start_ps1_text):
        assert "$ShutdownAfterRun -and ($Once -or $DryRun)" in start_ps1_text

    def test_delay_validated_within_bounds(self, start_ps1_text):
        assert "$ShutdownDelaySeconds -lt 1 -or $ShutdownDelaySeconds -gt 86400" in start_ps1_text

    def test_shutdown_scheduled_only_after_known_good_exit_codes(self, start_ps1_text):
        assert "$exitCode -eq 0 -or $exitCode -eq 2" in start_ps1_text
        assert "$exitCode -eq 130" in start_ps1_text
        assert "$exitCode -eq 1" in start_ps1_text

    def test_recovery_command_and_original_exit_code_preserved(self, start_ps1_text):
        assert "shutdown.exe /a" in start_ps1_text
        assert "shutdown.exe /s /t $ShutdownDelaySeconds" in start_ps1_text
        assert "exit $exitCode" in start_ps1_text
