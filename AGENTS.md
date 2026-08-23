# Codex Project Instructions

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

## Git and publication discipline

- Never implement directly on `main`.
- Use one focused branch and pull request per GitHub issue unless the issue explicitly defines inseparable work.
- Preserve unrelated tracked and untracked changes; never stash, reset, overwrite, absorb, or publish them.
- Stage only explicitly verified issue-owned paths. Never use `git add .`, `git add -A`, or `git add --all`.
- Codex may mark ready and merge only when the user explicitly invokes `/work-issue <N> --publish-draft --merge-if-clean` or `/run-project`, and only after the exact work-issue remote merge gate and merge-guardian approval succeed for the reviewed head SHA. In every other context, Codex must never merge or otherwise finalize a pull request.
- Codex must never enable auto-merge, force push, rewrite history, or delete a branch. A mandatory human-stop condition always leaves the draft pull request for the user/project maintainer.

For `/work-issue`, follow `.agents/skills/work-issue/SKILL.md` exactly. Its default is a verified local diff; publication requires an explicit `--publish-draft` invocation, and merge requires the additional explicit `--merge-if-clean` flag.

## Project planning

For `/plan-project`, follow `.agents/skills/plan-project/SKILL.md` exactly. Planning is read-only by default; GitHub issue publication requires the explicit `--publish-issues` flag or the bounded authority inherited from `/run-project`. Derive the current phase and next work from verified repository evidence; never hard-code a completed issue as the next task. Plan first, independently review every bounded issue contract, and implement one approved issue at a time through `/work-issue`.

For `/run-project`, follow `.agents/skills/run-project/SKILL.md` exactly. It authorizes a bounded, sequential project-development loop: plan or replenish the queue, implement one routine issue, validate and merge it through the exact-SHA gates, reconcile phase progress on the new `main`, and repeat. An empty issue queue is not completion while verified roadmap work remains. After every merge, require a fresh phase/status checkpoint before trusting or selecting the next issue. Stop fail-closed whenever the work-issue merge gate or a material product/architecture decision requires human action.

Every product issue planned for autonomous progression must update `PROJECT_STATUS.md` with actual delivered behavior, measured validation, remaining phase scope, and the next dependency. Cross a phase boundary only after the preceding phase is verified complete on merged `main`; then start a fresh independently reviewed planning pass.

## Code Review Rules

Review the requested contract against the actual diff and verify:

- architectural compliance, provider independence, and deterministic financial controls;
- exact issue scope with no unrelated behavior or files;
- meaningful tests for changed behavior and no unjustified weakening of existing tests;
- explicit failure handling with no hidden fallback;
- no secrets, credentials, debug output, generated junk, or accidental protected-data changes;
- required focused/full test evidence and documentation mismatches are reported truthfully.

## Completion contract

Issue work is complete only when the requested behavior is implemented, required tests pass, scope and protected data are verified, architectural constraints remain satisfied, `PROJECT_STATUS.md` is truthful, and an independent reviewer approves the actual diff. Project-run work additionally requires verified post-merge phase reconciliation and either a replenished reviewed queue, exhausted run capacity, verified roadmap completion, or a precise fail-closed human handoff. Report changed files, exact validation results, reviewer verdict, phase progress, remaining risks, and architecture/documentation mismatches.
