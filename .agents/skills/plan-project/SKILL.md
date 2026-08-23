---
name: plan-project
description: Inspect Trading Tool's actual repository and backlog, independently review the next bounded work, and optionally publish reviewed GitHub issues when explicitly authorized.
disable-model-invocation: true
---

# Plan the next project work

Invocation: `/plan-project [--publish-issues] [--count 1|2|3]`

Parse `$ARGUMENTS` as zero or one literal `--publish-issues` flag and zero or one `--count` flag followed by exactly one of `1`, `2`, or `3`, in either order. Reject unknown, positional, duplicate, or missing arguments and extra values. Set `COUNT` to 3 when `--count` is absent. Publication is disabled unless `--publish-issues` is present.

This workflow plans only. In every mode, do not edit repository files, create or switch branches, stage, commit, push, create pull requests, implement code, mark ready, merge, enable auto-merge, close issues, or perform destructive cleanup. Preserve the one-issue-at-a-time `/work-issue` implementation workflow and its fail-closed merge authority.

## Establish verified current state

1. Read `AGENTS.md`, `ARCHITECTURE.md`, `BUGS.md`, `PROJECT_STATUS.md`, and only the design or ADR files relevant to the candidate work.
2. Inspect actual code and tests as needed, git history, merged pull requests, open and closed issues, and open pull requests. Measure relevant tests when their current result is needed for an honest contract.
3. Reconcile stale prose with merged commits, current code, and measured tests. Treat GitHub issues and pull requests as the canonical cross-session workflow record, but never mistake an open, closed, or merged claim for implemented behavior without evidence.
4. Determine the actual current phase or sub-phase, which obligations are delivered, which remain incomplete, all dependency edges, active work, and any safety or product decisions that constrain the next work. Derive this from current evidence; never preserve a completed issue as a special-case next task.
5. Verify phase-boundary eligibility. Remain within the current phase while any required work or completion evidence for that phase is outstanding. Propose work in a later phase only when merged repository evidence proves the preceding phase complete and the architecture permits the transition.
6. Stop without proposing implementation when an architecture or product decision required for safe scoping remains unresolved. Distinguish a required planning/ADR decision from an implementation issue.
7. If the architecture and roadmap are genuinely complete for the permitted scope, return no implementation candidates. Never manufacture work merely to fill `COUNT`.

## Build and review the plan

Propose no more than `COUNT` ordered implementation issues. Each candidate must be bounded, dependency-ordered, non-overlapping, and small enough for one focused branch and draft pull request. Preserve paper-only execution, provider independence, compatibility, and deterministic risk, accounting, persistence, and execution controls. Do not include later-phase work.

Evidence-backed, reversible implementation choices are allowed when they stay inside an already approved architecture and product contract. Do not elevate an ordinary implementation choice into a human blocker merely because more than one safe implementation is possible. Stop instead when the choice would change architecture, product behavior, provider/commercial assumptions, irreversible data behavior, or another mandatory-human-stop boundary.

For every candidate, define:

- objective and why it is the next coherent work;
- phase or sub-phase and dependencies;
- verified current behavior or problem;
- explicit allowed files and excluded files;
- `PROJECT_STATUS.md` as a required allowed file, with a required update recording delivered behavior, measured post-change test baseline, remaining scope in the current phase, and the next dependency or verified completion state;
- domain, API, and UI contracts where applicable;
- deterministic safety and paper-trading boundaries;
- required tests and exact validation commands;
- protected-data and hash checks when applicable;
- any additional required documentation updates;
- delivery of routine, merge-eligible work through `/work-issue <N> --publish-draft --merge-if-clean`;
- a mandatory-human-stop classification when the issue involves real money or paper-boundary relaxation; credentials, secrets, authentication, authorization, or security policy; dependencies or lockfiles; GitHub workflows or architecture-protected legacy workflow paths; protected data; destructive migration, deletion, or irreversible cleanup; architecture or ADR changes; unresolved product decisions; provider commercial assumptions; or explicit human review;
- an explicit ban on auto-merge and later-phase scope.

Delegate an independent review of the complete proposed batch to `trading-plan-reviewer`. The reviewer must compare it with the repository, architecture, live status, backlog, merged work, and active work. Revise and review again until it returns exactly `APPROVE`, or stop and report its unresolved blockers. Do not publish a plan that lacks `APPROVE`.

## Default: analysis only

Without `--publish-issues`, return the reviewed ordered plan, supporting evidence, current phase/completion assessment, reviewer verdict, unresolved risks, and documentation mismatches. Make no repository or GitHub writes.

## Optional issue publication

The literal `--publish-issues` flag authorizes only creating or updating the reviewed planning output as at most `COUNT` GitHub issues. It grants no other repository or GitHub mutation authority.

Immediately before publishing:

1. Re-fetch current `main`, open pull requests, and open issues. Stop if any active implementation pull request exists or any in-progress issue overlaps the batch.
2. Reconcile the current phase and dependencies again against any repository or GitHub change since review. If the phase, dependency order, or candidate contract changed, send the revised batch back through `trading-plan-reviewer` before publication.
3. Search open and closed issues for equivalent contracts. Reuse or update an equivalent open planning issue instead of creating a duplicate; treat completed work as ineligible and never recreate or silently rewrite it.
4. Confirm that the final publishable batch still contains no more than `COUNT` issues and still has a `trading-plan-reviewer` verdict of exactly `APPROVE`.

Create only missing reviewed issues and update only equivalent reviewed planning issues when necessary. Do not modify unrelated issues. Each published body must contain every contract field listed above. Explicit publication counts as approval of those bounded issue contracts, but implementation remains a separate `/work-issue <N> --publish-draft --merge-if-clean` invocation performed one issue at a time for routine work. Human-stop issues must instead say that the draft PR remains `READY_FOR_HUMAN` and must not be merged by Codex.

After publication, report the ordered issue numbers and links, whether each was created or reused/updated, the current phase and dependency order, reviewer verdict, and any remaining risks. Never begin implementation from `/plan-project` itself.
