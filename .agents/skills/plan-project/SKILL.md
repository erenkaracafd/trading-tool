---
name: plan-project
description: Derive and independently review Trading Tool's next bounded issue contracts from current code, tests, roadmap, phase status, and GitHub history. Use for /plan-project, queue replenishment inside /run-project, or planning the next issue or phase without losing engineering quality.
---

# Plan the next project work

Invocation: `/plan-project [--publish-issues] [--count 1|2|3]`

Parse `$ARGUMENTS` as zero or one literal `--publish-issues` flag and zero or one `--count` followed by exactly `1`, `2`, or `3`, in either order. Reject unknown, positional, duplicate, missing, or extra arguments. Default to `COUNT=3`. Publication is disabled unless `--publish-issues` is present.

This workflow plans only. Never edit repository files, create or switch branches, stage, commit, push, create pull requests, implement code, mark ready, merge, enable auto-merge, close issues, or perform destructive cleanup. The publication flag authorizes only the reviewed GitHub issue writes defined below.

## Establish verified current state

1. Read `AGENTS.md`, `ARCHITECTURE.md`, `BUGS.md`, `PROJECT_STATUS.md`, and only relevant designs/ADRs.
2. Inspect actual code and tests, git history, merged PRs, all relevant open and closed issues, and active PRs. Measure tests when a current result is required for an honest contract.
3. Reconcile stale prose against merged commits, code, and measured tests. Treat issues/PRs as the cross-session workflow record, never as proof of implementation by themselves.
4. Identify the current phase, its completion contract, incomplete dependencies, safety risks, and smallest coherent next product value. Never hard-code a past issue as the next task.
5. Classify the current phase as `IN_PROGRESS`, `COMPLETE`, or `BLOCKED`, citing evidence. Cross into the next architecture phase only when `COMPLETE` is proved by merged behavior, tests, and truthful status.

## Resolve decisions without hiding them

Use evidence-backed, reversible implementation choices already allowed by the architecture; record the choice and rationale in the issue contract. Stop without proposing implementation when safe scope requires an architecture/ADR change, material product choice, provider commercial assumption, dependency change, irreversible action, security decision, or another mandatory human-stop category. Never disguise an unresolved decision as coding work.

## Build and independently review the plan

Propose at most `COUNT` ordered implementation issues. Keep all candidates inside the verified current phase. If the first candidate completes that phase, do not pre-plan the next phase in the same batch; `/run-project` must verify the merge and start a fresh planning pass across the boundary.

Each candidate must be bounded to one focused branch and draft PR, dependency-ordered, non-overlapping, and explicit about:

- objective, user/product value, phase/sub-phase, and dependencies;
- verified current behavior and evidence;
- allowed and excluded paths;
- domain, API, persistence, execution, and UI contracts where applicable;
- paper-only, provider-independence, deterministic risk/accounting/execution, and compatibility boundaries;
- required focused tests, full suite, compile, diff/scope checks, and protected-data hash;
- a required `PROJECT_STATUS.md` update with delivered behavior, measured baseline, remaining phase scope, and next dependency;
- routine delivery through `/work-issue <N> --publish-draft --merge-if-clean`, or an explicit mandatory-human-stop classification;
- explicit exclusion of later-phase scope, auto-merge, release, and deployment.

Delegate the complete batch to `trading-plan-reviewer`. Revise and re-review until it returns exactly `APPROVE`, or stop with its unresolved blockers. Never publish an unapproved or partially reviewed batch.

## Default: analysis only

Without `--publish-issues`, return the ordered plan, phase classification and evidence, reviewer verdict, unresolved risks, and documentation mismatches. Make no writes.

## Publish reviewed issues

With `--publish-issues`, immediately before writing:

1. Re-fetch main, open PRs, and open/closed issues. Stop on active implementation work or overlap.
2. Search for equivalent contracts. Reuse or update an equivalent open planning issue; treat completed work as ineligible. Never recreate, silently rewrite, or special-case a completed issue.
3. Reconfirm phase classification, dependencies, candidate count, and exact `trading-plan-reviewer: APPROVE`. Re-review any changed contract.

Create only missing reviewed issues and update only equivalent reviewed planning issues. Include the complete contract fields above. Publication approves the bounded contracts, not their implementation. `/run-project` or a separate `/work-issue` invocation must implement exactly one issue at a time.

Return ordered issue numbers/links, created or reused status, phase classification, reviewer verdict, dependencies, remaining phase work, and whether a fresh planning pass is required after the batch's final merge.
