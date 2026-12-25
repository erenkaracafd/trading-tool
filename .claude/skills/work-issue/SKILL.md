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
6. If unrelated uncommitted changes exist, STOP and report them. Do not stash, reset, overwrite, or include them. One exception: a locally modified `trades.json` is the maintainer's paper ledger and is expected. Leave it as it is, never stage it, and continue.
7. Confirm the issue describes an approved implementation task and does not leave a financial design decision open. If requirements conflict with `ARCHITECTURE.md` or require a product/architecture decision not resolved in the issue, STOP and report the decision needed.

## Branch

- Never implement directly on `main`.
- Start from the current `main` on GitHub: `git fetch origin`, then `git switch -c issue-$ARGUMENTS-<short-slug> origin/main`. This works from any branch; `main` itself may be checked out in another worktree.
- If a branch dedicated to this issue already exists, continue on it. If the current branch has commits that are on no remote branch, STOP and report them before leaving it.

## Testing policy

Apply the authoritative [testing policy in AGENTS.md](../../../AGENTS.md#testing-policy). Preserve existing Phase 1/2 tests exactly; this policy authorizes no test cleanup. For Phase 3+, classify validation as low, medium, or high risk and record the behaviors/risks protected, existing coverage reused, minimum meaningful new tests, and exact validation commands. Avoid private-detail tests, redundant layers, and historical test-count targets; prefer representative cases and parameterization for new tests. Full-suite execution is required by shared behavior/architecture impact, justified high risk, or an explicit issue/safety gate, not by issue size or absent CI alone. Documentation/instruction-only changes use appropriate documentation/configuration checks. Report checks not run and retain older full-suite baselines as historical evidence only. Safety guarantees remain unchanged.

GitHub runs the full suite on every pull request to `main` and every push to `main` (`.github/workflows/tests.yml`). Two of those runs are full-suite evidence: the green run on the `main` commit the branch starts from (the baseline before editing) and the green run on the pull request's head commit (afterwards). No other GitHub run counts; without the run you need, run the full suite locally.

## Implementation

1. Select and run baseline validation using the testing policy above. For shared/architectural changes, the baseline before editing is the green GitHub run on the `main` commit the branch starts from (`gh run list --workflow tests.yml --commit <sha>`); if that commit has none, run the full suite locally before editing.
2. Implement the issue in this session. Use the `trading-implementer` subagent only when the issue asks for it.
3. Inspect the resulting diff.
4. Run risk-appropriate validation under the testing policy above. Require the full suite when shared behavior or architecture can be affected, or an explicit issue/safety gate requires it; assess decision/risk/execution/persistence/replay/audit and affected provider/data boundaries as high-risk candidates. The GitHub run on the pull request's head commit is that full-suite evidence (see Publish): run focused tests locally, and the full suite locally only when the issue asks for it or GitHub cannot run it.
5. If tests fail, diagnose and make a focused correction. Do not paper over failures.

## Independent review gate

1. Delegate the finished diff and issue requirements to `trading-reviewer`. Say in the delegation that the full-suite evidence is the GitHub run on the pull request's head commit, checked in Publish step 6, so its absence at review time is not a finding.
2. If verdict is `CHANGES_REQUESTED`, correct only the blocking findings.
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
6. Wait for the GitHub run on the pull request's head commit (`gh run list --commit <sha>`, then `gh run watch <run-id> --exit-status` in the background) and add its link and passed count to the PR body. A red run means the issue is not done: fix what the change broke, repeat the review gate, push and wait again. Report a failure the change did not cause instead of working around it.

## Final response

Return only a compact handoff:

- issue number/title;
- branch;
- commit SHA;
- draft PR number/link;
- changed files;
- test results, with the link and passed count of the GitHub run;
- reviewer verdict;
- remaining risks or `none`;
- anything the planning chat should decide or correct.

Never merge the PR. The project manager/user decides whether it is accepted.