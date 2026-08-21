---
name: run-project
description: Run a bounded sequential queue of approved routine Trading Tool issues through gated implementation, publication, and merge.
disable-model-invocation: true
---

# Run a bounded project queue

Invocation: `/run-project [--max-issues 1|2|3]`

Parse `$ARGUMENTS` as either empty or exactly the literal flag `--max-issues` followed by one value from `1`, `2`, or `3`. Reject unknown, positional, duplicate, missing, or extra arguments. Set `MAX_ISSUES` to 3 when the flag is absent. Three is the hard maximum.

This invocation explicitly authorizes at most `MAX_ISSUES` successfully merged routine issues in this run. It authorizes the planning issue publication needed for the bounded queue and, for each selected issue, the exact behavior of `/work-issue <N> --publish-draft --merge-if-clean`. It grants no authority outside those contracts: never deploy, release, enable real-money behavior, enable auto-merge, delete branches, force push, rebase, rewrite history, perform destructive cleanup, or modify unrelated repository or GitHub state.

## Start from verified state

1. Read `AGENTS.md`, this skill, `.agents/skills/plan-project/SKILL.md`, and `.agents/skills/work-issue/SKILL.md` completely. Follow every nested contract rather than abbreviating its gates.
2. Verify the repository, GitHub authentication, branch, worktree, untracked files, remotes, open issues, and open pull requests. Stop without stashing, resetting, cleaning, or absorbing anything if unrelated work exists or any state is ambiguous.
3. Require clean local `main`; fetch `origin`, switch to `main`, and fast-forward to `origin/main` using fast-forward-only. Never overwrite local commits or changes.
4. Reconcile the actual repository, tests, architecture, status, git history, merged work, backlog, dependencies, and active GitHub state. Existing approved issue #50 is the current first dependency-ready product task and must be preserved, selected first, and never recreated or silently rewritten unless it is already completed or a verified blocker makes it ineligible.

## Build the bounded queue

Use the approved `/plan-project` contract to inspect or form an ordered queue of no more than the run's remaining merge capacity. Reuse existing approved, dependency-ready, non-overlapping issues. When additional issues are needed, the `/run-project` invocation authorizes `/plan-project --publish-issues --count <remaining-capacity>` only after its independent `trading-plan-reviewer` returns exactly `APPROVE` and all planning publication gates pass.

Do not publish duplicates, modify unrelated issues, exceed `MAX_ISSUES`, or plan later phases. An issue is eligible for automatic progression only when its reviewed contract classifies it as routine and outside every mandatory human-stop category. Planning remains separate from implementation even within this run.

## Execute strictly sequentially

Process exactly one issue at a time in dependency order:

1. Confirm no other implementation branch, active implementation pull request, unresolved review, merge ambiguity, conflicting worktree change, or product/architecture decision blocks the next issue.
2. Execute the complete `/work-issue <N> --publish-draft --merge-if-clean` contract. Use one dedicated branch, one issue-owned commit set, one pull request, one `trading-reviewer` cycle, one `trading-merge-guardian` decision, and one merge decision for that issue.
3. Count the issue only after the work-issue contract verifies the PR merged, the issue closed, `origin/main` contains the merge commit, and clean local `main` was fast-forwarded to `origin/main`.
4. Re-fetch repository and GitHub state. Only then select the next dependency-ready issue, and only if the number of successful merges remains below `MAX_ISSUES`.

A bounded planning batch may describe an ordered queue, but never implement, issue-review, publish pull requests for, or merge two issues in parallel. Never start the next issue while the current issue has an open PR, pending or blocking review, failed or missing evidence, uncertain merge result, conflict, external change, or unresolved decision. Failed or stopped issues do not consume the successful-merge count, but the run stops rather than skipping them or selecting another issue.

## Fail-closed stops

Stop immediately on any work-issue mandatory human-stop condition, failed test or validation, `CHANGES_REQUESTED`, `MERGE_BLOCKED`, malformed reviewer verdict, authentication or network failure, rate limit, merge conflict, unexpected external change, active overlap, unclean worktree, missing evidence, stale or contradictory gate, or unresolved architecture/product decision. Never weaken, retry blindly, reinterpret, or bypass a gate to keep the queue moving.

Preserve all local and remote work. Return one concise blocker handoff containing the exact issue, branch, draft PR, reviewed head SHA, failing evidence, current state, and required human action. Do not start another issue.

## Completion report

Stop when `MAX_ISSUES` issues have merged successfully or no further reviewed dependency-ready routine issue remains. Report, in order:

- each issue and pull request;
- its reviewed commit SHA and verified merge SHA;
- exact focused, full-suite, compile, diff, scope, and protected-data results;
- `trading-reviewer` and `trading-merge-guardian` verdicts;
- local-main fast-forward verification;
- remaining ordered backlog, risks, and architecture or documentation mismatches.
