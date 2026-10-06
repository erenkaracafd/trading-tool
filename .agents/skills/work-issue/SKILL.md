---
name: work-issue
description: Implement one approved GitHub issue, verify it locally, and optionally publish or merge exactly one PR when explicitly authorized.
disable-model-invocation: true
---

# Work one approved GitHub issue

Invocation: `/work-issue <issue-number> [--publish-draft] [--merge-if-clean]`

Parse `$ARGUMENTS` as exactly one positive issue number plus zero or one of each literal flag `--publish-draft` and `--merge-if-clean`, in any order. Reject zero, negative, duplicate, unknown, or extra positional arguments. `--merge-if-clean` is invalid unless `--publish-draft` is also present. Set `ISSUE_NUMBER` from the number. Publication is disabled unless `--publish-draft` is present; merge authorization is disabled unless both flags are present.

## Safety and scope

- Do not invoke Claude, DeepSeek, or anything under `tools/automation/**`.
- Never stash, reset, overwrite, absorb, or destructively clean working-tree changes.
- Inspect all tracked and untracked changes. Preserve pre-existing issue-owned work and treat it as unverified. Stop if unrelated changes overlap the task or cannot be safely separated.
- Work only in paths explicitly allowed by the issue. Do not expand scope for cleanup or convenience.
- Never implement directly on `main`. Use or create one issue-dedicated branch; reuse a matching branch rather than creating a duplicate.
- Never use `git add .`, `git add -A`, or `git add --all`.

## Testing policy

Apply the authoritative [testing policy in AGENTS.md](../../../AGENTS.md#testing-policy). Preserve existing Phase 1/2 tests exactly; this policy authorizes no test cleanup. For Phase 3+, classify validation as low, medium, or high risk and record the behaviors/risks protected, existing coverage reused, minimum meaningful new tests, and exact validation commands. Avoid private-detail tests, redundant layers, and historical test-count targets; prefer representative cases and parameterization for new tests. Full-suite execution is required by shared behavior/architecture impact, justified high risk, or an explicit issue/safety gate, not by issue size or absent CI alone. Documentation/instruction-only changes use appropriate documentation/configuration checks. Report checks not run and retain older full-suite baselines as historical evidence only. Safety guarantees remain unchanged.

## Establish the contract and baseline

1. Verify the current repository and GitHub authentication.
2. Read issue `ISSUE_NUMBER` in full, including comments and handoff notes. Record its requirements, allowed paths, exclusions, dependencies, and acceptance checks.
3. Read `AGENTS.md`, relevant `ARCHITECTURE.md` sections, and `BUGS.md`.
4. Inspect the current branch, working-tree status, diff, and recent git history. Reconcile documentation with actual commits and tests.
5. If the issue conflicts with the architecture or leaves a required product decision unresolved, stop and report the blocker.
6. Select and run baseline validation using the testing policy above. Run the full suite before editing when the issue affects shared behavior or architecture.

## Implement and validate

1. Delegate the bounded implementation to `trading-implementer`, including the full contract, allowed paths, existing-work warning, risk classification, validation rationale, and baseline evidence.
2. Inspect the actual diff and correct import artifacts, merged words, mojibake, malformed TOML, or encoding defects within issue scope.
3. Run focused tests first and the full suite when required by impact or by the issue. Never weaken tests or hide failures.
4. Run all issue-specific parse, compile, formatting, scope, secret/generated-junk, and protected-data checks. Record exact commands and results.
5. Delegate a final read-only contract-versus-diff review to `trading-reviewer`.
6. For `CHANGES_REQUESTED`, send the concrete blockers to `trading-implementer`, rerun affected validation, and review again. Completion requires required tests passing and an `APPROVE` verdict.

## Default: local-only

Without `--publish-draft`, do not stage, commit, push, or create/update a pull request. Stop with a verified local diff and a compact handoff containing the issue, branch, changed files, behavior/why, exact tests and results, reviewer verdict, risks/limitations, protected-data result when applicable, and architecture/documentation mismatches.

## Optional publication: `--publish-draft`

The flag authorizes only staging the issue's explicit allowed paths, one commit, pushing the issue branch, and creating or reusing exactly one draft pull request for that issue. Without `--merge-if-clean`, it does not authorize ready-for-review, merge, auto-merge, branch deletion, unrelated files, destructive cleanup, or any other publication action.

After validation and reviewer approval:

1. Reinspect status and diffs for scope, secrets, generated junk, and protected data.
2. Stage each verified issue-owned path explicitly with `git add -- <path>...`; inspect the staged diff and abort if anything else is staged.
3. Commit with a concise message referencing the issue. Run the issue-required final checks against that clean committed tree so the evidence is bound to its exact SHA, then push only the issue branch.
4. Search for an existing matching pull request by repository, head branch, and issue. Reuse it if present; never open a duplicate or retry creation blindly when the result is uncertain.
5. Otherwise create exactly one draft pull request against the issue's required base (normally `main`). Do not mark it ready or merge it unless the invocation also contains `--merge-if-clean` and every gate below succeeds.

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

## Optional merge: `--merge-if-clean`

This literal flag, valid only together with `--publish-draft`, authorizes ready-for-review and a normal merge commit for this exact `ISSUE_NUMBER` only. It does not authorize a second issue, unrelated GitHub writes, issue rewriting, auto-merge or merge queues, force pushes, rebases, history rewriting, branch deletion, destructive cleanup, releases, or deployments. Keep the existing local-only and draft-only behavior unchanged when the flag is absent.

After implementation, final local validation, `trading-reviewer` `APPROVE`, explicit-path commit, push, and creation or reuse of exactly one draft pull request, record the locally reviewed and pushed 40-character `HEAD_SHA`. Immediately before any merge action, re-fetch the issue, base, and matching pull request from GitHub; do not rely on earlier observations or local assumptions.

### Mandatory human stops

Even with merge authorization, leave the pull request draft and return `READY_FOR_HUMAN` when the issue or actual diff involves any of:

- real-money trading or relaxation of the paper-only boundary;
- credentials, secrets, authentication, authorization, or security policy;
- dependency manifests, lockfiles, GitHub workflow changes, or architecture-protected legacy workflow paths (`.claude/**`, `CLAUDE.md`, or `tools/automation/**`);
- `trades.json` or another explicitly protected data file;
- destructive schema or data migration, data deletion, or irreversible cleanup;
- an architecture or ADR change, or an unresolved product decision;
- an issue that explicitly requires human review;
- any failed, missing, ambiguous, stale, or contradictory gate evidence.

Routine paper-only product changes, including deterministic risk, accounting, persistence, or execution controls, are merge-eligible only when the issue explicitly approves them and every local, reviewer, protected-data, remote-diff, and exact-SHA gate succeeds. A mandatory stop cannot be waived merely to finish the run. This workflow-bootstrap issue (#57) must remain a draft under the rules that existed when it began and must not use its newly added merge authority on itself.

### Remote merge gate

Before asking the merge guardian, prove all of the following from freshly fetched local and GitHub state:

1. Exactly one matching pull request exists in the expected repository. It is open and still draft, targets the required base (normally `main`), uses the issue branch as its head, links the exact issue, and its body contains `Closes #<ISSUE_NUMBER>`.
2. The remote PR head SHA exactly equals `HEAD_SHA`, the locally reviewed and pushed commit. Determine the merge command's expected head SHA from this value; never merge a different SHA.
3. GitHub reports the PR clean and mergeable. Re-fetch the base and confirm base movement has introduced neither a conflict nor a stale or invalid issue dependency assumption.
4. The remote changed-file set exactly equals the locally reviewed issue-owned changed-file set, and every changed path is issue-allowed. The remote commit set is expected and contains no extra commits. Reinspect the remote diff for secrets, credentials, generated junk, debug output, protected-data changes, or other unreviewed content.
5. There are no unresolved review threads, change-requesting reviews, or blocking review comments. The independent local `trading-reviewer` verdict for this exact diff is `APPROVE`.
6. Every issue-required focused test, full suite, compile, diff, scope, encoding, and protected-data/hash check has passed on `HEAD_SHA`. Do not substitute older or working-tree-only evidence.
7. If required GitHub checks exist, all apply to `HEAD_SHA`, are complete, and succeeded; none may be pending, skipped when required, cancelled, timed out, neutral when success is required, or failed. If the repository has no configured CI checks, require and report the complete issue-specific local validation and full-suite evidence when required by the testing policy or an explicit gate; record the rationale when no full suite is required instead of inventing a CI result.

Any absent, stale, conflicting, or uncertain result is a failed gate. Stop with the exact evidence needed; never weaken or infer a pass.

Delegate a final read-only review of the freshly fetched remote state, issue contract, reviewed diff, `HEAD_SHA`, validation evidence, checks, reviews, threads, comments, protected paths, base state, and mandatory stops to `trading-merge-guardian`. It must return exactly one of:

```text
MERGE_APPROVED <40-character-head-sha>
```

or:

```text
MERGE_BLOCKED
1. <concrete blocking finding>
2. <additional blocking finding>
```

Proceed only when the verdict is `MERGE_APPROVED <HEAD_SHA>` with an exact case-sensitive 40-character SHA match. `MERGE_BLOCKED`, malformed output, or approval for any other SHA is fail-closed and leaves the PR draft.

### Merge and post-merge verification

After exact-SHA approval only:

1. Re-fetch the PR once more and confirm its head is still `HEAD_SHA` and every remote gate remains true.
2. Mark that exact PR ready for review.
3. Merge it using the repository's normal merge-commit method while passing `HEAD_SHA` as the expected head SHA (for example, GitHub CLI `--match-head-commit HEAD_SHA`). Never use force, rebase, squash in place of the normal method, auto-merge, or branch deletion.
4. Re-fetch GitHub state and verify the PR is merged, the linked issue is closed, and `origin/main` contains the reported merge commit. Any ambiguity is a stop; do not retry blindly.
5. Only after those remote facts are verified, require a clean working tree, switch to local `main`, fetch, and fast-forward it to `origin/main` using fast-forward-only. Never reset or overwrite local work.
6. Report the issue, PR, reviewed head SHA, merge SHA, validation evidence, reviewer and merge-guardian verdicts, protected-data result, and remaining backlog or risks.
