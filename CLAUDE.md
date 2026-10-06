# Claude Code Project Instructions

## Source of truth

Before changing code:

1. Read `ARCHITECTURE.md`.
2. Read `BUGS.md`.
3. Inspect `git status` and recent commits.
4. Select and run validation under the testing policy in `AGENTS.md`; run the full suite when shared behavior or architecture can be affected, or an explicit issue/safety gate requires it.
5. Reconcile documentation with actual git history. If a status line in a document is stale, do not treat it as more authoritative than completed commits and tests.

`ARCHITECTURE.md` is the architectural contract. Do not silently violate it. If the requested task conflicts with it, stop and report the conflict rather than improvising.

## Project state

- Paper trading only unless an explicitly approved future phase changes this.
- Core direction: provider-agnostic, multi-market analysis and decision platform.
- AI must not bypass deterministic risk, accounting, persistence, or execution controls.
- Do not implement later roadmap phases unless the task explicitly approves them.
- Preserve compatibility unless the task explicitly authorizes a breaking change.

## Working style

- Make the smallest coherent change that satisfies the approved task.
- Do not perform unrelated refactors, cleanup, renames, formatting sweeps, or dependency upgrades.
- Inspect only the modules needed for the task, then expand scope only when evidence requires it.
- Add or update tests for behavior changes and bug fixes.
- Never weaken or delete a test merely to make the suite pass unless the task explicitly changes the tested contract.
- Do not hide failures with broad exception handling, silent fallbacks, or skipped tests.
- Keep provider-specific behavior behind adapters.
- Keep domain and trading logic independent of provider/vendor details.

## Testing policy

Follow the authoritative [testing policy in AGENTS.md](AGENTS.md#testing-policy): preserve the existing Phase 1/2 tests exactly; Phase 3+ new tests and validation must be minimal, behavior-focused, non-redundant, and justified by risk. Record the risk classification and validation rationale. Documentation/instruction-only changes use appropriate documentation/configuration checks. Full-suite execution follows the policy and explicit safety gates.

## Git discipline

- Never commit directly to `main` for implementation work.
- One GitHub issue should map to one focused implementation branch/PR unless the issue itself explicitly defines multiple inseparable steps.
- Before committing, inspect `git diff` and `git status` for unrelated user changes.
- Do not overwrite or revert unrelated local changes.
- Use descriptive commit messages tied to the task/phase.

## Completion contract

A coding task is complete only when all of the following are true:

- requested behavior is implemented;
- relevant tests pass;
- the full suite is run when the change can affect shared architecture or behavior;
- no unrelated changes are included;
- architectural constraints are still satisfied;
- a concise completion report states changed files, tests run/results, remaining risks, and any documentation mismatch discovered.

For tasks started through `/work-issue`, follow that skill's workflow exactly.