# Decision, Risk, Task, Retrospective Conventions — Spec

Spec-version: 2

This is the schema. For exemplars, see `CONVENTIONS-EXAMPLES.md`.

This spec version is frozen into a project at adoption time: `~/.treenail/scripts/bootstrap.py`
writes it to `docs/.treenail-version` (alongside this spec and the
examples), and the record-parsing scripts refuse
loudly (rather than guess) on a project stamped with a spec version they do not
support. Bump `Spec-version` on any breaking schema change.

**Version history.**
- `1` — initial schema.
- `2` — adds optional behavior-detail fields that are never projected into
  INDEX: decision `Behavior` / `Invariants` / `Edge cases` / `Prior art /
  alternatives considered`; risk `Trigger` / `Detection` / `Source`; task
  `Behavior` / `Contract` / `Must not change` / `Verification`. Every v1
  record is a valid v2 record, so the runtime parses both. The only
  behavioral difference is in `audit-artifacts`: on a project stamped `2`
  it warns about missing behavior detail (see each section's "Spec v2
  audit checks"). Migration for a v1 project is opt-in: rewrite
  `docs/.treenail-version` to `2` when you want those warnings.

---

## Storage layout

```
/docs/
  CONVENTIONS-SPEC.md                # this file
  CONVENTIONS-EXAMPLES.md            # exemplars
  decisions/INDEX.md, D-NNN.md, archive/INDEX.md, archive/D-NNN.md
  risks/INDEX.md, R-NNN.md, archive/INDEX.md, archive/R-NNN.md
  tasks/INDEX.md, T-NNN.md, archive/INDEX.md, archive/T-NNN.md
  retrospectives/INDEX.md, YYYY-MM-DD.md
  features/<feature>/<same structure>
```

Per-record files use zero-padded 3-digit IDs (`D-001.md`). IDs are
unique within scope (project vs feature) across active and archive.
Minting an ID follows the "ID reservation protocol" below — never just
"read INDEX for the max," which races.

INDEX.md is a one-line-per-record summary, pipe-separated, sorted by
ID. Per-record files are authoritative; **INDEX is a pure deterministic
projection of them** — see "INDEX projection" below. It carries no
information that is not already in a record body or derivable from the
record's location on disk, so it can be regenerated from scratch at any
time and drift is always repairable without judgment.

**The index is partitioned to match the record dirs.** Each artifact has
two indexes: `<artifact>/INDEX.md` projects the *active* records, and
`<artifact>/archive/INDEX.md` projects the *archived* records. A record's
INDEX line lives in whichever index matches its file's location, so the
active index stays bounded to in-flight work — it never accumulates a
line per terminal record. There is no `[archived]` marker: a line's
location (which index file it sits in) is the archived signal, derived
from the record file's location, never authored.

---

## INDEX projection

INDEX is not authored independently — it is a function of the
per-record files. The `reindex` skill rebuilds any INDEX from scratch
by reading the records in the matching directory (active dir for
`INDEX.md`, `archive/` for `archive/INDEX.md`) and emitting one line per
record. Two runs over the same records MUST produce byte-identical output.

This projection is implemented by `~/.treenail/scripts/reindex.py` (run it
via the `reindex` skill); because byte-identical determinism is a
property of code, not of hand-typed lines, the script is the canonical
executor and an incremental hand-append is only ever a shortcut for what
it would produce.

The projection is fixed. Each of the two indexes is an independent
projection of its own directory:

- **Source set**: for `<artifact>/INDEX.md`, every `<ID>.md` directly in
  `<artifact>/`; for `<artifact>/archive/INDEX.md`, every `<ID>.md` in
  `<artifact>/archive/`. A record contributes a line to exactly one
  index — the one matching where its file lives.
- **Order**: ascending by numeric ID (zero-padded sort is equivalent).
- **Columns**: exactly the per-artifact line format defined in each
  section below, every field copied verbatim from the record body. No
  `[archived]` marker — location is encoded by which index the line is in.
- No blank lines, no trailing whitespace, one `\n` per line.

**Writers may append incrementally** (the cheap common path: one new
record → one new sorted line), because a single appended line is a
deterministic projection of the single new record. But the append is
only ever a shortcut for the full projection — if an append and a full
`reindex` would ever disagree, the `reindex` output wins. This is what
makes drift impossible to "get wrong": INDEX has no authoritative
state of its own, so the repair is always "recompute," never "decide."

When `audit-artifacts` reports an INDEX/file mismatch, the remedy is
always `/reindex <scope>` — never hand-editing the INDEX line. The
mismatch is detected by `~/.treenail/scripts/audit.py`, which decides it
using `reindex.py`'s own projection, so "INDEX matches its records" is
checked by the same code that rebuilds the index.

---

## ID reservation protocol

Every skill that mints a new ID MUST use this protocol, implemented by
`~/.treenail/scripts/mint_id.py <artifact-dir> <PREFIX>` — the canonical and
only executor (Python 3 is a required dependency; the steps below document
what the script does). It makes the filesystem — not the INDEX, and not
the skill's in-memory count — the arbiter, so two skills, sessions, or branches
minting at the same time cannot collide.

INDEX may lag (it is only a projection and a writer may not have
appended yet). So the max is computed over **files**, never the INDEX:

1. **Compute the candidate.** Glob `<artifact>/<PREFIX>-*.md` AND
   `<artifact>/archive/<PREFIX>-*.md` in scope. The candidate is
   `max(existing numeric IDs) + 1` (1 if none). Both dirs, because IDs
   are unique across active and archive.

2. **Claim it atomically.** Create the file with an exclusive,
   no-clobber write that fails if the path already exists — e.g.
   `set -C` (noclobber) then `: > <artifact>/<PREFIX>-NNN.md`, or
   `mkdir`-based locking. The create is the claim; do it before writing
   the body.

3. **On collision, increment and retry.** If the exclusive create
   fails because the file exists, a concurrent minter won that ID.
   Increment the candidate and retry from step 2. Bounded by the number
   of concurrent minters; in practice one or two retries.

4. **Then fill the body and append the INDEX line.** Only after the
   empty file exists do you write its fields and append the projected
   INDEX line. If the process dies between claim and body-write, you
   have an empty malformed record — `audit-artifacts` flags it and
   `reindex` reports it; it never causes an ID collision.

When minting several IDs in one skill run (e.g. `decompose-plan`
writing many tasks), claim each one through steps 1-3 before moving to
the next, so the just-claimed file is counted in the next candidate.

IDs are immutable once claimed. Never renumber to "close a gap" — a gap
from a failed claim is harmless; renumbering breaks every inbound link.

---

## DECISIONS

### `D-NNN.md` fields (in order)

ID and Title are **not** bullet fields — they live in the record's
markdown header, `## D-NNN: <Title>` (this is what `reindex.py` parses;
a record written without that header is flagged malformed). The bullet
fields below follow the header, in order:

- **Status**: `accepted` | `superseded` | `deprecated` | `promoted`
- **Date**: YYYY-MM-DD of acceptance
- **Date superseded**: YYYY-MM-DD when `superseded`; empty otherwise
- **Date deprecated**: YYYY-MM-DD when `deprecated`; empty otherwise
- **Date promoted**: YYYY-MM-DD when `promoted`; empty otherwise
- **Context**: 2-3 sentences on the problem and constraints
- **Decision**: the choice, declarative
- **Rationale**: 2-3 sentences on why this over alternatives. When a web
  finding shaped the choice, cite its URL and retrieval date here.
- **Behavior**: optional (v2); the observable behavior the decision
  commits to, as short given/when/then lines or bullets: exact semantics
  for units, rounding, time zones, ordering, null vs. empty, and boundary
  values wherever the decision touches them
- **Invariants**: optional (v2); what must always stay true once the
  decision is implemented (e.g. "a charge is never recorded twice for one
  idempotency key")
- **Edge cases**: optional (v2); the failure, concurrency, and boundary
  cases the decision settles, with the settled outcome for each
- **Prior art / alternatives considered**: optional (v2); existing tools,
  patterns, or standards that were weighed, each with adopt / borrow /
  reject and a one-line reason (with source links when they came from
  web research)
- **Supersedes** / **Superseded by**: optional, intra-scope D-NNN links
- **Promoted to** / **Promoted from**: optional cross-scope link in the
  form `project:D-NNN` or `feature:<name>/D-NNN`

The v2 fields are where interview detail is kept so that later steps
(`decompose-plan`, `task-brief`) don't have to invent semantics. Indented
sub-bullets under a field are continuation lines of that field.

### `decisions/INDEX.md` line format

```
D-NNN | <status> | <title>
```

For superseded: append `(→ D-MMM)` to title. For promoted: append
`(→ project:D-MMM)`. Archived decisions project into
`decisions/archive/INDEX.md` with the identical line format — no extra
marker; the index file they live in is the archived signal.

### Update rules

- New decisions append next unused ID. Create `D-NNN.md`, add INDEX line.
- **Superseding**: old decision's Status → `superseded`, add
  `Date superseded: YYYY-MM-DD` and `Superseded by: D-NNN`. New decision
  file with `Supersedes: D-NNN`. Old body is historical — never edit
  Context/Decision/Rationale.
- **Promotion** is executed by the `promote` skill. Source: Status →
  `promoted`, add `Date promoted: YYYY-MM-DD` and `Promoted to:
  project:D-NNN`. Destination: Status `accepted`, add `Promoted from:
  feature:<name>/D-NNN`. Source body frozen.
- A decision cannot be both superseded and promoted (mutually exclusive).
- IDs immutable. Never delete records.
- **Deprecation** = no longer in effect, no successor. Fill
  `Date deprecated`.
- Dates ISO (YYYY-MM-DD).
- **Implementation status** is not stored. It is derived on demand by
  `reconcile-status` from current task states; see that skill for the
  view rule.
- **Settled**: an `accepted` decision whose implementation is done and
  verified is moved out of the active dir by `archive-cycle` while keeping
  `Status: accepted` — it is still in effect, just no longer in flight.
  See ARCHIVAL, "Settle".

---

## RISKS

### `R-NNN.md` fields (in order)

ID and Title live in the header `## R-NNN: <Title>` (Title states what
breaks, one line), not as bullet fields. The bullet fields below follow
the header, in order:

- **Severity**: `low` | `medium` | `high` | `critical`
- **Likelihood**: `low` | `medium` | `high`
- **Disposition**: `pending` | `fix` | `mitigate` | `accept` | `defer`
- **Date**: YYYY-MM-DD disposition was assigned
- **Date resolved**: YYYY-MM-DD when a `fix` or `defer` risk has been
  explicitly confirmed spent and is ready to reap; empty otherwise
- **Description**: 2-3 sentences on the concrete failure mode
- **Trigger**: optional (v2); the specific input, event, or condition
  that sets the failure off
- **Detection**: optional (v2); how we would notice it happening, or
  "none: silent" (a silent failure should raise Severity)
- **Source**: optional (v2); evidence behind Severity/Likelihood: a CVE,
  advisory, issue, public postmortem, or traffic data, with URL and
  retrieval date. Prefix with `Known in the wild:` when it cites a real
  incident or CVE; mark the risk `Speculative:` when no evidence exists
- **Disposition rationale**: 1-2 sentences on why this disposition
- **Action**: links to decision changes, mitigation T-NNN IDs, defer
  triggers, or "none"
- **Related decisions**: optional D-NNN links. Usually present; a
  standalone risk on code no decision explains (e.g. from
  `extract-decisions`) legitimately has none
- **Promoted to** / **Promoted from**: optional cross-scope link

**Spec v2 audit checks** (only on a project stamped `2`): an active
`high` or `critical` risk with no `Trigger` or no `Detection` is a Warn.

### `risks/INDEX.md` line format

```
R-NNN | <disposition> | <severity> | <title>
```

For mitigate, append referenced task IDs: `[tasks: T-NNN,T-MMM]`.
Archived risks project into `risks/archive/INDEX.md` with the identical
line format — no extra marker.

### Update rules

- New risks append next ID. Create `R-NNN.md`, add INDEX line.
- `red-team-me` creates with `Disposition: pending`, leaving Date,
  Disposition rationale, and Action empty. `triage-risks` fills them
  in. Persistent `pending` is a bug.
- `triage-risks` writes `mitigate` Actions narratively. `decompose-plan`
  mints concrete `T-NNN` and backfills.
- **Dispositions evolve in place** — update disposition, date,
  rationale. No supersession; the risk is durable, the disposition is
  current state.
- Promotion as for decisions, but risks have no Status field; the
  presence of `Promoted to` is the marker on the source.
- Risk fully resolved by superseding decision: Disposition `fix`,
  Action links to the superseding decision.
- Risk turns out non-issue: Disposition `accept` with rationale
  explaining why. Don't delete.

---

## TASKS

### `T-NNN.md` fields (in order)

ID and Title live in the header `## T-NNN: <Title>` (Title is a
declarative one-liner), not as bullet fields. The bullet fields below
follow the header, in order:

- **Status**: `todo` | `in_progress` | `done` | `dropped`
- **Size**: `S` (<1d) | `M` (1-3d) | `L` (3-10d). Larger must split.
- **Implements**: optional D-NNN links
- **Mitigates**: optional R-NNN links
- **Depends on**: optional T-NNN links
- **Acceptance**: one sentence checkable against a diff. Stays one line:
  INDEX consumers and audits read it as the done bar's summary
- **Behavior**: optional (v2); 3-7 given/when/then scenarios, including
  edge and failure cases. These are the scenarios the implementer turns
  into tests
- **Contract**: optional (v2); for every seam with a task in `Depends on`
  (or that depends on this one): data shape, units, null/empty semantics,
  error and return contract, ordering, idempotency. Producer and consumer
  tasks state the same contract
- **Must not change**: optional (v2); existing behavior and callers this
  task must keep working
- **Evidence**: optional; one or more code anchors that demonstrate the
  task landed in the tree. Each anchor is one of:
  - `file:<path>` — the path exists (relative to repo root)
  - `grep:<regex>[ in <pathglob>]` — the pattern is found (optionally
    scoped to a file, directory, or path glob; write a path containing
    spaces in double quotes: `in "my dir/f.md"`)
  - `symbol:<path>:<regex>` — the pattern is found within that file
  - `test:<id-or-path>` — a test file/name expected to exist
  - `git:<short-sha>:<anchor>` — a history pin: one of the four forms
    above, resolved at the named commit instead of the working tree,
    under exactly the same rules. Used only when the evidenced fact has
    been abolished from the tree — see anchor maintenance under Update
    rules.
  The scope of a `grep:` is the text after its **last** ` in `. To search
  text that itself ends in "in <word>", write the space after `in` as `\ `
  (a literal space): `grep:logged in\ user`.
  Every anchor must have a non-empty target. `symbol:` always requires
  both a path and a regex; use `file:` only when existence of the file is
  the evidence. Put each anchor in its own backtick span, comma-separated
  (`` `grep:x in a.py`, `file:b.md` ``); a span holding several anchors is
  malformed, because it would resolve as one pattern that only the record
  itself contains.
  Anchors assert *presence*, not passing — they are cheap, greppable
  proof that the code referenced by a `done` task is actually there.
  `reconcile-status` resolves them read-only; it does not run tests.
  Resolution rules — one engine, the same on every machine and for pinned
  commits (`reconcile.py <scope-dir> --check '<anchor>'` applies them to an
  anchor before it is written):
  - `<regex>` is a Python `re` pattern, matched line by line; an invalid
    pattern is malformed (never searched as plain text).
  - A path the anchor names is always searched. Otherwise the search starts
    at the named directory, at a glob's literal prefix, or at the root, and
    skips: generated/vendored directories found below that point (`dist/`,
    `build/`, `node_modules/`, …); in a git checkout, files git ignores;
    and binary files. Hidden files are searched.
  - Globs: `*` and `?` match within one path segment, `**` across
    segments, `[...]` a character class.
  - Searches never count a match inside the planning records themselves
    (`decisions/`, `risks/`, `tasks/`, `retrospectives/` of any scope), so
    a record cannot witness its own anchor — unless the anchor is
    explicitly scoped into those directories.
  Prefer the most specific anchor the Acceptance supports: a `symbol:` /
  `grep:` / `test:` that names the behavior beats a bare `file:`, because a
  bare `file:` keeps resolving as long as the file exists at all — it cannot
  notice that the relevant code *inside* was ripped out, which is exactly
  the drift detection is meant to catch. Reserve `file:` for acceptance that
  is genuinely about a file's existence.
- **Verification**: optional (v2); filled when the task is marked
  `done`: the test, typecheck, and lint commands that ran and their result
  (e.g. `npm test -- refresh: 14 passed`). This is the behavioral proof;
  Evidence anchors stay the presence proof
- **Date done**: YYYY-MM-DD when `done`; empty otherwise
- **Date dropped**: YYYY-MM-DD when `dropped`; empty otherwise. The
  machine-readable terminal date for a dropped task — it is what the INDEX
  projects in the terminal-date column and what `archive-cycle` reads to
  compact the body. The human "why it was dropped" prose still goes in
  Notes; only the date moves to this field.
- **Notes**: optional; required for `dropped`

At least one of `Implements` or `Mitigates` is required. `Evidence` is
optional but strongly encouraged on any task whose Acceptance maps to a
specific file, symbol, or test — it is what lets `reconcile-status`
detect plan-vs-code drift rather than trusting the status flag.

**Spec v2 audit checks** (only on a project stamped `2`): an active `M` or
`L` task that is `todo` or `in_progress` with no `Behavior` is a Warn; an
active `done` task with no `Verification` is a Warn.

### `tasks/INDEX.md` line format

```
T-NNN | <status> | <size> | <implements/mitigates> | <title> | <terminal date>
```

`<terminal date>` is status-gated: `Date done` for a `done` task,
`Date dropped` for a `dropped` task, and empty for `todo`/`in_progress`
even if a stale terminal-date field remains after reopening. Archived
tasks project into `tasks/archive/INDEX.md` with the identical line format
— no extra marker.

### Update rules

- New tasks append next ID. Create `T-NNN.md`, add INDEX line.
- IDs immutable. Status evolves in place.
- Status lifecycle: `todo` → `in_progress` → `done` (or → `dropped`
  from any non-done state). Flip to `in_progress` when work actually
  starts — this is the only writer of `in_progress`, and it is what
  `reconcile-status` reads to derive a decision as `in_progress` rather
  than `not_started`. Skipping straight from `todo` to `done` is allowed
  for trivially small tasks but loses that in-flight signal.
- `dropped` is a terminal state, not a deletion. Fill **Date dropped**
  (the terminal date the INDEX projects and compaction reads) and a
  **Notes** line saying why. Reverting from `dropped`: clear Date dropped.
- Status → `done`: fill Date done, and fill `Evidence` with the
  anchor(s) for the code that landed if the task maps to a concrete
  file/symbol/test. Reverting from `done`: clear Date done; leave
  Evidence (stale-but-harmless) or update it.
- `Evidence` anchors assert presence only. A `done` task whose Evidence
  anchors no longer resolve is plan-vs-code drift, surfaced by
  `reconcile-status` (not stored).
- Anchor maintenance — the same-edit rule: an edit that moves or
  abolishes an anchor's target repairs the anchor **in that same
  change**, in one of two modes. **Moved** (the evidenced fact persists
  under a new path/string — a rename or relocation): repoint the anchor
  to the equivalent new target. **Abolished** (the fact ceases to exist
  in the working tree): pin the anchor to history instead — rewrite it
  as `git:<short-sha>:<original-anchor>`, where the sha names the last
  commit at which the original anchor resolved. Pinning preserves the
  original claim verbatim; never rewrite a record's prose to match a
  rename. The mode is determined by whether the original claim still has
  a truthful in-tree witness — not by editor judgment.
- A dangling anchor discovered on a `done` task later (by
  `audit-artifacts` or `reconcile-status`) is repaired per the same
  rule — repointed if the fact moved, pinned at the last resolving
  commit if it was abolished — not merely reported.
- On a `done` task, every `Evidence` entry MUST be a machine-resolvable
  anchor in one of the five forms above (`file:` / `grep:` / `symbol:` /
  `test:` / `git:`), not prose or a malformed placeholder — `audit-artifacts` treats malformed Evidence on a done task
  as a Blocker, because it cannot be resolved against the tree. Human
  explanation belongs in `Notes` (or, post-archival, `Summary`).
- Every task carries `Implements` and/or `Mitigates`; every reference
  resolves (active or archive in same scope).
- Decision/mitigation with zero pointing tasks is a smell — built,
  environmental, or planning gap. `audit-artifacts` surfaces.
- Size in absolute days. Anything >L must split.
- Promotion does not migrate tasks. Existing tasks keep feature-level
  references; new tasks target the promoted (project-level) ID.

---

## RETROSPECTIVES

### `YYYY-MM-DD.md` fields

- **Cycle**: period covered (date range, milestone, "since last
  retrospective", phase). Human-readable; the boundary is part of the
  record.
- **Boundary-end**: YYYY-MM-DD, the last day this retrospective's cycle
  covers — the **machine-readable** end of the period `Cycle` describes
  in prose. This is the authoritative compaction frontier: `archive-cycle`
  compacts a reaped record only once its terminal date is at or before
  some retrospective's `Boundary-end`. Required, and must be ISO — a
  retrospective without a parseable `Boundary-end` advances no frontier,
  so compaction safely skips (records stay uncompacted in `archive/`).
  For an open-ended "since last retrospective" cycle, set it to the day
  the retro is written (anything terminal up to then was harvestable).
- **Date**: YYYY-MM-DD written
- **Evidence**: ID + one-line observation, grouped by category:
  - *Risks that materialized*
  - *Risks that didn't*
  - *Decisions that held*
  - *Decisions that broke*
  - *Silent reversals*
  - *Tasks dropped mid-cycle*
  - *Spikes*
  - *Prior watch-for review*
- **Patterns**: 2-5 calibration claims, each backed by ≥2 evidence
  items
- **Watch-for**: 3-7 items for next cycle, each tied to a pattern
- **Prior watch-for review**: which prior items came true, partially,
  or didn't, plus misses (hits not on the list). Empty on first retro
  only.

### `retrospectives/INDEX.md` line format

```
YYYY-MM-DD | <cycle name>
```

### Update rules

- New retros append. Create `YYYY-MM-DD.md`, add INDEX line.
- Prior retros never rewritten — editing destroys calibration signal.
- Retros do not modify decisions/risks/tasks. Recommendations live in
  Watch-for; supersession flows through `challenge-me`, re-triage
  through `triage-risks`.
- Watch-for is the load-bearing output for next-cycle `challenge-me`
  and `red-team-me`.
- Prior watch-for review mandatory from second retrospective onward.

---

## ARCHIVAL

Archival is **two decoupled steps with different cadences**, both
performed by `archive-cycle`, which is idempotent and safe to run any
time, plus a **settle** pass for accepted decisions that runs with the
reap. Separating them is what bounds the active read path to in-flight
work *within* a cycle, not just at its boundary.

**Step 1 — Reap (continuous; keeps the active set bounded).** The moment
a record reaches a terminal state it is eligible to leave the active
directory. `archive-cycle` runs `~/.treenail/scripts/archive_cycle.py` to move
eligible records from `<artifact>/` to `<artifact>/archive/` with full
prose retained, then rebuilds the active and archive indexes from the
records. Run this on cadence (e.g. session start), not only at cycle
boundaries. Eligibility:

- **Decisions**: Status ∈ {`superseded`, `deprecated`, `promoted`}.
- **Risks**: no disposition reaps purely on its own state, because a
  resolved risk is still a standing concern that next cycle's
  `challenge-me`/`red-team-me` (active-INDEX readers) should keep seeing
  until it has been reviewed.
  - `accept` reaps once a **retrospective has reviewed it** — its `Date`
    is at or before the latest retrospective's `Boundary-end` (the same
    machine-readable frontier compaction uses) — or on explicit user
    confirmation. An accepted risk newer than the last retro stays active
    as live calibration signal.
  - `fix` and `defer` reap **only after user confirmation**, because
    eligibility turns on state the record itself does not carry. A `fix`
    is spent only once its superseding decision is actually
    *implemented*, and implementation status is **not stored** — it is
    derived by `reconcile-status` — so `archive-cycle` must not infer it
    from the record. A `defer` is spent only once its trigger has passed
    without firing, which is a judgment. List both kinds and confirm
    (optionally citing `reconcile-status`'s implementation view for the
    fixing decision) before reaping. Confirmation fills `Date resolved`
    so later compaction has a machine-readable terminal date.
- **Tasks**: Status ∈ {`done`, `dropped`}. No date gate — full prose is
  preserved in `archive/`, so the retrospective can still read it.

**Settle (runs with the reap; keeps the active *decision* set bounded).**
`accepted` is not a terminal status, so without settling every decision
ever accepted would stay on the hot path and decision reads would grow
with project history rather than with active work. An accepted decision
**settles** — `archive_cycle.py` moves it to `decisions/archive/` with
full prose and `Status: accepted` unchanged — when all of these hold, as
derived by `reconcile.py` (the same code that reports drift):

- its view is `implemented` or `partial`;
- every contributing `done` task has Evidence and every anchor resolves
  (`verified`) — a decision whose drift cannot be detected never settles;
- no active risk with an open disposition (`pending` / `fix` /
  `mitigate` / `defer`) lists it in `Related decisions`;
- a retrospective has covered it: its last contributing `Date done` is at
  or before the latest `Boundary-end`.

Settling is **reversible and re-checked on every run**: a settled decision
that stops qualifying — drift, a new implementing task, a new open risk —
moves straight back to the active dir (the retrospective gate is not
re-applied). Its location is therefore a cache of derived state, rebuilt
on each `archive-cycle`, never an authored fact. Settled decisions are
never compacted: their Context and Rationale are what future work builds
on.

**Step 2 — Compact (at cycle boundary; shrinks consumed records).** Once
a retrospective has covered a record's terminal date, its prose has been
harvested and the body can collapse. The consumption frontier is the
latest retrospective's machine-readable **Boundary-end** field (never
fuzzy `Cycle` prose): `archive-cycle` compacts any *uncompacted* record
in `archive/` whose terminal date is at or before that frontier. The
eligible set is computed deterministically by
`~/.treenail/scripts/compact-select.py` — **if no retrospective carries a
parseable `Boundary-end`, that script reports no frontier and compaction
is skipped entirely** (reaped records simply stay uncompacted in
`archive/`, already off the hot path, until a retrospective harvests
them). This fail-safe is what guarantees prose is never collapsed before
a retrospective could read it. For each eligible record, replace the body
with a 3-5 line summary preserving ID, Title, terminal Status/Disposition,
the **projection-required fields** so the compacted record still yields a
complete INDEX line (**Size** for tasks, **Severity** — and Likelihood —
for risks; decisions need only Status), terminal date (`Date superseded` /
`Date deprecated` / `Date promoted` / `Date resolved` / `Date done` /
`Date dropped` as applicable), **Date archived** (today), key links
(Superseded by / Supersedes / Promoted to / Promoted from / Implements /
Mitigates / Action / **Evidence**), and a 1-2 sentence collapse of the
prose. Full content remains in git history.

A record with no parseable terminal date is **held uncompacted** —
`compact-select.py` lists it as `SKIP` rather than guessing, and it stays
full-bodied in `archive/` (harmless — already off the hot path) until it
carries one. A well-formed terminal record always has one (`Date
superseded` / `Date deprecated` / `Date promoted` for terminal decisions,
`Date` for accepted risks, `Date resolved` for confirmed fix/defer risks,
`Date done` for a `done` task, `Date dropped` for a `dropped` task), so a
SKIP flags a record whose terminal date field was left empty — that is the
thing to fix, not a permanent state.

So `archive/` holds three states:

- **archived, uncompacted** — full body, terminal, not yet consumed by a
  retrospective. No `Date archived`/`Summary`. Out of the active read
  path but fully readable (the retrospective reads these).
- **archived, compacted** — ≤5-line summary, post-retrospective; has
  `Date archived` + `Summary`.
- **settled** (decisions only) — `Status: accepted`, full body, never
  compacted. Identified by its status line in `decisions/archive/INDEX.md`.

Compaction never moves the INDEX line — the reap already moved it to
`<artifact>/archive/INDEX.md`, and a record's archive-index line is
identical whether its body is still full or compacted (location, not
compaction state, is what the line encodes). Status, Disposition, and
supersession links never change at either step — archival is never a state
transition — settling included. The only field archive-cycle may add
during reap is `Date resolved` on explicitly confirmed `fix`/`defer` risks.

Skills resolving an ID reference must check both `<artifact>/<ID>.md`
and `<artifact>/archive/<ID>.md`. Likewise, skills that need the full
record set — `reconcile-status` (because `done` tasks are reaped),
`retrospective`, and `audit-artifacts`' cross-link pass — read both
`<artifact>/INDEX.md` and `<artifact>/archive/INDEX.md`; day-to-day
skills read only the active `<artifact>/INDEX.md`. The one exception is
reading **standing constraints** ("what is already decided?"): settled
decisions are still in effect, so a skill that needs that view reads the
`| accepted |` lines of `decisions/archive/INDEX.md` too — one line each,
never their bodies unless a question depends on one.

---

## SCOPE

- Project-level: `/docs/<artifact>/`
- Feature-level: `/docs/features/<feature>/<artifact>/`

Same structure both. IDs are scope-local — a feature's D-001 is not
the project's D-001.

Cross-scope linking only via `Promoted to` / `Promoted from`, in the
form `project:D-NNN` or `feature:<name>/D-NNN`. The `promote` skill
executes the mechanics.

**Qualified references.** A bare ID in a link field (`Related
decisions`, `Supersedes`, `Implements`, `Action`, …) always means *this*
scope. When `promote` copies a record up, every bare intra-scope ID in
the copy is rewritten to qualified form (`feature:<name>/D-003`), because
left bare it would silently resolve to an unrelated project record.
Qualified references are provenance pointers: scripts never resolve or
project them in the local scope.

Phased plans (from `sequence-work`) are ephemeral and do not follow
these conventions. `tasks/` is durable; the ordering over tasks is
not.
