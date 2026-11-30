---
name: decompose-plan
description: Break the hardened decisions and mitigation list into atomic, individually-shippable tasks with dependencies and rough sizing. Writes per-record T-NNN.md files and backfills task references into mitigate-risk Action fields. Use after triage-risks, before sequence-work.
---
> Provider note (Pi Coding Agent experimental runtime adapter): this adapter is unvalidated and is installed only via `treenail install --experimental pi`. For interviews, ask each question in plain prose — state your recommended answer, ask if it works, and wait for the reply; there is no option-picker UI. When writing multiple Evidence anchors, comma-separate them and backtick each one. Pi's published surface says it does not show built-in permission popups, so scripted write steps depend on the runtime environment's shell and sandbox controls.

> Treenail shared runtime: paths under `~/.treenail` are the installed Treenail runtime. If the `TREENAIL_HOME` environment variable is set, read every `~/.treenail/...` path as `$TREENAIL_HOME/...` instead. If a scripted step fails because that runtime is absent (a `~/.treenail/...` path does not exist), do not surface the raw path error — tell the user plainly that the Treenail runtime is missing and to run `npx treenail install`, then stop.

> Treenail skill-pack version: 0.2.0. When you run a `~/.treenail/scripts/*.py` command, append `--skill-version 0.2.0` so the runtime can catch a skill-text / runtime version mismatch and tell you to run `npx treenail update` (T-018).

> Python 3 preflight: this skill runs Treenail scripts, which need Python 3 (there is no by-hand fallback). Before any interview or analysis work, confirm Python 3 runs (`python3 --version`, or `py -3 --version` on Windows). If it does not, stop immediately and tell the user "Python 3 required — see install docs"; do not begin the work, so nothing completed is lost to a script failure.

Turn every accepted decision and every `mitigate` risk into atomic, shippable tasks that carry the decision's behavior, not just the shape of the diff. Detail lost here gets invented later, and tasks that are each correct can still leave a decision half-built.

**Reads:** `decisions/INDEX.md`, `risks/INDEX.md`, `tasks/` (active + archive), the full bodies of every decision and risk being decomposed, the codebase; the spec is `docs/CONVENTIONS-SPEC.md`.
**Writes:** `tasks/T-NNN.md`, the `Action` field of `mitigate` risks, and INDEX files (via script).

## Steps

1. **Scope.** Same scope as the source decisions and risks — never cross.

2. **Read full bodies — always.** For every active `accepted` decision and every `mitigate` risk you decompose, read the whole record, including any Behavior / Invariants / Edge cases. Titles tell you what exists; you can't tell whether a nuance matters without reading it.

3. **Current state.** Before splitting, read the code each decision touches: entry points, the layer that owns each invariant, helpers that already do part of the job, and the callers the change will affect. Each task names the real files and symbols it touches. Tasks written without the code invent seams, duplicate behavior, and break callers.

4. **Coverage, claim by claim.** Break each decision and risk into atomic claims (behaviors, constraints, invariants, error cases). Every claim maps to a task or to an explicit "not a task" reason: already built (existing `done` tasks cover it — `reconcile-status` will derive it as implemented), environmental, or a planning gap. Keep the claim → T-NNN matrix for the report. Settled decisions (in `decisions/archive/`) are already covered. A new task that `Implements` one moves it back to the active set on the next `archive-cycle`.

5. **Atomicity and behavior.** Split until every task:
   - has an Acceptance that is one sentence, checkable against a diff (it stays one line; it is the done bar's summary);
   - has **Behavior**: 3-7 given/when/then scenarios, including edge and failure cases, drawn from the claims it covers (an S task with one obvious behavior may have one). These become the implementer's tests;
   - has **Must not change** when it touches existing code: the behavior and callers from step 3 that must keep working;
   - fits S (<1d), M (1-3d), or L (3-10d);
   - is independently shippable, or names the `Depends on` tasks that make it so.

   **Spikes** cover genuine unknowns: their Acceptance is a decision or an estimate, not code, and `Implements`/`Mitigates` points at what they unblock.

6. **Contracts at seams.** For every pair of dependent tasks, write a **Contract** on both the producer and the consumer: data shape, units, null/empty semantics, error and return contract, ordering, idempotency. This is where most semantic bugs come from — one task returns null for "not found", the other expects an error, and each passes on its own.

7. **Integration.** When a feature spans several tasks, add an end-to-end task that depends on them and whose Behavior exercises the whole path, or make the last task's Behavior do so.

8. **Self-audit before minting.** Re-read each decision and risk against its draft tasks and ask: "if all these tasks landed literally, what in the decision would still be false?" Fix each answer with a task change or a "not a task" row. Then check the tasks against each other: two tasks owning one invariant, contracts that disagree, a Must-not-change another task changes.

9. **Write each task.**
   - `python3 ~/.treenail/scripts/bootstrap.py <scope-dir> tasks` once.
   - `python3 ~/.treenail/scripts/mint_id.py <scope-dir>/tasks T` per task (it claims by creating the file, so sequential runs never collide).
   - Body per spec § TASKS: `Status: todo`, Size, `Implements` and/or `Mitigates`, `Depends on`, Acceptance, Behavior, Contract (when it has a seam), Must not change, empty `Verification`/`Date done`/`Date dropped`. Leave `Evidence` empty, or pre-seed an anticipated anchor when the Acceptance names a concrete file/symbol/test.

10. **Backfill mitigations.** In each `mitigate` risk's `Action`, reference the T-NNN(s) that implement the guard.

11. **Project.** `python3 ~/.treenail/scripts/reindex.py <scope-dir> tasks risks` (this also projects the risks' `[tasks: …]` suffix).

12. **Report.** A flat list of minted IDs and titles; the claim → T-NNN matrix with every "not a task" row and its reason; and any gaps or contradictions the self-audit could not resolve.

## Never

- Sequence, assign owners, or estimate calendar time — that's `sequence-work`.

## Next

- `audit-artifacts`, then `sequence-work`.
