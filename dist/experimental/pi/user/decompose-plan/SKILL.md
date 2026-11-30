---
name: decompose-plan
description: Break the hardened decisions and mitigation list into atomic, individually-shippable tasks with dependencies and rough sizing. Writes per-record T-NNN.md files and backfills task references into mitigate-risk Action fields. Use after triage-risks, before sequence-work.
---
> Provider note (Pi Coding Agent experimental runtime adapter): this adapter is unvalidated and is installed only via `treenail install --experimental pi`. For interviews, ask each question in plain prose — state your recommended answer, ask if it works, and wait for the reply; there is no option-picker UI. When writing multiple Evidence anchors, comma-separate them and backtick each one. Pi's published surface says it does not show built-in permission popups, so scripted write steps depend on the runtime environment's shell and sandbox controls.

> Treenail shared runtime: paths under `~/.treenail` are the installed Treenail runtime. If the `TREENAIL_HOME` environment variable is set, read every `~/.treenail/...` path as `$TREENAIL_HOME/...` instead. If a scripted step fails because that runtime is absent (a `~/.treenail/...` path does not exist), do not surface the raw path error — tell the user plainly that the Treenail runtime is missing and to run `npx treenail install`, then stop.

> Treenail skill-pack version: 0.1.0. When you run a `~/.treenail/scripts/*.py` command, append `--skill-version 0.1.0` so the runtime can catch a skill-text / runtime version mismatch and tell you to run `npx treenail update` (T-018).

> Python 3 preflight: this skill ends in a scripted write (mint-id / reindex) that needs Python 3. Before any interview or analysis work, confirm Python 3 runs (`python3 --version`, or `py -3 --version` on Windows). If it does not, stop immediately and tell the user "Python 3 required — see install docs"; do not begin the interview, so no completed work is lost to a mint-time failure.

Load `decisions/INDEX.md` and `risks/INDEX.md`, then the full bodies of what you are decomposing. Produce tasks per accepted decision and per mitigate risk. Write per-record files; update indices.

The failure this skill guards against is detail loss: every step from decision to task tends to drop a constraint, and a task that is correct on its own can still leave the decision half-built. So read everything, trace every claim, and write the behavior down, not only the shape of the diff.

1. **Load full bodies — always.** For every `accepted` decision and every `mitigate` risk being decomposed, read the full `D-NNN.md` / `R-NNN.md` (resolve against `<artifact>/` and `<artifact>/archive/`), including Context, Rationale, and any `Behavior` / `Invariants` / `Edge cases` fields. INDEX titles only tell you what exists; you can't tell whether a nuance matters without reading it.

2. **Current-state pass.** Before splitting, read the codebase for each decision's surface: entry points, the layer that owns each invariant, existing helpers that already do part of the job, and the callers that will be affected. Each task names the real files and symbols it touches. A task written without the code invents seams, duplicates existing behavior, and breaks callers. If the code already does what a claim asks, the claim maps to "already built" in step 3, not to a new task.

3. **Clause-level traceability.** Break each decision and mitigate risk into atomic claims: behaviors, constraints, invariants, and error cases. Every claim maps to a task, or to an explicit "not a task" reason: already built (covered by existing `done` tasks; the `reconcile-status` skill derives the decision as implemented — implementation is never a stored Status), environmental, or a planning gap. Build a matrix of claim → T-NNN as you go; it goes in the output (step 13). "Each decision has ≥1 task" is not coverage: a decision with five constraints and one task usually ships two of them.

4. **Atomicity and behavior.** Each task must:
   - Have an Acceptance that fits in one sentence and is checkable against a diff (INDEX consumers and `audit-artifacts` rely on it staying one line).
   - Carry a **Behavior** field: 3-7 given/when/then scenarios, including edge cases and failure cases, taken from the claims it covers. These become the implementer's tests. (An S task with one obvious behavior may have one scenario; M/L tasks without Behavior are an audit Warn on spec v2.)
   - Carry **Must not change** when it touches existing code: the existing behavior and callers (from step 2) that must keep working.
   - Size fits S (<1d), M (1-3d), or L (3-10d).
   - Be independently shippable, or explicitly depend on specific other tasks that make it so.
   Split until every leaf passes.

5. **Contracts at every seam.** For every pair of dependent tasks, write a **Contract** naming what crosses the seam: data shape, units, null/empty semantics, error and return contract, ordering, and idempotency. Write the same contract on both the producing and the consuming task. This is the most common source of semantic bugs: T-012 returns `null` for "not found", T-013 expects an exception, and each passes on its own.

6. **Integration coverage.** When a feature spans more than one task, add an end-to-end verification task (or make the last task's Acceptance and Behavior exercise the whole path) that depends on the others. Tasks can each be correct while the feature as a whole is wrong.

7. **Self-audit before minting.** Before claiming any ID, re-read each decision and risk against its draft tasks and ask: "if all these tasks landed literally, what in the decision would still be false?" Fix every answer by adding or changing a task, or by recording it as a "not a task" row in the matrix. Then check the tasks against each other for contradictions (two tasks owning the same invariant, contracts that disagree, a Must-not-change that another task changes).

8. For each task:
   - Mint the next T-NNN by running `python3 ~/.treenail/scripts/mint_id.py <tasks-dir> T` (e.g. `docs/tasks` or `docs/features/<feature>/tasks`). The script executes the **ID reservation protocol** — filesystem-arbitrated max over active + archive, atomic no-clobber claim, retry on collision (not from INDEX, which may lag) — and prints the claimed `T-NNN` and its file path. Because it claims by creating the file, running it once per task in this run automatically counts each just-claimed file in the next candidate; no manual bookkeeping. IDs are immutable once claimed. (Fall back to the protocol by hand if `python3` is unavailable.)
   - Write the body into the claimed `tasks/T-NNN.md` per the TASKS section of CONVENTIONS-SPEC.md: Title, Status `todo`, Size, Implements/Mitigates, Depends on (optional), Acceptance, Behavior, Contract (when it has a seam), Must not change, Evidence (empty — filled when the task is marked `done`; if the Acceptance already names a concrete target file/symbol/test you may pre-seed a well-formed anticipated anchor such as `grep:<regex> in <pathglob>` or `symbol:<path>:<regex>`), Verification (empty — filled when the task lands), Date done (empty), Date dropped (empty), Notes (optional).
   - Add its INDEX line: append `T-NNN | todo | <size> | <implements/mitigates> | <title> |`, or — preferred when you wrote several tasks — after writing all bodies run `python3 ~/.treenail/scripts/reindex.py <scope-dir> tasks` to project the whole tasks index at once.

9. Backfill mitigations. For every risk with `Disposition: mitigate`:
   - Update `risks/R-NNN.md` Action field to reference the T-NNN(s) that mitigate it.
   - Update `risks/INDEX.md` line: append `[tasks: T-NNN,T-MMM,...]`.

10. Spike tasks for unknowns, not hidden risk. A spike's Acceptance is a decision or estimate, not shipped code. Same task format. `Implements`/`Mitigates` points at the decision or risk it unblocks.

11. Same scope as source decisions/risks. Project-level tasks for project-level decisions; feature-level for feature.

12. Conventions. Reference `docs/CONVENTIONS-SPEC.md`. If missing, copy [~/.treenail/conventions-spec.md](~/.treenail/conventions-spec.md) and [~/.treenail/conventions-examples.md](~/.treenail/conventions-examples.md) to `docs/`.

13. Output. Flat list of minted task IDs and titles; the claim → T-NNN traceability matrix from step 3, with every "not a task" row and its reason; and any coverage gaps or contradictions the step 7 self-audit could not resolve. Do not sequence, do not assign owners, do not estimate calendar time. That's `sequence-work`'s job.
