---
name: work-issue
description: Implement one approved GitHub issue in this repository through implementation, tests, review, commit, push, and draft PR preparation.
disable-model-invocation: true
---

# Work one approved GitHub issue

Issue argument: `$ARGUMENTS`

## Preconditions

1. Verify `gh` is installed and authenticated.
2. Verify the current directory is this repository.
3. Read the issue with `gh issue view $ARGUMENTS` including title and body.
4. Read `CLAUDE.md`, `ARCHITECTURE.md`, and `BUGS.md` as required by project instructions.
5. Inspect `git status`, current branch, and recent commits.
6. If unrelated uncommitted changes exist, STOP and report them. Do not stash, reset, overwrite, or include them.
7. Confirm the issue describes an approved implementation task. If requirements conflict with `ARCHITECTURE.md` or require a product/architecture decision not resolved in the issue, STOP and report the decision needed.

## Branch

- Never implement directly on `main`.
- If currently on `main`, create and switch to a focused branch named `issue-$ARGUMENTS-<short-slug>`.
- If already on a non-main branch, ensure it is clearly dedicated to this issue; otherwise STOP rather than mixing tasks.

## Testing policy

Apply the authoritative [testing policy in AGENTS.md](../../../AGENTS.md#testing-policy). Preserve existing Phase 1/2 tests exactly; this policy authorizes no test cleanup. For Phase 3+, classify validation as low, medium, or high risk and record the behaviors/risks protected, existing coverage reused, minimum meaningful new tests, and exact validation commands. Avoid private-detail tests, redundant layers, and historical test-count targets; prefer representative cases and parameterization for new tests. Full-suite execution is required by shared behavior/architecture impact, justified high risk, or an explicit issue/safety gate, not by issue size or absent CI alone. Documentation/instruction-only changes use appropriate documentation/configuration checks. Report checks not run and retain older full-suite baselines as historical evidence only. Safety guarantees remain unchanged.

## Implementation

1. Select and run baseline validation using the testing policy above. For shared/architectural changes, run the full suite before editing.
2. Delegate implementation to the `trading-implementer` subagent with the complete issue requirements, risk classification, validation rationale, and any relevant findings.
3. Inspect the resulting diff yourself.
4. Run risk-appropriate validation under the testing policy above. Require the full suite when shared behavior or architecture can be affected, or an explicit issue/safety gate requires it; assess decision/risk/execution/persistence/replay/audit and affected provider/data boundaries as high-risk candidates.
5. If tests fail, diagnose and delegate a focused correction to `trading-implementer`. Do not paper over failures.

## Independent review gate

1. Delegate the finished diff and issue requirements to `trading-reviewer`.
2. If verdict is `CHANGES_REQUESTED`, send only the blocking findings back to `trading-implementer` for correction.
3. Re-run affected tests after every correction.
4. Re-run `trading-reviewer` after corrections.
5. Do not declare completion until the reviewer returns `APPROVE` and required tests pass.

## Publish

After approval:

1. Inspect final `git status` and `git diff` for unrelated changes, secrets, generated files, and accidental data modifications.
2. Commit only files belonging to the issue with a concise message referencing the issue number.
3. Push the branch to origin.
4. Open a **draft pull request** against `main` using `gh pr create --draft`.
5. PR body must include:
   - `Closes #$ARGUMENTS`
   - what changed;
   - why;
   - tests run and results;
   - reviewer verdict;
   - remaining risks/known limitations;
   - any architecture/documentation mismatch discovered.

## Final response

Return only a compact handoff:

- issue number/title;
- branch;
- commit SHA;
- draft PR number/link;
- changed files;
- test results;
- reviewer verdict;
- remaining risks or `none`.

Never merge the PR. The project manager/user decides whether it is accepted.