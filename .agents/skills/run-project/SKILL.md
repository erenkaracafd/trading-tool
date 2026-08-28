---
name: run-project
description: Run a bounded sequential queue of approved routine Trading Tool issues through gated implementation, publication, merge, and progress reconciliation.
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
4. Reconcile the actual repository, tests, architecture, `PROJECT_STATUS.md`, bugs, git history, merged work, backlog, dependencies, and active GitHub state. Determine the current phase or sub-phase and the next dependency-ready work from evidence. Never special-case a completed issue as the next task.

## Build or replenish the bounded queue

Maintain an ordered queue no larger than the run's remaining successful-merge capacity. Reuse existing approved, dependency-ready, non-overlapping issues first.

When no eligible open issue exists and run capacity remains, use the approved `/plan-project` contract to derive replacement work from the current repository state. The `/run-project` invocation authorizes `/plan-project --publish-issues --count <remaining-capacity>` only after its independent `trading-plan-reviewer` returns exactly `APPROVE` and all planning publication gates pass.

Queue replenishment is required when capacity remains and the queue is empty; queue exhaustion by itself is not a successful stopping condition unless the planner verifies that no further permitted dependency-ready routine work exists. Do not publish duplicates, modify unrelated issues, exceed `MAX_ISSUES`, manufacture work, or plan a later phase before the current phase's completion evidence is merged. An issue is eligible for automatic progression only when its reviewed contract classifies it as routine and outside every mandatory human-stop category.

Planning remains separate from implementation even within this run. A newly published issue must be re-fetched and verified before implementation begins.

## Execute strictly sequentially

Process exactly one issue at a time in dependency order:

1. Confirm no other implementation branch, active implementation pull request, unresolved review, merge ambiguity, conflicting worktree change, or product/architecture decision blocks the next issue.
2. Confirm the issue contract requires a truthful `PROJECT_STATUS.md` update that records delivered behavior, measured post-change test baseline, remaining current-phase scope, and the next dependency or verified phase-completion state. If it does not, stop and send the issue through reviewed replanning instead of silently widening implementation scope.
3. Execute the complete `/work-issue <N> --publish-draft --merge-if-clean` contract. Use one dedicated branch, one issue-owned commit set, one pull request, one `trading-reviewer` cycle, one `trading-merge-guardian` decision, and one merge decision for that issue.
4. Count the issue only after the work-issue contract verifies the PR merged, the issue closed, `origin/main` contains the merge commit, and clean local `main` was fast-forwarded to `origin/main`.
5. Perform the mandatory post-merge progress checkpoint below before selecting, planning, or implementing another issue.

A bounded planning batch may describe an ordered queue, but never implement, issue-review, publish pull requests for, or merge two issues in parallel. Never start the next issue while the current issue has an open PR, pending or blocking review, failed or missing evidence, uncertain merge result, conflict, external change, or unresolved decision. Failed or stopped issues do not consume the successful-merge count, but the run stops rather than skipping them or selecting another issue.

## Mandatory post-merge progress checkpoint

After every verified merge:

1. Re-fetch `origin/main`, the merged PR and issue, open issues and pull requests, and fast-forward clean local `main` to the verified remote head.
2. Re-read `ARCHITECTURE.md`, `BUGS.md`, `PROJECT_STATUS.md`, relevant design/ADR records, the merged diff, and measured test evidence needed to understand the new state.
3. Verify that the merged issue updated `PROJECT_STATUS.md` truthfully with delivered behavior, the actual test baseline, remaining current-phase scope, and the next dependency or phase-completion state. Stop on a missing, stale, contradictory, or unsupported status checkpoint.
4. Reconcile the current phase from merged evidence. Determine whether the phase remains in progress, is blocked by an unresolved decision, or is complete. Do not cross into the next phase unless completion of the preceding phase is evidenced on `main` and the architecture permits the transition.
5. Reconcile the remaining open issue queue against the new state. Drop completed or no-longer-eligible work from consideration; never silently rewrite an unrelated issue.
6. If successful-merge capacity remains, select the next verified dependency-ready routine issue. If none exists, run the reviewed planning/publication flow to replenish the queue. If planning proves no further permitted routine work exists, finish the run cleanly. If planning or phase reconciliation reveals a mandatory human blocker, stop fail-closed.
7. Require forward progress between iterations: a new verified merge, a newly published dependency-ready issue, or a clean terminal determination that no permitted work remains. If the state would repeat without one of those outcomes, stop rather than loop.

## Fail-closed stops

Stop immediately on any work-issue mandatory human-stop condition, failed test or validation, `CHANGES_REQUESTED`, `MERGE_BLOCKED`, malformed reviewer verdict, authentication or network failure, rate limit, merge conflict, unexpected external change, active overlap, unclean worktree, missing evidence, stale or contradictory gate, unresolved architecture/product decision, provider commercial assumption, missing required status update, phase-boundary ambiguity, or no-progress loop. Never weaken, retry blindly, reinterpret, or bypass a gate to keep the queue moving.

Preserve all local and remote work. Return one concise blocker handoff containing the exact issue, branch, draft PR, reviewed head SHA, failing evidence, current phase/state, and required human action. Do not start another issue.

## Completion report

Stop when `MAX_ISSUES` issues have merged successfully or reviewed reconciliation proves no further dependency-ready routine issue is permitted in the current project state. Report, in order:

- each issue and pull request;
- its reviewed commit SHA and verified merge SHA;
- exact focused, full-suite, compile, diff, scope, and protected-data results;
- `trading-reviewer` and `trading-merge-guardian` verdicts;
- each post-merge progress checkpoint and the resulting phase/dependency decision;
- local-main fast-forward verification;
- any newly published ordered backlog;
- remaining risks and architecture or documentation mismatches.
