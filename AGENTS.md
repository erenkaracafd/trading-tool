# Codex Project Instructions

> **Status (2026-12-25):** Codex is no longer used in this repository. Claude Code follows [`CLAUDE.md`](CLAUDE.md).
> This file stays because its [testing policy](#testing-policy) and [code review rules](#code-review-rules) apply to every
> agent. The `/plan-project`, `/run-project` and Codex merge rules below are inactive.

## Source of truth

Before changing the repository:

1. Read `ARCHITECTURE.md` as the architectural contract.
2. Read `BUGS.md` for known behavior and dispositions.
3. Inspect actual git history, branch, and working-tree status; reconcile stale documentation against commits and tests.
4. Run the tests relevant to the approved change, plus the full suite when shared behavior or architecture can be affected.

Stop and report any conflict between the requested work and `ARCHITECTURE.md`; do not improvise a new architecture.

## Product and scope boundaries

- Paper trading only unless a separately approved future phase changes that boundary.
- Preserve provider independence and keep provider-specific behavior behind adapters.
- AI must never bypass deterministic risk, accounting, persistence, or execution controls.
- Preserve compatibility unless the approved issue explicitly authorizes a breaking change.
- Make the smallest coherent change for the approved issue; do not implement later roadmap phases.
- Do not perform unrelated cleanup, refactors, renames, formatting sweeps, or dependency upgrades.
- Do not hide failures with broad exception handling, silent fallbacks, or skipped tests.
- Do not weaken or delete tests merely to make the suite pass unless the issue explicitly changes the tested contract.

## Testing policy

Phase 1-2 keep their existing heavy regression baseline. Phase 3+ uses the minimum meaningful tests required by actual risk, while retaining strict protection around safety-critical trading boundaries.

- Preserve all existing Phase 1/2 tests as the established architectural and regression safety baseline. This policy does not authorize deleting, consolidating, rewriting, parameterizing, weakening, or otherwise cleaning up those tests; they remain valid regression coverage for the foundation.
- Starting with Phase 3, new tests must be risk-based, minimal, behavior-focused, and non-redundant. Test count and historical test-density are not deliverables; behavioral confidence and protection of meaningful risks are the goals.
- A new test should normally protect a new externally observable behavior or contract, a meaningful regression risk, a critical failure mode, trading/risk/execution integrity, an external provider/data boundary, or persistence/audit/replay correctness.
- Avoid testing private implementation details or internal helper structure unless that structure is itself an intentional contract. Avoid duplicating behavior across unit, integration, characterization, and acceptance layers without a concrete risk-based reason. Prefer representative cases and parameterization for new tests over many nearly identical edge-case tests.
- Classify Phase 3+ validation effort by risk before implementation: low risk requires focused tests for changed behavior; medium risk requires focused feature/subsystem tests plus directly affected boundaries; high risk, especially decision/risk/execution/persistence/replay/audit changes, requires broader regression coverage and full-suite validation when justified.
- Full-suite execution is risk-triggered, not automatic for every small Phase 3+ change. Run the full suite when shared behavior or architecture can be affected, or an explicit issue or safety-critical repository gate requires it. Documentation/instruction-only changes require appropriate diff, scope, link, encoding, and configuration checks rather than application tests.
- GitHub runs the full suite for every pull request to `main` and every push to `main` (`.github/workflows/tests.yml`: Windows, Python 3.13). Two of those runs are full-suite evidence: the green run on the `main` commit the branch starts from is the baseline before editing, and the green run on the pull request's head commit is the evidence afterwards (it tests that commit merged into `main` as `main` stood when the run started). Cite the run's link and passed count. A failed, cancelled or unfinished run, or the run of another commit, is not evidence; without the run you need, run the full suite locally. A local pass never replaces a red run on the pull request's head commit: fix the cause or report it. Focused tests still run locally while working.
- Record the risk classification, validation rationale, exact checks/results, and any checks not run. Do not present an older full-suite baseline as newly measured evidence.
- Never reduce safety guarantees around paper-trading authority, decision determinism, risk controls, execution boundaries, replay/audit integrity, or protected persisted state.

## Git and publication discipline

- Never implement directly on `main`.
- Use one focused branch and pull request per GitHub issue unless the issue explicitly defines inseparable work.
- Preserve unrelated tracked and untracked changes; never stash, reset, overwrite, absorb, or publish them.
- Stage only explicitly verified issue-owned paths. Never use `git add .`, `git add -A`, or `git add --all`.
- Codex may mark ready and merge only when the user explicitly invokes `/work-issue <N> --publish-draft --merge-if-clean` or `/run-project`, and only after the exact work-issue remote merge gate and merge-guardian approval succeed for the reviewed head SHA. In every other context, Codex must never merge or otherwise finalize a pull request.
- Codex must never enable auto-merge, force push, rewrite history, or delete a branch. A mandatory human-stop condition always leaves the draft pull request for the user/project maintainer.

For `/work-issue`, follow `.agents/skills/work-issue/SKILL.md` exactly. Its default is a verified local diff; publication requires an explicit `--publish-draft` invocation, and merge requires the additional explicit `--merge-if-clean` flag.

## Project planning

For `/plan-project`, follow `.agents/skills/plan-project/SKILL.md` exactly. Planning is read-only by default; GitHub issue publication requires the explicit `--publish-issues` flag. Derive the next work from current `main`, architecture, live project status, bugs, measured tests, git history, and GitHub state rather than from a completed issue number or stale queue. Plan first, publish only independently reviewed bounded issue contracts, and implement one approved issue at a time through `/work-issue`. Every implementation issue must require a truthful `PROJECT_STATUS.md` update covering delivered behavior, measured test baseline, remaining scope, and the next dependency. Routine merge decisions require the explicit gated authorization above; mandatory-stop work remains with the human maintainer.

For `/run-project`, follow `.agents/skills/run-project/SKILL.md` exactly. It authorizes only a bounded, strictly sequential run of routine issues. After every verified merge it must reconcile the new `main` state and phase progress before selecting more work; when run capacity remains and no eligible issue exists, it must use the reviewed planning workflow to replenish the bounded queue. It may cross a phase boundary only after merged evidence proves the preceding phase complete, and it must stop fail-closed whenever its work-issue merge gate or planning state requires human action.

## Code Review Rules

Review the requested contract against the actual diff and verify:

- architectural compliance, provider independence, and deterministic financial controls;
- exact issue scope with no unrelated behavior or files;
- meaningful tests for changed behavior and no unjustified weakening of existing tests;
- explicit failure handling with no hidden fallback;
- no secrets, credentials, debug output, generated junk, or accidental protected-data changes;
- required focused/full test evidence and documentation mismatches are reported truthfully.

## Completion contract

Work is complete only when the requested behavior is implemented, required tests pass, scope and protected data are verified, architectural constraints remain satisfied, and an independent reviewer approves the actual diff. Report changed files, exact validation results, reviewer verdict, remaining risks, and architecture/documentation mismatches.
