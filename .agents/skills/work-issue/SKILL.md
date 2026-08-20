---
name: work-issue
description: Implement one approved GitHub issue, verify it locally, and optionally publish exactly one draft PR when explicitly authorized.
disable-model-invocation: true
---

# Work one approved GitHub issue

Invocation: `/work-issue <issue-number> [--publish-draft]`

Parse `$ARGUMENTS` as exactly one positive issue number plus the optional literal flag `--publish-draft`; reject unknown or duplicate arguments. Set `ISSUE_NUMBER` from the number. Publication is disabled unless the invocation explicitly contains `--publish-draft`.

## Safety and scope

- Do not invoke Claude, DeepSeek, or anything under `tools/automation/**`.
- Never stash, reset, overwrite, absorb, or destructively clean working-tree changes.
- Inspect all tracked and untracked changes. Preserve pre-existing issue-owned work and treat it as unverified. Stop if unrelated changes overlap the task or cannot be safely separated.
- Work only in paths explicitly allowed by the issue. Do not expand scope for cleanup or convenience.
- Never implement directly on `main`. Use or create one issue-dedicated branch; reuse a matching branch rather than creating a duplicate.
- Never use `git add .`, `git add -A`, or `git add --all`.

## Establish the contract and baseline

1. Verify the current repository and GitHub authentication.
2. Read issue `ISSUE_NUMBER` in full, including comments and handoff notes. Record its requirements, allowed paths, exclusions, dependencies, and acceptance checks.
3. Read `AGENTS.md`, relevant `ARCHITECTURE.md` sections, and `BUGS.md`.
4. Inspect the current branch, working-tree status, diff, and recent git history. Reconcile documentation with actual commits and tests.
5. If the issue conflicts with the architecture or leaves a required product decision unresolved, stop and report the blocker.
6. Run focused baseline tests. Run the full suite before editing when the issue affects shared behavior or architecture.

## Implement and validate

1. Delegate the bounded implementation to `trading-implementer`, including the full contract, allowed paths, existing-work warning, and baseline evidence.
2. Inspect the actual diff and correct import artifacts, merged words, mojibake, malformed TOML, or encoding defects within issue scope.
3. Run focused tests first and the full suite when required by impact or by the issue. Never weaken tests or hide failures.
4. Run all issue-specific parse, compile, formatting, scope, secret/generated-junk, and protected-data checks. Record exact commands and results.
5. Delegate a final read-only contract-versus-diff review to `trading-reviewer`.
6. For `CHANGES_REQUESTED`, send the concrete blockers to `trading-implementer`, rerun affected validation, and review again. Completion requires required tests passing and an `APPROVE` verdict.

## Default: local-only

Without `--publish-draft`, do not stage, commit, push, or create/update a pull request. Stop with a verified local diff and a compact handoff containing the issue, branch, changed files, behavior/why, exact tests and results, reviewer verdict, risks/limitations, protected-data result when applicable, and architecture/documentation mismatches.

## Optional publication: `--publish-draft`

The flag authorizes only staging the issue's explicit allowed paths, one commit, pushing the issue branch, and creating or reusing exactly one draft pull request for that issue. It does not authorize ready-for-review, merge, auto-merge, branch deletion, unrelated files, destructive cleanup, or any other publication action.

After validation and reviewer approval:

1. Reinspect status and diffs for scope, secrets, generated junk, and protected data.
2. Stage each verified issue-owned path explicitly with `git add -- <path>...`; inspect the staged diff and abort if anything else is staged.
3. Commit with a concise message referencing the issue, then push only the issue branch.
4. Search for an existing matching pull request by repository, head branch, and issue. Reuse it if present; never open a duplicate or retry creation blindly when the result is uncertain.
5. Otherwise create exactly one draft pull request against the issue's required base (normally `main`). Never mark it ready or merge it.

The draft PR body is the canonical handoff and must include:

- `Closes #<ISSUE_NUMBER>`;
- behavior changed and why;
- changed files;
- exact test/check commands and results;
- independent reviewer verdict;
- remaining risks and limitations;
- protected-data verification when applicable;
- architecture/documentation mismatches.

Return a compact handoff with the issue, branch, commit SHA, draft PR link, changed files, exact validation results, reviewer verdict, risks, protected-data result when applicable, and documentation mismatches.
