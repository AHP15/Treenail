---
name: task-brief
description: 'Drive implementation of the sequenced plan — work tasks one at a time, but continuously across a user-bounded batch (one task, a phase, or "until you need me"), instead of cold-reinvoking per task. For each task it assembles a build-ready brief from the full decision + risk + conventions context, then enforces the per-task status hygiene the rest of the pipeline depends on: flip to `in_progress` at start, build test-first against the task''s Behavior scenarios, and at completion — only once those tests pass — fill `Date done`, a `Verification` note, and machine-resolvable `Evidence` anchors verified to resolve before they are written. Use to start building, get a brief for what to build next, work through a phase, or correctly close out a finished task.'
---
> Provider note (Pi Coding Agent experimental runtime adapter): this adapter is unvalidated and is installed only via `treenail install --experimental pi`. For interviews, ask each question in plain prose — state your recommended answer, ask if it works, and wait for the reply; there is no option-picker UI. When writing multiple Evidence anchors, comma-separate them and backtick each one. Pi's published surface says it does not show built-in permission popups, so scripted write steps depend on the runtime environment's shell and sandbox controls.

> Treenail shared runtime: paths under `~/.treenail` are the installed Treenail runtime. If the `TREENAIL_HOME` environment variable is set, read every `~/.treenail/...` path as `$TREENAIL_HOME/...` instead. If a scripted step fails because that runtime is absent (a `~/.treenail/...` path does not exist), do not surface the raw path error — tell the user plainly that the Treenail runtime is missing and to run `npx treenail install`, then stop.

> Treenail skill-pack version: 0.2.0. When you run a `~/.treenail/scripts/*.py` command, append `--skill-version 0.2.0` so the runtime can catch a skill-text / runtime version mismatch and tell you to run `npx treenail update` (T-018).

> Python 3 preflight: this skill runs Treenail scripts, which need Python 3 (there is no by-hand fallback). Before any interview or analysis work, confirm Python 3 runs (`python3 --version`, or `py -3 --version` on Windows). If it does not, stop immediately and tell the user "Python 3 required — see install docs"; do not begin the work, so nothing completed is lost to a script failure.

Execute the plan task by task in warm context. Pick the next task, brief it, build it test-first, land it with verified evidence, and continue. The loop is a convenience. The per-task write-backs are what correctness rests on, because `reconcile-status` reads them, and passing tests are what shows the code does the right thing rather than merely exists. Never skip either to go faster.

**Reads:** `tasks/`, the decisions and risks each task links to (active + archive), the landed code of each dependency, `risks/INDEX.md`, the codebase; the spec is `docs/CONVENTIONS-SPEC.md`.
**Writes:** code and tests, plus each worked task's Status, `Date done` / `Date dropped`, Evidence, Verification, Notes, and its INDEX line (via script).

## Steps

1. **Scope and batch.** Settle how much this run covers from the user's phrasing: one `T-NNN`, a phase, "the next N", or "until you need me". The default is one task, then offer to continue.

2. **Pick.** The open set is `in_progress`, then `todo`, excluding tasks whose `Depends on` aren't all `done`. Follow the user's `sequence-work` phasing if they have one; otherwise prefer tasks that unblock others or mitigate `high`/`critical` risks. Say which task you picked and why.

3. **Brief.** Load the full bodies **fresh for every task**, even mid-batch — briefs written from memory thin out over a long run: the task (Acceptance is the bar's summary; Behavior, Contract, and Must not change are the rest of it), each `Implements` decision (Decision and Rationale: what to build and why, which you don't re-litigate; Behavior / Invariants / Edge cases are the settled semantics), and each `Mitigates` risk (Description and Trigger are the failure not to reintroduce; Action is the guard). For each `Depends on` task, read the code it actually landed via its Evidence, not just its plan, and check it against the Contract this task consumes. Trace the current behavior in the code from its entry point through the owning layers, and find every caller of what you'll change. Then emit:
   - **Goal** — the task, in one declarative line.
   - **Why** — the decision's load-bearing constraint.
   - **Guard** — the risk not to reintroduce (omit if the task only implements).
   - **Acceptance** — verbatim from the task.
   - **Current behavior trace** — entry point → owning layers → where the change lands.
   - **Invariants** — what must stay true (decision, guard, and code).
   - **Behavior scenarios** — the task's given/when/then list; if it has none, derive them from the decision and the Acceptance and mark them derived.
   - **Contracts** — consumed (checked against dependencies' landed code) and produced.
   - **Callers affected** — each caller and what it expects, including the task's Must not change.
   - **Target anchors** — the Evidence the finished work should make resolve; pre-seed them if the task has none.
   - **Out of scope** — settled questions and work that belongs to other tasks.

4. **Start.** Set the task to `Status: in_progress` and run `python3 ~/.treenail/scripts/reindex.py <scope-dir> tasks`, so an interrupted build leaves state that is correct and audit-clean. A trivially small task may jump straight to `done` at step 7.

5. **Build — test first.** Build what satisfies the Acceptance, the Behavior scenarios, and the decision's intent together, within the task's scope.
   - Turn each scenario into a test in the project's existing framework and run it: it must **fail** before the change.
   - Implement until those tests pass, then run the related suite plus the project's typecheck and lint, and keep the commands and results.
   - For L tasks, or batches of more than about 3 tasks, consider building in a fresh subagent with the brief as its prompt. Not for short tasks — the cost outweighs the gain.

   **Stop the loop and hand back** when:
   - the work exposes a **new decision** — route it to `challenge-me`; never decide inside a task;
   - the **Acceptance and the decision's intent disagree** — don't pick one silently;
   - a scenario or contract is **ambiguous** (two readings, different behavior), or a dependency's landed code breaks the consumed Contract.

   Small, low-stakes assumptions may proceed: write each in Notes and report it. A **new risk**: note it for `red-team-me` and continue.

6. **Self-review.** Review the diff against the brief: every scenario has a passing test; the Guard's failure is not reintroduced; contracts match the code; every affected caller still works; nothing outside scope changed. For M/L tasks, optionally run a code-review tool at medium effort or higher where the agent has one. Fix what it finds.

7. **Land.**
   - **Gate:** never mark a task `done` with failing or unrun tests. If the project has no test harness, say so in Verification and in the report rather than skipping silently.
   - **Done:** set `Status: done` and `Date done: <today>`. Fill **Verification** with the test, typecheck, and lint commands and their results. Write Evidence anchors (spec § TASKS) for the code that landed, and **resolve each one before writing it** with `python3 ~/.treenail/scripts/reconcile.py <scope-dir> --check '<anchor>'` (one `--check` per anchor; it applies reconcile's exact rules and says why a failing anchor fails). An unresolved or prose anchor on a done task is an `audit-artifacts` Blocker and fakes drift. Explanation goes in Notes.
   - **Can't land** (infeasible or redundant): set `Status: dropped`, `Date dropped: <today>`, and a Notes line saying why. Never leave a task stranded in `in_progress`.
   - Then run `python3 ~/.treenail/scripts/reindex.py <scope-dir> tasks`.

8. **Loop or stop.** Return to step 2 unless the batch is done, nothing is eligible, a step 5 stop condition fired, tests can't be made to pass, an anchor wouldn't resolve, or the user wants to go task by task. Report what you completed, each task's Verification result, any assumptions written to Notes, and what stopped you.

**Worker mode.** When `parallel-work` runs you as a worker for one task in its own worktree, do steps 5-7 for exactly that task (the orchestrator gives you the step 3 brief), with three changes:
- write only `tasks/T-NNN.md` and skip both `reindex.py` calls (the orchestrator projects INDEX after merging);
- commit on your branch;
- report instead of looping (step 8).

## Never

- Triage, mint or supersede decisions, promote, or reorder the whole plan. This skill implements tasks already planned; it does not amend the plan.
- Mark a task `done` without a passing test run recorded in Verification.

## Next

- `parallel-work` to build many independent tasks at once instead.
- `reconcile-status`, to re-resolve the anchors you wrote and recompute each decision's status. Reaping is `archive-cycle`'s job.
