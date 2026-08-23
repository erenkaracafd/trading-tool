---
name: run-project
description: Continuously advance Trading Tool through reviewed planning, one-issue implementation, exact-SHA validation, routine merge, phase reconciliation, and queue replenishment. Use when the user invokes /run-project or asks Codex to keep developing the project with minimal intervention.
---

# Advance the project autonomously

Invocation: `/run-project [--max-issues 1|2|3|5|10 | --until-blocked]`

Parse `$ARGUMENTS` as empty, exactly `--max-issues` followed by one of `1`, `2`, `3`, `5`, or `10`, or exactly `--until-blocked`. Reject all other arguments. Default to `MAX_ISSUES=3`. Set `MAX_ISSUES=10` for `--until-blocked`; this is a long-horizon bounded run, not unlimited authorization.

This invocation authorizes at most `MAX_ISSUES` successfully merged routine issues. It also authorizes the planning issue publication needed to replenish the queue and, for every selected issue, the exact `/work-issue <N> --publish-draft --merge-if-clean` contract. Never deploy, release, enable real-money behavior or auto-merge, delete branches, force push, rebase, rewrite history, perform destructive cleanup, or mutate unrelated repository or GitHub state.

## Start from verified state

1. Read `AGENTS.md`, this skill, `.agents/skills/plan-project/SKILL.md`, and `.agents/skills/work-issue/SKILL.md` completely.
2. Verify repository identity, GitHub authentication, branch, worktree, untracked files, remotes, open and closed issues, and open pull requests. Stop without stashing, resetting, cleaning, or absorbing unrelated work when any state is ambiguous.
3. Require clean local `main`; fetch `origin`, switch to `main`, and fast-forward to `origin/main` using fast-forward-only.
4. Reconcile actual code, tests, architecture, `PROJECT_STATUS.md`, `BUGS.md`, relevant designs/ADRs, git history, merged work, backlog, dependencies, and GitHub state. Derive the current phase dynamically; never hard-code an issue number or assume prose is current.
5. Record the starting main SHA, measured test baseline when needed, current phase, completed phase evidence, unresolved decisions, eligible open work, and remaining merge capacity.

## Maintain a rolling reviewed queue

Keep at most three reviewed dependency-ordered issue contracts queued at once. Reuse existing approved, non-overlapping, dependency-ready issues before publishing new ones.

An empty queue is not a completion condition while verified architecture or status work remains. When no eligible issue exists and merge capacity remains:

1. Invoke the complete `/plan-project --publish-issues --count <min(3, remaining-capacity)>` contract.
2. Require an exact `trading-plan-reviewer: APPROVE` for the final batch.
3. Re-fetch the created or reused issues and confirm their bodies exactly preserve the reviewed contracts.
4. Select only the first dependency-ready routine issue. Never implement two planned issues in parallel.

Do not publish duplicates or later-phase work. A candidate is automatically executable only when its reviewed contract is routine and outside every mandatory human-stop category.

## Execute one issue and verify the merge

For the selected issue:

1. Confirm no other implementation branch, active implementation pull request, unresolved review, merge ambiguity, conflicting worktree change, or unresolved decision blocks it.
2. Execute the complete `/work-issue <N> --publish-draft --merge-if-clean` contract with one branch, one issue-owned commit set, one draft PR, one `trading-reviewer` cycle, one `trading-merge-guardian` decision, and one merge decision.
3. Require the issue to update `PROJECT_STATUS.md` with delivered behavior, exact measured test baseline, remaining phase scope, and next dependency. Reject vague completion claims or a status update copied from the issue body without code/test evidence.
4. Count the issue only after GitHub reports the exact reviewed PR merged, the issue closed, `origin/main` contains the merge commit, and clean local `main` is fast-forwarded to `origin/main`.

## Mandatory post-merge progress checkpoint

After every verified merge, do not immediately trust the previous queue or plan. Re-fetch and reconcile the new main and GitHub state before selecting more work:

1. Verify the merged behavior in code and tests and confirm `PROJECT_STATUS.md` truthfully records it.
2. Determine whether the current phase is still incomplete, complete, or blocked. Phase completion requires merged implementation evidence, required tests, truthful status, and no unresolved in-phase contract; an issue title or closed milestone is not proof.
3. If the phase remains incomplete, plan only its smallest next coherent value.
4. If the phase is complete, identify the next phase permitted by `ARCHITECTURE.md` dependency order and start a fresh reviewed planning pass. Never carry speculative next-phase issues across an unverified phase boundary.
5. Revalidate every previously queued issue against the new main. Update through `/plan-project` and re-review when its assumptions changed; skip already completed work without opening a duplicate.
6. Write a concise durable checkpoint in the run report: old/new main SHA, merged issue/PR, current phase, completion evidence, remaining capacity, queue state, and next action.

Then replenish the queue if needed and repeat the one-issue execution loop. A successful merge is the only progress event. If an iteration creates no merge and no mandatory human handoff, stop `BLOCKED` instead of looping.

## Decision and safety policy

Codex may make evidence-backed, reversible implementation choices already permitted by the architecture when the issue records the rationale and tests the contract. Stop for human direction when safe scoping depends on:

- changing the architecture or an ADR;
- real-money trading or relaxing the paper-only boundary;
- credentials, secrets, authentication, authorization, or security policy;
- dependencies, lockfiles, GitHub workflows, or protected data;
- destructive or irreversible migration, deletion, or cleanup;
- provider pricing, commercial terms, or unverified capabilities;
- a material product choice with multiple incompatible outcomes;
- any missing, stale, contradictory, or ambiguous gate evidence.

Mandatory-stop work remains a draft PR in `READY_FOR_HUMAN`. Preserve it and do not start another issue.

## Fail closed

Stop immediately on failed validation, `CHANGES_REQUESTED`, `MERGE_BLOCKED`, malformed reviewer output, authentication/network/rate-limit failure, merge conflict, unexpected external change, active overlap, dirty worktree, missing evidence, no-progress iteration, or unresolved decision. Never weaken, reinterpret, or bypass a gate to continue.

Return a blocker handoff containing the exact phase, issue, branch, draft PR, reviewed SHA, failing evidence, preserved state, and required human action.

## Completion

Stop only when one of these is true:

- `MAX_ISSUES` routine issues have merged successfully;
- the architecture roadmap's current approved objective is verified complete and the planner finds no legitimate next phase or issue;
- a mandatory human-stop or fail-closed blocker occurs.

Do not stop merely because the open-issue queue is empty. Report each issue/PR/SHA, exact validation and reviewer verdicts, every phase transition, current main, remaining ordered backlog, risks, documentation mismatches, and the exact resume command when merge capacity was exhausted.
