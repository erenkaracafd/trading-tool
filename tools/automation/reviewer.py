"""Optional SHA-bound project-manager review via the OpenAI Responses API.

Standard library only (`urllib.request`); no third-party dependencies and no
trading-runtime imports. The orchestrator calls `request_review`; tests inject
a fake opener and never touch the network.

This module also hosts the shared secret-redaction helpers (`redact`) used by
the orchestrator for every log/state write, so token-like values never reach
prompts, logs, state files, reports, or exceptions.

Safety contract (from ARCHITECTURE.md "Absolute Safety Rules"):
- Invalid, refused, truncated, timed-out, or unavailable AI output is never
  treated as approval.
- The prompt never receives environment-variable values, secret files, or the
  API key.
"""

from __future__ import annotations

import json
import re
import urllib.error  # noqa: F401  (used for type clarity in tests)
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

API_URL = "https://api.openai.com/v1/responses"
REVIEWER_MODEL = "gpt-4o-mini"
VERDICTS = ("APPROVE", "CHANGES_REQUESTED", "BLOCKED")


# ---------------------------------------------------------------------------
# Secret redaction (shared with the orchestrator)
# ---------------------------------------------------------------------------

REDACT_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bgho_[A-Za-z0-9_]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}\b", re.IGNORECASE),
    re.compile(r"\b(?:api[_-]?key|apikey|secret|token)\s*[=:]\s*[^\s\"']{4,}", re.IGNORECASE),
    re.compile(r"\bAuthorization\s*[=:]\s*[^\s\"']{4,}", re.IGNORECASE),
]


def redact(text: Any) -> str:
    """Replace token-like values in ``text`` with ``[REDACTED]``.

    Applied to every log line, state payload, report, and prompt fragment.
    The patterns only match bare ``key=value``/``key: value`` shapes, so a
    JSON document that already quotes its values remains valid after
    redaction.
    """
    out = str(text)
    for pattern in REDACT_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out


# ---------------------------------------------------------------------------
# Review result
# ---------------------------------------------------------------------------

@dataclass
class ReviewResult:
    """Parsed project-manager review.

    ``valid`` is False for malformed, refused, truncated, timed-out, or
    otherwise unusable responses — those must never count as approval.
    """

    valid: bool
    verdict: Optional[str] = None
    head_sha: Optional[str] = None
    blockers: Tuple[str, ...] = ()
    reason: str = ""
    raw: Optional[dict] = None


# ---------------------------------------------------------------------------
# Strict structured-output schema
# ---------------------------------------------------------------------------

def _json_schema() -> dict:
    """Strict json_schema for the Responses API ``text.format`` field."""
    return {
        "type": "json_schema",
        "name": "pr_review",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "verdict": {"type": "string", "enum": list(VERDICTS)},
                "head_sha": {"type": "string"},
                "blockers": {"type": "array", "items": {"type": "string"}},
                "summary": {"type": "string"},
            },
            "required": ["verdict", "head_sha", "blockers", "summary"],
            "additionalProperties": False,
        },
    }


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def extract_safety_and_workflow(text: str) -> str:
    """Return ARCHITECTURE.md sections 4 (safety rules) and 34 (workflow).

    Missing sections are skipped; a missing document yields an empty string.
    """
    document = str(text)
    out: List[str] = []
    for heading in ("## 4. Absolute Safety Rules", "## 34. Development Workflow"):
        idx = document.find(heading)
        if idx == -1:
            continue
        nxt = document.find("\n## ", idx + len(heading))
        segment = document[idx:] if nxt == -1 else document[idx:nxt]
        out.append(segment.strip())
    return "\n\n".join(out)


def build_payload(
    issue_number: int,
    issue_title: str,
    issue_body: str,
    pr_number: int,
    pr_title: str,
    pr_url: str,
    head_sha: str,
    diff: str,
    evidence: Sequence[dict],
    claude_md: str,
    architecture: str,
    model: Optional[str] = None,
    blockers: Optional[Sequence[str]] = None,
) -> dict:
    """Build the OpenAI Responses API payload requesting a strict review.

    Every text fragment is redacted before it can reach the prompt. The model
    is required to echo the exact head SHA so the orchestrator can bind the
    verdict to the reviewed commit.
    """
    lines = [
        "You are the independent project-manager reviewer for the trading-tool repository.",
        f"Issue: #{issue_number} - {issue_title}",
        "Issue body:",
        issue_body or "(empty)",
        "",
        f"Pull request: #{pr_number} - {pr_title}",
        f"PR URL: {pr_url}",
        f"PR head SHA (must be echoed exactly in your response): {head_sha}",
        "",
        "Diff against main:",
        "```diff",
        diff or "(empty)",
        "```",
        "",
        "Deterministic validation evidence:",
    ]
    for entry in evidence or []:
        mark = "PASS" if entry.get("passed") else "FAIL"
        lines.append(f"- [{mark}] {entry.get('check')}: {entry.get('detail')}")
    lines.append("")
    lines.append("CLAUDE.md (project instructions):")
    lines.append(claude_md or "(missing)")
    lines.append("")
    lines.append("ARCHITECTURE.md constraints (safety rules + development workflow):")
    lines.append(architecture or "(missing)")
    if blockers:
        lines.append("")
        lines.append("Blocker(s) the PR author was asked to fix in this revision:")
        lines.extend(f"- {b}" for b in blockers)
    lines.append("")
    lines.append(
        'Respond with STRICT JSON only, with exactly this shape: '
        '{"verdict": "APPROVE|CHANGES_REQUESTED|BLOCKED", "head_sha": "<exact head SHA>", '
        '"blockers": ["<concrete blocking finding>"], "summary": "<short rationale>"}'
    )
    prompt = redact("\n".join(lines))
    return {
        "model": model or REVIEWER_MODEL,
        "instructions": (
            "You are the independent project-manager reviewer for the trading-tool repository. "
            "Approve changes only when every deterministic validation gate passed and no concrete "
            "blocker remains. Never approve based on anything other than the supplied evidence. "
            "Never invent facts. Echo the exact PR head SHA."
        ),
        "input": prompt,
        "text": {"format": _json_schema()},
    }


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------

def parse_review_response(body: Any) -> ReviewResult:
    """Parse a Responses API body into a ReviewResult.

    The structured JSON may arrive in the top-level ``output_text`` field or
    inside ``output[].content[].text`` message blocks; every candidate is
    tried. Anything that does not yield a clean object with a valid verdict
    and a non-empty head SHA is invalid (never an approval).
    """
    if not isinstance(body, dict):
        return ReviewResult(False, reason="response is not a JSON object")

    candidates: List[str] = []
    output_text = body.get("output_text")
    if isinstance(output_text, str):
        candidates.append(output_text)
    output = body.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if (
                    isinstance(block, dict)
                    and block.get("type") == "output_text"
                    and isinstance(block.get("text"), str)
                ):
                    candidates.append(block["text"])

    review: Optional[dict] = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            review = parsed
            break
    if review is None:
        return ReviewResult(
            False, reason="no parseable JSON review text in response (malformed or truncated)"
        )

    verdict = review.get("verdict")
    head_sha = review.get("head_sha")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        return ReviewResult(False, reason=f"verdict missing or invalid: {verdict!r}")
    if not isinstance(head_sha, str) or not head_sha:
        return ReviewResult(False, reason="head_sha missing in review")

    blockers = review.get("blockers")
    if not isinstance(blockers, list):
        blockers = []
    return ReviewResult(
        True,
        verdict=verdict,
        head_sha=head_sha,
        blockers=tuple(str(b) for b in blockers),
        raw=review,
    )


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------

def request_review(
    api_key: str,
    payload: dict,
    timeout: float = 600.0,
    opener: Optional[Callable[..., Any]] = None,
) -> ReviewResult:
    """POST the payload to the Responses API and parse the strict response.

    The API key only ever appears in the Authorization header, never in the
    payload, logs, or exceptions. Every transport/parse failure yields an
    invalid ReviewResult — never an approval.
    """
    try:
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(API_URL, data=data, method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Authorization", f"Bearer {api_key}")
        open_fn = opener if opener is not None else urllib.request.urlopen
        with open_fn(request, timeout=timeout) as response:
            body_text = response.read().decode("utf-8")
    except Exception as exc:  # transport failure: timeout, HTTP error, DNS, ...
        return ReviewResult(
            False, reason=f"{type(exc).__name__}: {redact(str(exc))}"
        )
    try:
        body = json.loads(body_text)
    except ValueError as exc:
        return ReviewResult(False, reason=f"response was not JSON: {redact(str(exc))}")
    return parse_review_response(body)
