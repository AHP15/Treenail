---
name: task-brief
description: 'Drive implementation of the sequenced plan — work tasks one at a time, but continuously across a user-bounded batch (one task, a phase, or "until you need me"), instead of cold-reinvoking per task. For each task it assembles a build-ready brief from the full decision + risk + conventions context, then enforces the per-task status hygiene the rest of the pipeline depends on: flip to `in_progress` at start, build test-first against the task's Behavior scenarios, and at completion — only once those tests pass — fill `Date done`, a `Verification` note, and machine-resolvable `Evidence` anchors verified to resolve before they are written. Use to start building, get a brief for what to build next, work through a phase, or correctly close out a finished task.'
---
> Provider note (Pi Coding Agent experimental runtime adapter): this adapter is unvalidated and is installed only via `treenail install --experimental pi`. For interviews, ask each question in plain prose — state your recommended answer, ask if it works, and wait for the reply; there is no option-picker UI. When writing multiple Evidence anchors, comma-separate them and backtick each one. Pi's published surface says it does not show built-in permission popups, so scripted write steps depend on the runtime environment's shell and sandbox controls.

> Treenail shared runtime: paths under `~/.treenail` are the installed Treenail runtime. If the `TREENAIL_HOME` environment variable is set, read every `~/.treenail/...` path as `$TREENAIL_HOME/...` instead. If a scripted step fails because that runtime is absent (a `~/.treenail/...` path does not exist), do not surface the raw path error — tell the user plainly that the Treenail runtime is missing and to run `npx treenail install`, then stop.

> Treenail skill-pack version: 0.1.0. When you run a `~/.treenail/scripts/*.py` command, append `--skill-version 0.1.0` so the runtime can catch a skill-text / runtime version mismatch and tell you to run `npx treenail update` (T-018).

> Python 3 preflight: this skill ends in a scripted write (mint-id / reindex) that needs Python 3. Before any interview or analysis work, confirm Python 3 runs (`python3 --version`, or `py -3 --version` on Windows). If it does not, stop immediately and tell the user "Python 3 required — see install docs"; do not begin the interview, so no completed work is lost to a mint-time failure.

This is the executor for the `[implementation]` seam — where `sequence-work`'s order stops being a plan and someone builds it. `sequence-work` produces the order (ephemeral, read-only); this skill *runs* it: pick the next eligible task → brief → build → land with verified evidence → continue to the next, staying in warm context across the batch rather than re-deriving scope on every task. It does not mint, supersede, triage, or promote — it implements already-planned tasks and records each one correctly.

Three things are non-negotiable per task: the status transition, **verified** Evidence anchors (both are what `reconcile-status` reads), and **passing tests for the task's Behavior** (Evidence proves the code is there; only running it proves the code does the right thing). The continuous loop is the convenience; the per-task bookkeeping inside it is the correctness. Never let a fast batch skip the write-backs or the test run — that is exactly how drift detection rots and semantic bugs ship.

1. **Scope + batch size.** Project- or feature-level, matching the `tasks/` you read. Establish up front **how much of the plan this run covers**, from the user's phrasing — one named `T-NNN`; a phase from `sequence-work`; "the next N"; or "work the plan until you need me." That bound is the loop's stop condition (step 8). Default, if unstated, to a single task and offer to continue.

2. **Pick the next eligible task.** From `tasks/INDEX.md`, the open set is `in_progress` then `todo` (in_progress first — already started). Exclude any task whose `Depends on` are not all `done`. Among the rest, honor an existing `sequence-work` phasing if the user has one in working notes; otherwise prefer tasks that unblock others or mitigate `high`/`critical` risks (read `risks/INDEX.md`), mirroring `sequence-work`'s risk-front-loading. State which task you picked and why before briefing it.

3. **Assemble the brief (read-only).** Load full bodies — the one time titles are not enough. Re-read them **at the start of every task**, even mid-batch and even if you read them earlier in the run: briefs get thinner later in a batch when they are written from memory instead of from the records.
   - `tasks/T-NNN.md` — the Acceptance is the bar's summary; **Behavior**, **Contract**, and **Must not change** (when present) are the rest of it; any pre-seeded Evidence anchor is your target.
   - each `Implements: D-NNN` — **Decision and Rationale** tell you *what* to build and *why this way*; **Behavior / Invariants / Edge cases** (when present) are the settled semantics; do not re-litigate a decided choice.
   - each `Mitigates: R-NNN` — **Description** (and **Trigger** when present) is the failure mode you must not reintroduce; **Action** is the guard.
   - each `Depends on: T-NNN` — read the task record **and the code it actually landed**, via its Evidence anchors. Plans and shipped code drift; build on what shipped, and check it against the Contract this task consumes. A mismatch is a stop condition (step 6).
   - relevant `CONVENTIONS-SPEC.md` sections and any house conventions the codebase enforces.
   Resolve IDs against both `<artifact>/<ID>.md` and `<artifact>/archive/<ID>.md` (linked records may have been reaped). Then read the code: trace the current behavior from its entry point through the layers that own it, find the files/symbols the Acceptance and anchors name, and find the callers the change affects, so the brief points at real locations and real behavior.

4. **Emit the brief.** A tight block to build against:
   - **Goal** — the task, declarative.
   - **Why** — the decision's rationale in one line (the load-bearing constraint).
   - **Guard** — the risk being mitigated and how *not* to reintroduce it (omit if the task only `Implements`).
   - **Acceptance** — verbatim from the task; the done bar's one-line summary, checkable against a diff.
   - **Current behavior trace** — entry point → owning layers → where the change lands, as read from the code in step 3.
   - **Invariants** — what must stay true (from the decision, the risk's guard, and the code).
   - **Behavior scenarios** — the task's given/when/then scenarios. If the task has none, derive them from the decision's Behavior/Edge cases and the Acceptance, and mark them as derived.
   - **Contracts** — consumed (from each dependency, checked against its landed code) and produced (for dependents).
   - **Callers affected** — every caller of changed code, and what each one expects (the task's Must not change, plus anything step 3 found).
   - **Target anchors** — the concrete `file:` / `grep:` / `symbol:<path>:<regex>` / `test:` the finished work should make resolve. If the task has none and its Acceptance names a concrete file/symbol/test, pre-seed the anticipated anchor now.
   - **Out of scope** — decided questions not to reopen, and adjacent work owned by other tasks.

5. **Start.** Flip the task `todo` → `in_progress` in `tasks/T-NNN.md` and update its `tasks/INDEX.md` status column. This skill is the designated writer of `in_progress` — the signal `reconcile-status` reads to derive a decision as `in_progress` rather than `not_started`. A trivially small task may go straight to `done` in step 7 (the spec allows skipping `in_progress`); a larger one flips here first so an interruption mid-build leaves correct state.

6. **Build — test first.** Build what satisfies the **Acceptance, the Behavior scenarios, and the decision's intent** together; scope limits still apply (no adjacent work owned by other tasks, no speculative extras). Then:
   - Turn each Behavior scenario into a test and run it: it must **fail** before the change (a test that already passes proves nothing about this task). Use the project's existing test framework and layout.
   - Implement until those tests pass.
   - Run the related test suite, plus the project's typecheck and lint when it has them, and keep the exact commands and results for step 7.
   - For L tasks, or batches of more than about 3 tasks, consider running the build in a fresh subagent with the brief as its prompt, so the task gets full attention instead of a context worn down by the batch. Skip this for short tasks; the cost outweighs the gain.

   **Stop conditions** (stop the loop and hand back to the user):
   - A **new decision** (a genuine choice the recorded ones don't cover) → route to the `challenge-me` skill; do not invent a decision inside a task.
   - The **Acceptance and the decision's intent disagree** (building one literally would violate the other) → stop; don't pick one silently.
   - **Unresolved ambiguity** in a scenario or contract (two readings that would produce different behavior), or a dependency whose landed code breaks the Contract this task consumes → stop and ask. A guess that goes unrecorded is a semantic bug waiting to happen. Small, low-stakes assumptions may proceed, but write each one in Notes and surface it in the step 8 report.

   A **new risk** → note it for the `red-team-me` or `triage-risks` skill and continue. The task implements the plan; it does not amend it.

6b. **Self-review the diff.** Before landing, review the diff against the brief: each Behavior scenario has a passing test; the Guard's failure mode is not reintroduced; produced and consumed contracts match what the code does; every affected caller still works; nothing outside the task's scope changed. For M/L tasks, optionally run the `/code-review` skill (medium effort or higher) where the agent has it. Fix what the review finds before landing.

7. **Land — the evidence hygiene the pipeline rests on.** When Acceptance and every Behavior scenario are met, tests pass, and the self-review is clean:
   - **Landing gate:** a task never moves to `done` with failing or unrun tests. If the project has no test harness at all, say so in Verification and the step 8 report rather than skipping silently.
   - Status → `done`; fill **Date done** (today, ISO). `done ⇔ non-empty Date done`.
   - Fill **Verification** with the test, typecheck, and lint commands you ran and their results (e.g. `npm test -- auth/refresh: 14 passed (3 new); npm run lint: clean`). Verification is the behavioral proof; Evidence stays the presence proof that `reconcile-status` resolves.
   - Fill **Evidence** with machine-resolvable anchors (`file:<path>` / `grep:<regex>[ in <pathglob>]` / `symbol:<path>:<regex>` / `test:<id-or-path>`) for the code that landed, and **verify each resolves before writing it** — read-only `rg -l` / path check, exactly as `reconcile-status` will. Never write an anchor you have not just resolved: a non-resolving anchor manufactures the precise plan-vs-code drift the pipeline exists to catch, and prose or malformed anchors in `Evidence` on a `done` task are `audit-artifacts` Blockers. Human explanation goes in **Notes**, never `Evidence`.
   - Update the `tasks/INDEX.md` line (status + Date done). If you are minting several lines across a batch, you may instead run `python3 ~/.treenail/scripts/reindex.py <scope-dir> tasks` once at the end.
   - **Can't land?** Infeasible or redundant → Status `dropped`; fill **Date dropped** (today, ISO) and a **Notes** line saying why; update INDEX. Never silently leave it `in_progress`; a dropped task is evidence for the next `retrospective`. (Date dropped is the terminal date the INDEX projects and `archive-cycle` reads, so don't leave the drop date only in prose.)

8. **Loop or stop.** After landing, check the batch bound from step 1. **Continue** — return to step 2 for the next eligible task, in warm context — until any of these, then **stop and hand back**: the batch is exhausted; no eligible task remains (all open tasks blocked on unfinished deps); a stop condition from step 6 fired (new decision, Acceptance-vs-intent conflict, unresolved ambiguity, broken dependency contract); tests can't be made to pass; an Evidence anchor would not resolve; or the user asked to go task-by-task. Report what you completed, the Verification result for each task, any assumptions recorded in Notes, and what stopped you.

9. **Recommend next.** When the run ends, recommend the `reconcile-status` skill — it re-resolves the anchors you wrote and recomputes each implementing decision's view, closing the loop from code back to plan. Reaping the finished tasks is `archive-cycle`'s job on its normal cadence.

10. **Stay in lane + conventions.** Do not triage risks, mint or supersede decisions, promote, or re-order the whole task list (that is `sequence-work`). This skill writes only each task's Status, Date done, Evidence, Verification, Notes, and that task's INDEX line (plus the code and tests the task builds). Reference `docs/CONVENTIONS-SPEC.md` for the TASKS field order, the Evidence anchor grammar, and the INDEX line format.
