#!/usr/bin/env python3
"""test_pipeline.py — golden / determinism / invariant tests for the
deterministic core of the planning pipeline.

The pipeline's whole value proposition is that the per-record `<ID>.md`
files are the source of truth and every projection (INDEX, the audit
report, compaction eligibility, the reconcile view) is a DETERMINISTIC,
rebuildable function of them. That guarantee lives entirely in these
scripts, so it needs to be pinned: a future "small improvement" to
`parse_record` or a regex must not silently change what every INDEX and
audit produces.

These tests build throwaway `docs/` trees in a tmp dir and drive the
scripts exactly as the skills do — via subprocess for the CLI tools
(`audit.py`, `compact-select.py`, `reconcile.py`, `reconcile_smells.py`,
`archive_cycle.py`, `mint_id.py`) and via direct import for the projection
unit tests.

Run:  python3 -m unittest discover -s _shared/scripts/tests
  or: python3 _shared/scripts/tests/test_pipeline.py
"""

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)

import reindex  # noqa: E402  (path set above)
import spec_version  # noqa: E402

PY = sys.executable


def run(script, *args, **kw):
    """Run a scripts/ CLI tool, return (rc, stdout, stderr)."""
    cmd = [PY, os.path.join(SCRIPTS, script), *args]
    # The scripts reconfigure stdio to UTF-8 (R-010); decode the same way
    # so captures don't depend on the host locale (Windows cp1252).
    p = subprocess.run(cmd, capture_output=True, encoding="utf-8",
                       errors="replace", **kw)
    return p.returncode, p.stdout, p.stderr


def write(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(textwrap.dedent(body).lstrip("\n"))


def build_clean_scope(root):
    """A structurally-valid project scope exercising the interesting shapes:
    a superseded↔supersedes pair, a mitigate risk with a task, a defer with
    an observable trigger, a `done` task with an Evidence anchor, and a
    `dropped` task carrying Date dropped. Returns the docs dir. Runs reindex
    so all INDEX files are present and correct."""
    docs = os.path.join(root, "docs")
    write(f"{docs}/decisions/D-001.md", """
        ## D-001: Use Postgres as the primary datastore
        - **Status**: accepted
        - **Date**: 2025-03-14
        - **Context**: Need a transactional store.
        - **Decision**: Use Postgres 15+.
        - **Rationale**: One datastore is simpler.
    """)
    write(f"{docs}/decisions/D-002.md", """
        ## D-002: Authenticate via OAuth2
        - **Status**: accepted
        - **Date**: 2025-08-21
        - **Context**: Mobile clients in scope.
        - **Decision**: OAuth2 with PKCE.
        - **Rationale**: Standards-based.
    """)
    # Superseded pair, both active (tests intra-scope symmetry + the
    # terminal-in-active INFO).
    write(f"{docs}/decisions/D-003.md", """
        ## D-003: Session cookies
        - **Status**: superseded
        - **Date**: 2025-04-02
        - **Date superseded**: 2025-08-21
        - **Context**: Browser-only admin panel.
        - **Decision**: Opaque session cookies.
        - **Rationale**: Path of least resistance.
        - **Superseded by**: D-004
    """)
    write(f"{docs}/decisions/D-004.md", """
        ## D-004: OAuth2 refresh tokens
        - **Status**: accepted
        - **Date**: 2025-08-21
        - **Context**: Replaces cookies.
        - **Decision**: Opaque refresh tokens.
        - **Rationale**: Revocation under our control.
        - **Supersedes**: D-003
    """)
    write(f"{docs}/risks/R-001.md", """
        ## R-001: Refresh tokens leaked from client storage
        - **Severity**: high
        - **Likelihood**: medium
        - **Disposition**: mitigate
        - **Date**: 2025-08-23
        - **Description**: Token exfiltration grants long access.
        - **Disposition rationale**: Bound blast radius.
        - **Action**: Rotate on use. Tracked as T-010.
        - **Related decisions**: D-004
    """)
    write(f"{docs}/risks/R-002.md", """
        ## R-002: Postgres write throughput under tenant growth
        - **Severity**: high
        - **Likelihood**: medium
        - **Disposition**: defer
        - **Date**: 2025-03-20
        - **Description**: Lock contention at month-end.
        - **Disposition rationale**: Trigger is far off.
        - **Action**: Revisit when active tenants exceed 300 or p95 > 500ms.
        - **Related decisions**: D-001
    """)
    write(f"{docs}/tasks/T-010.md", """
        ## T-010: Rotate refresh token on every use
        - **Status**: done
        - **Size**: M
        - **Implements**: D-004
        - **Mitigates**: R-001
        - **Acceptance**: every refresh rotates the token.
        - **Evidence**:
          - `symbol:src/auth/refresh.ts:rotateRefreshToken`
        - **Date done**: 2025-09-04
    """)
    write(f"{docs}/tasks/T-011.md", """
        ## T-011: Add OAuth2 PKCE flow
        - **Status**: todo
        - **Size**: M
        - **Implements**: D-002
        - **Acceptance**: PKCE authorization code flow works end to end.
    """)
    # dropped task carrying a parseable Date dropped (the #3 fix).
    write(f"{docs}/tasks/archive/T-012.md", """
        ## T-012: Per-device anomaly detection
        - **Status**: dropped
        - **Size**: L
        - **Implements**: D-002
        - **Acceptance**: alert on fingerprint changes.
        - **Date done**:
        - **Date dropped**: 2025-10-12
        - **Notes**: Redundant after D-004.
    """)
    write(f"{docs}/retrospectives/2025-12-01.md", """
        ## Retrospective: 2025-12-01
        - **Cycle**: Q4
        - **Boundary-end**: 2025-12-01
        - **Date**: 2025-12-01
    """)
    rc, out, err = run("reindex.py", docs)
    assert rc == 0, f"fixture reindex not clean: {out}\n{err}"
    return docs


class TestReindexProjection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.docs = build_clean_scope(self.tmp)

    def idx(self, rel):
        with open(os.path.join(self.docs, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_determinism_byte_identical(self):
        # Snapshot every index that exists (an empty archive dir gets no
        # INDEX file — that is correct), rebuild, compare byte-for-byte.
        candidates = [
            "decisions/INDEX.md", "decisions/archive/INDEX.md",
            "risks/INDEX.md", "risks/archive/INDEX.md",
            "tasks/INDEX.md", "tasks/archive/INDEX.md",
            "retrospectives/INDEX.md",
        ]
        indexes = [p for p in candidates
                   if os.path.exists(os.path.join(self.docs, p))]
        self.assertIn("tasks/archive/INDEX.md", indexes)  # fixture sanity
        before = {p: self.idx(p) for p in indexes}
        rc, _, _ = run("reindex.py", self.docs)
        self.assertEqual(rc, 0)
        for p in indexes:
            self.assertEqual(before[p], self.idx(p), f"{p} not byte-identical")

    def test_decision_supersede_suffix(self):
        self.assertIn("D-003 | superseded | Session cookies (→ D-004)",
                      self.idx("decisions/INDEX.md"))

    def test_risk_mitigate_task_suffix(self):
        self.assertIn(
            "R-001 | mitigate | high | Refresh tokens leaked from client "
            "storage [tasks: T-010]", self.idx("risks/INDEX.md"))

    def test_done_task_projects_date_done(self):
        self.assertIn(
            "T-010 | done | M | D-004,R-001 | Rotate refresh token on every "
            "use | 2025-09-04", self.idx("tasks/INDEX.md"))

    def test_dropped_task_projects_date_dropped(self):
        # Regression for the #3 fix: the terminal-date column for a dropped
        # task is Date dropped, not empty.
        self.assertIn(
            "T-012 | dropped | L | D-002 | Per-device anomaly detection | "
            "2025-10-12", self.idx("tasks/archive/INDEX.md"))

    def test_open_task_does_not_project_stale_terminal_date(self):
        write(f"{self.docs}/tasks/T-013.md", """
            ## T-013: Reopened work
            - **Status**: todo
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        self.assertIn(
            "T-013 | todo | S | D-001 | Reopened work |",
            self.idx("tasks/INDEX.md"))
        self.assertNotIn("Reopened work | 2025-01-01", self.idx("tasks/INDEX.md"))

    def test_index_no_trailing_whitespace_or_blank_lines(self):
        for p in ("decisions/INDEX.md", "tasks/INDEX.md", "risks/INDEX.md"):
            txt = self.idx(p)
            self.assertTrue(txt.endswith("\n"))
            for ln in txt.splitlines():
                self.assertEqual(ln, ln.rstrip(), f"trailing ws in {p}")
                self.assertTrue(ln.strip(), f"blank line in {p}")


    def test_ids_in_skips_scope_qualified_refs(self):
        self.assertEqual(
            reindex.ids_in("D-001, project:D-002, feature:billing/D-003 and D-004", "D"),
            ["D-001", "D-004"])


class TestReindexParser(unittest.TestCase):
    """Direct unit tests of the authoritative parser/projector."""

    def test_multiline_action_recovers_task_ids(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "R-009.md")
        write(p, """
            ## R-009: Some risk
            - **Severity**: high
            - **Likelihood**: medium
            - **Disposition**: mitigate
            - **Date**: 2025-01-01
            - **Description**: x.
            - **Disposition rationale**: y.
            - **Action**: Implement rotation across
              T-031, T-032 and also T-033 for coverage.
            - **Related decisions**: D-019
        """)
        rid, title, fields = reindex.parse_record(p)
        self.assertEqual(rid, "R-009")
        line = reindex.project("risks", rid, title, fields, [])
        self.assertIn("[tasks: T-031,T-032,T-033]", line)

    def test_malformed_missing_status_is_reported(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "D-001.md")
        write(p, """
            ## D-001: No status here
            - **Date**: 2025-01-01
        """)
        rid, title, fields = reindex.parse_record(p)
        malformed = []
        reindex.project("decisions", rid, title, fields, malformed)
        self.assertIn(("D-001", "Status"), malformed)


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.docs = build_clean_scope(self.tmp)

    def test_clean_tree_has_no_blockers(self):
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 0, f"expected clean, got:\n{out}")
        self.assertIn("0 blocker(s)", out)

    def test_pending_disposition_is_blocker(self):
        write(f"{self.docs}/risks/R-003.md", """
            ## R-003: Untriaged risk
            - **Severity**: low
            - **Likelihood**: low
            - **Disposition**: pending
            - **Description**: not yet triaged.
        """)
        run("reindex.py", self.docs, "risks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("pending", out)

    def test_dangling_implements_is_blocker(self):
        write(f"{self.docs}/tasks/T-013.md", """
            ## T-013: Points at a missing decision
            - **Status**: todo
            - **Size**: S
            - **Implements**: D-999
            - **Acceptance**: whatever.
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("D-999", out)

    def test_done_without_date_is_blocker(self):
        write(f"{self.docs}/tasks/T-014.md", """
            ## T-014: Done but no date
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("Date done", out)

    def test_dropped_without_date_dropped_is_warn(self):
        # #3 regression: warn (not blocker) so the body can't silently
        # become permanently un-compactable.
        write(f"{self.docs}/tasks/archive/T-015.md", """
            ## T-015: Dropped, no Date dropped
            - **Status**: dropped
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Notes**: dropped.
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 0, "missing Date dropped must not be a blocker")
        self.assertIn("Date dropped", out)

    def test_index_drift_is_blocker(self):
        # Hand-corrupt an INDEX line; audit must flag drift, not accept it.
        idx = os.path.join(self.docs, "tasks/INDEX.md")
        with open(idx, encoding="utf-8") as fh:
            txt = fh.read()
        with open(idx, "w", encoding="utf-8") as fh:
            fh.write(txt.replace("| todo |", "| done |"))
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("INDEX drift", out)

    def test_done_symbol_anchor_requires_regex(self):
        write(f"{self.docs}/tasks/T-016.md", """
            ## T-016: Weak symbol anchor
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `symbol:src/auth.ts`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("symbol anchor requires <path>:<regex>", out)

    def test_empty_anchor_targets_are_blockers_on_done_tasks(self):
        write(f"{self.docs}/tasks/T-017.md", """
            ## T-017: Empty file anchor
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `file:`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("file anchor requires a path", out)

    def test_done_git_pinned_anchor_is_well_formed(self):
        write(f"{self.docs}/tasks/T-018.md", """
            ## T-018: Pinned evidence
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `git:abc1234:grep:"name": "treenail" in cli/package.json`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 0, f"git: pin must be well-formed, got:\n{out}")
        self.assertNotIn("malformed Evidence anchor", out)

    def test_done_git_anchor_bad_sha_is_blocker(self):
        write(f"{self.docs}/tasks/T-019.md", """
            ## T-019: Pin without a sha
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `git:not-a-sha:file:cli/package.json`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("hex commit sha", out)

    def test_several_anchors_in_one_span_is_blocker(self):
        for ev in ("grep:x in a.md; file:LICENSE",
                   "`grep:x in a.py ; symbol:b.py:def y`",
                   "`file:a.md, test:cli/test/x.mjs`"):
            write(f"{self.docs}/tasks/T-020.md", f"""
                ## T-020: Packed evidence
                - **Status**: done
                - **Size**: S
                - **Implements**: D-001
                - **Acceptance**: x.
                - **Evidence**: {ev}
                - **Date done**: 2025-01-01
            """)
            run("reindex.py", self.docs, "tasks")
            rc, out, _ = run("audit.py", self.docs)
            self.assertEqual(rc, 1, ev)
            self.assertIn("several anchors in one span", out)

    def test_commas_inside_one_anchor_are_fine(self):
        write(f"{self.docs}/tasks/T-021.md", """
            ## T-021: Comma in a pattern
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `grep:Claude Code, Codex CLI, and opencode in README.md`, `file:LICENSE`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("several anchors", out)

    def test_invalid_regex_anchor_is_blocker(self):
        write(f"{self.docs}/tasks/T-022.md", """
            ## T-022: Unbalanced paren
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `grep:foo( in src/p.txt`
            - **Date done**: 2025-01-01
        """)
        run("reindex.py", self.docs, "tasks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("not a valid regex", out)

    def test_fix_risk_missing_decision_is_blocker(self):
        write(f"{self.docs}/risks/R-003.md", """
            ## R-003: Fixed by missing decision
            - **Severity**: high
            - **Likelihood**: high
            - **Disposition**: fix
            - **Date**: 2025-01-01
            - **Description**: x.
            - **Disposition rationale**: y.
            - **Action**: Superseded by D-999.
            - **Related decisions**: D-001
        """)
        run("reindex.py", self.docs, "risks")
        rc, out, _ = run("audit.py", self.docs)
        self.assertEqual(rc, 1)
        self.assertIn("missing decision(s) D-999", out)

    def test_brownfield_tasks_do_not_mean_decompose_ran(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/decisions/D-001.md", """
            ## D-001: Existing implementation
            - **Status**: accepted
            - **Date**: 2025-01-01
            - **Context**: x.
            - **Decision**: y.
            - **Rationale**: z.
        """)
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: Brownfield observed implementation
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `file:README.md`
            - **Date done**: 2025-01-02
            - **Notes**: brownfield-observed.
        """)
        write(f"{docs}/risks/R-001.md", """
            ## R-001: Guard not decomposed yet
            - **Severity**: high
            - **Likelihood**: medium
            - **Disposition**: mitigate
            - **Date**: 2025-01-01
            - **Description**: x.
            - **Disposition rationale**: y.
            - **Action**: Add a guard during decomposition.
            - **Related decisions**: D-001
        """)
        run("reindex.py", docs)
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 0)
        self.assertIn("not yet decomposed", out)


class TestAuditSpecV2(unittest.TestCase):
    """Spec v2 behavior-detail warnings fire only on a project stamped `2`,
    so v1 projects (written before the fields existed) get no new noise."""

    THIN_M_TASK = """
        ## T-020: Medium task with no behavior scenarios
        - **Status**: todo
        - **Size**: M
        - **Implements**: D-001
        - **Acceptance**: x.
    """
    DONE_UNVERIFIED = """
        ## T-021: Done with no verification note
        - **Status**: done
        - **Size**: S
        - **Implements**: D-001
        - **Acceptance**: x.
        - **Evidence**: `file:README.md`
        - **Date done**: 2025-01-02
    """
    HIGH_RISK_NO_TRIGGER = """
        ## R-020: High risk with no trigger or detection
        - **Severity**: high
        - **Likelihood**: low
        - **Disposition**: accept
        - **Date**: 2025-01-02
        - **Description**: something breaks.
        - **Disposition rationale**: fine.
        - **Action**: none
        - **Related decisions**: D-001
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.docs = build_clean_scope(self.tmp)
        write(f"{self.docs}/tasks/T-020.md", self.THIN_M_TASK)
        write(f"{self.docs}/tasks/T-021.md", self.DONE_UNVERIFIED)
        write(f"{self.docs}/risks/R-020.md", self.HIGH_RISK_NO_TRIGGER)
        run("reindex.py", self.docs, "tasks")
        run("reindex.py", self.docs, "risks")

    def stamp(self, version):
        with open(f"{self.docs}/.treenail-version", "w", encoding="utf-8") as fh:
            fh.write(version + "\n")

    def test_v2_warns_on_missing_behavior_detail(self):
        self.stamp("2")
        rc, out, err = run("audit.py", self.docs)
        self.assertEqual(rc, 0, f"v2 checks must only warn:\n{out}{err}")
        self.assertIn("T-020: M task has no 'Behavior'", out)
        self.assertIn("T-021: done task has no 'Verification'", out)
        self.assertIn("R-020: high risk has no Trigger or Detection", out)

    def test_v1_and_unmarked_projects_get_no_v2_warnings(self):
        for version in (None, "1"):
            if version:
                self.stamp(version)
            rc, out, err = run("audit.py", self.docs)
            self.assertEqual(rc, 0, f"{out}{err}")
            for needle in ("'Behavior'", "'Verification'", "Trigger"):
                self.assertNotIn(needle, out, f"version {version!r}")

    def test_v2_fields_present_clear_the_warnings(self):
        self.stamp("2")
        def extend(body, extra):
            return textwrap.dedent(body) + textwrap.dedent(extra).lstrip("\n")
        write(f"{self.docs}/tasks/T-020.md", extend(self.THIN_M_TASK, """
            - **Behavior**:
              - given an empty cart, when checking out, then 400 is returned
            - **Contract**: returns null when not found; never throws.
        """))
        write(f"{self.docs}/tasks/T-021.md", extend(self.DONE_UNVERIFIED, """
            - **Verification**: `npm test`: 12 passed
        """))
        write(f"{self.docs}/risks/R-020.md", extend(self.HIGH_RISK_NO_TRIGGER, """
            - **Trigger**: two writers commit in the same second.
            - **Detection**: none: silent.
        """))
        run("reindex.py", self.docs, "tasks")
        run("reindex.py", self.docs, "risks")
        rc, out, err = run("audit.py", self.docs)
        self.assertEqual(rc, 0, f"{out}{err}")
        for rid in ("T-020:", "T-021:", "R-020:"):
            self.assertNotIn(f"  {rid} ", out.split("== INFO ==")[0])

    def test_runtime_accepts_both_versions_and_refuses_unknown(self):
        for version in ("1", "2"):
            self.stamp(version)
            rc, _, err = run("reindex.py", self.docs, "tasks")
            self.assertEqual(rc, 0, err)
        self.stamp("3")
        rc, _, err = run("reindex.py", self.docs, "tasks")
        self.assertEqual(rc, 4)
        self.assertIn("not supported", err)


class TestAuditCrossChecks(unittest.TestCase):
    """#6/#7 — header↔filename, duplicate-across-dirs, retro INDEX drift,
    and ranged ID-gap output."""

    def _dec(self, path, header, extra=""):
        write(path, f"""
            ## {header}
            - **Status**: accepted
            - **Date**: 2025-01-01
            - **Context**: x
            - **Decision**: y
            - **Rationale**: z
            {extra}
        """)

    def test_header_filename_mismatch_is_blocker(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        self._dec(f"{docs}/decisions/D-007.md", "D-003: wrong id in header")
        run("reindex.py", docs, "decisions")
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 1)
        self.assertIn("does not match filename", out)

    def test_non_padded_filename_is_blocker(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        self._dec(f"{docs}/decisions/D-1.md", "D-001: padded header")
        run("reindex.py", docs, "decisions")
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 1)
        self.assertIn("filename must be zero-padded", out)

    def test_duplicate_id_across_dirs_is_blocker(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        self._dec(f"{docs}/decisions/D-001.md", "D-001: active copy")
        self._dec(f"{docs}/decisions/archive/D-001.md",
                  "D-001: archive copy", "- **Superseded by**: D-002")
        run("reindex.py", docs, "decisions")
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 1)
        self.assertIn("both active and archive", out)

    def test_retro_index_drift_is_blocker(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/retrospectives/2025-12-01.md", """
            ## Retrospective: 2025-12-01
            - **Cycle**: Q4
            - **Boundary-end**: 2025-12-01
            - **Date**: 2025-12-01
        """)
        write(f"{docs}/retrospectives/INDEX.md", "2025-99-99 | Wrong line\n")
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 1)
        self.assertIn("retrospectives/INDEX.md", out)

    def test_id_gap_is_one_ranged_info_line(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        self._dec(f"{docs}/decisions/D-001.md", "D-001: first")
        self._dec(f"{docs}/decisions/D-005.md", "D-005: fifth")
        run("reindex.py", docs, "decisions")
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 0)  # gaps are INFO, not blockers
        gap_lines = [ln for ln in out.splitlines() if "ID gap" in ln]
        self.assertEqual(len(gap_lines), 1, gap_lines)
        self.assertIn("D-002..D-004", gap_lines[0])

    def test_feature_promotion_missing_project_destination_is_blocker(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        feature = os.path.join(docs, "features", "billing")
        self._dec(
            f"{feature}/decisions/D-001.md",
            "D-001: feature decision",
            """
            - **Status**: promoted
            - **Date promoted**: 2025-02-01
            - **Promoted to**: project:D-999
            """,
        )
        run("reindex.py", feature, "decisions")
        rc, out, _ = run("audit.py", feature, "--project", docs)
        self.assertEqual(rc, 1)
        self.assertIn("destination decision does not exist", out)

    def test_feature_promotion_round_trip_clean(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        feature = os.path.join(docs, "features", "billing")
        self._dec(
            f"{feature}/decisions/D-001.md",
            "D-001: feature decision",
            """
            - **Status**: promoted
            - **Date promoted**: 2025-02-01
            - **Promoted to**: project:D-002
            """,
        )
        self._dec(
            f"{docs}/decisions/D-002.md",
            "D-002: project decision",
            "- **Promoted from**: feature:billing/D-001",
        )
        run("reindex.py", docs, "decisions")
        run("reindex.py", feature, "decisions")
        rc, out, _ = run("audit.py", feature, "--project", docs)
        self.assertEqual(rc, 0, out)


    def _risk(self, path, header, extra=""):
        write(path, f"""
            ## {header}
            - **Severity**: high
            - **Likelihood**: medium
            - **Disposition**: accept
            - **Date**: 2025-01-01
            - **Description**: x
            - **Disposition rationale**: y
            {extra}
        """)

    def _promoted_risk_pair(self, dest_related):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        feature = os.path.join(docs, "features", "billing")
        self._dec(f"{feature}/decisions/D-003.md", "D-003: feature choice")
        self._dec(f"{docs}/decisions/D-003.md", "D-003: unrelated project choice")
        self._risk(f"{feature}/risks/R-001.md", "R-001: feature risk", """
            - **Action**: none
            - **Related decisions**: D-003
            - **Promoted to**: project:R-001
            """)
        self._risk(f"{docs}/risks/R-001.md", "R-001: promoted risk", f"""
            - **Action**: none
            - **Related decisions**: {dest_related}
            - **Promoted from**: feature:billing/R-001
            """)
        run("reindex.py", docs)
        run("reindex.py", feature)
        return docs, feature

    def test_promoted_risk_with_verbatim_bare_link_warns(self):
        docs, feature = self._promoted_risk_pair("D-003")
        rc, out, _ = run("audit.py", feature, "--project", docs)
        self.assertIn("copied from R-001", out)

    def test_promoted_risk_with_qualified_link_is_clean(self):
        docs, feature = self._promoted_risk_pair("feature:billing/D-003")
        rc, out, _ = run("audit.py", feature, "--project", docs)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("copied from", out)

    def test_risk_without_related_decisions_is_info_not_warn(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        self._risk(f"{docs}/risks/R-001.md", "R-001: standalone risk",
                   "- **Action**: none")
        run("reindex.py", docs)
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 0, out)
        info = out.split("== INFO ==")[-1]
        self.assertIn("no 'Related decisions'", info)
        self.assertNotIn("== WARN ==", out)


class TestCompactSelect(unittest.TestCase):
    def test_no_boundary_returns_1_and_skips(self):
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        # Remove the retrospective so there is no Boundary-end frontier.
        os.remove(os.path.join(docs, "retrospectives/2025-12-01.md"))
        rc, out, _ = run("compact-select.py", docs)
        self.assertEqual(rc, 1)
        self.assertIn("NO BOUNDARY", out)

    def test_dropped_task_is_compact_eligible(self):
        # #3 regression: with a frontier past its drop date, the dropped
        # task is COMPACT, not SKIP.
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        rc, out, _ = run("compact-select.py", docs)
        self.assertEqual(rc, 0)
        self.assertIn("COMPACT  T-012", out)
        self.assertNotIn("SKIP     T-012", out)

    def test_superseded_decision_uses_terminal_date_not_acceptance_date(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/decisions/archive/D-001.md", """
            ## D-001: Old choice
            - **Status**: superseded
            - **Date**: 2025-01-01
            - **Date superseded**: 2025-07-01
            - **Superseded by**: D-002
            - **Summary**:
        """)
        write(f"{docs}/retrospectives/2025-06-01.md", """
            ## Retrospective: 2025-06-01
            - **Cycle**: H1
            - **Boundary-end**: 2025-06-01
            - **Date**: 2025-06-01
        """)
        rc, out, _ = run("compact-select.py", docs)
        self.assertEqual(rc, 0)
        self.assertIn("hold     D-001  (terminal 2025-07-01 > boundary)", out)
        self.assertNotIn("COMPACT  D-001", out)

    def test_superseded_decision_without_terminal_date_skips(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/decisions/archive/D-001.md", """
            ## D-001: Old choice
            - **Status**: superseded
            - **Date**: 2025-01-01
            - **Superseded by**: D-002
        """)
        write(f"{docs}/retrospectives/2025-06-01.md", """
            ## Retrospective: 2025-06-01
            - **Cycle**: H1
            - **Boundary-end**: 2025-06-01
            - **Date**: 2025-06-01
        """)
        rc, out, _ = run("compact-select.py", docs)
        self.assertEqual(rc, 0)
        self.assertIn("SKIP     D-001", out)


class TestArchiveCycleReap(unittest.TestCase):
    def test_dry_run_does_not_move_records(self):
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        rc, out, _ = run("archive_cycle.py", docs, "--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn("REAP  decisions/D-003", out)
        self.assertTrue(os.path.exists(f"{docs}/decisions/D-003.md"))

    def test_reap_moves_terminal_records_and_reindexes(self):
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        rc, out, _ = run("archive_cycle.py", docs)
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(f"{docs}/decisions/D-003.md"))
        self.assertTrue(os.path.exists(f"{docs}/decisions/archive/D-003.md"))
        self.assertFalse(os.path.exists(f"{docs}/tasks/T-010.md"))
        self.assertTrue(os.path.exists(f"{docs}/tasks/archive/T-010.md"))
        with open(f"{docs}/decisions/INDEX.md", encoding="utf-8") as fh:
            self.assertNotIn("D-003", fh.read())
        with open(f"{docs}/decisions/archive/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("D-003 | superseded", fh.read())

    def test_confirmed_fix_risk_gets_date_resolved_and_reaps(self):
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        write(f"{docs}/risks/R-003.md", """
            ## R-003: Superseded guard
            - **Severity**: high
            - **Likelihood**: high
            - **Disposition**: fix
            - **Date**: 2025-09-01
            - **Description**: x.
            - **Disposition rationale**: y.
            - **Action**: Superseded by D-004.
            - **Related decisions**: D-003
        """)
        run("reindex.py", docs, "risks")
        rc, out, _ = run(
            "archive_cycle.py", docs, "--confirm-risk", "R-003",
            "--today", "2025-12-02"
        )
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.exists(f"{docs}/risks/R-003.md"))
        with open(f"{docs}/risks/archive/R-003.md", encoding="utf-8") as fh:
            body = fh.read()
        self.assertIn("- **Date resolved**: 2025-12-02", body)
        with open(f"{docs}/risks/archive/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("R-003 | fix | high |", fh.read())


    def test_accept_risk_reaps_only_after_boundary_or_confirmation(self):
        tmp = tempfile.mkdtemp()
        docs = build_clean_scope(tmp)
        write(f"{docs}/risks/R-004.md", """
            ## R-004: Accepted residual
            - **Severity**: low
            - **Likelihood**: low
            - **Disposition**: accept
            - **Date**: 2099-01-01
            - **Description**: x.
            - **Disposition rationale**: y.
            - **Action**: none
            - **Related decisions**: D-001
        """)
        run("reindex.py", docs, "risks")
        rc, out, _ = run("archive_cycle.py", docs, "--dry-run")
        self.assertIn("skip  R-004  (accept awaiting retrospective boundary)", out)
        rc, out, _ = run("archive_cycle.py", docs, "--confirm-risk", "R-004")
        self.assertEqual(rc, 0, out)
        self.assertIn("accept user-confirmed", out)
        with open(f"{docs}/risks/archive/R-004.md", encoding="utf-8") as fh:
            self.assertNotIn("Date resolved", fh.read())


class TestMintId(unittest.TestCase):
    def mint(self, dirpath, prefix):
        rc, out, err = run("mint_id.py", dirpath, prefix)
        self.assertEqual(rc, 0, err)
        return out.split("\t")[0].strip()

    def test_sequential_claims_increment(self):
        tmp = tempfile.mkdtemp()
        d = os.path.join(tmp, "decisions")
        a = self.mint(d, "D")
        b = self.mint(d, "D")
        self.assertEqual(a, "D-001")
        self.assertEqual(b, "D-002")  # the claimed file is counted next time

    def test_max_spans_active_and_archive(self):
        tmp = tempfile.mkdtemp()
        d = os.path.join(tmp, "decisions")
        os.makedirs(os.path.join(d, "archive"), exist_ok=True)
        # highest ID lives in archive — the next mint must clear it.
        open(os.path.join(d, "archive", "D-007.md"), "w").close()
        open(os.path.join(d, "D-003.md"), "w").close()
        self.assertEqual(self.mint(d, "D"), "D-008")


class TestCompactionPreservesProjectionFields(unittest.TestCase):
    """A compacted record must keep the fields its INDEX line projects
    (Size for tasks, Severity for risks), or reindex flags it malformed."""

    def test_compacted_task_keeps_size(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/tasks/archive/T-001.md", """
            ## T-001: Rotate refresh token
            - **Status**: done
            - **Size**: M
            - **Date done**: 2025-09-04
            - **Date archived**: 2026-01-01
            - **Implements**: D-019
            - **Evidence**: `symbol:src/auth/refresh.ts:rotateRefreshToken`
            - **Summary**: Shipped token rotation.
        """)
        rc, out, _ = run("reindex.py", docs, "tasks")
        self.assertEqual(rc, 0, f"compacted task flagged malformed:\n{out}")
        with open(f"{docs}/tasks/archive/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("T-001 | done | M |", fh.read())

    def test_compacted_risk_keeps_severity(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/risks/archive/R-001.md", """
            ## R-001: Refresh tokens leaked
            - **Severity**: high
            - **Likelihood**: medium
            - **Disposition**: accept
            - **Date**: 2025-08-23
            - **Date archived**: 2026-01-01
            - **Action**: none
            - **Summary**: Residual accepted after rotation shipped.
        """)
        rc, out, _ = run("reindex.py", docs, "risks")
        self.assertEqual(rc, 0, f"compacted risk flagged malformed:\n{out}")
        with open(f"{docs}/risks/archive/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("R-001 | accept | high |", fh.read())


class TestReconcile(unittest.TestCase):
    """The implementation view + Evidence-anchor drift detection (#2/#4)."""

    def _root(self):
        root = tempfile.mkdtemp()
        write(os.path.join(root, "src/auth/refresh.ts"),
              "export function rotateRefreshToken() { return 1; }\n")
        return root, os.path.join(root, "docs")

    def _dec(self, docs, did, title):
        write(f"{docs}/decisions/{did}.md", f"""
            ## {did}: {title}
            - **Status**: accepted
            - **Date**: 2025-01-01
            - **Context**: x
            - **Decision**: y
            - **Rationale**: z
        """)

    def test_todo_plus_dropped_is_not_started(self):
        # #4 regression: a decision with one todo + one dropped task is
        # not_started (nothing is in progress), NOT in_progress.
        root, docs = self._root()
        self._dec(docs, "D-001", "mixed coverage")
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: live work
            - **Status**: todo
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
        """)
        write(f"{docs}/tasks/archive/T-002.md", """
            ## T-002: abandoned work
            - **Status**: dropped
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Date dropped**: 2025-02-01
            - **Notes**: abandoned.
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("D-001: not_started", out)
        self.assertNotIn("D-001: in_progress", out)
        self.assertEqual(rc, 0)  # no done task ⇒ no drift

    def test_verified_implemented_exit_0(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "rotation")
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: rotate
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**:
              - `symbol:src/auth/refresh.ts:rotateRefreshToken`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("D-001: implemented  (verified)", out)
        self.assertEqual(rc, 0)

    def test_drift_exit_1(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "gone")
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: detector
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**:
              - `file:src/auth/does-not-exist.ts`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("UNVERIFIED: drift", out)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_malformed_symbol_anchor_is_not_verified(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "weak symbol")
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: weak
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `symbol:src/auth/refresh.ts`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("UNVERIFIED: drift", out)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def _pinned_root(self):
        """A tmp git repo where the committed evidence file is then removed
        from the working tree — D-025's 'abolished fact' shape: the anchor
        must resolve at the pinned commit, never in the tree."""
        root, docs = self._root()

        def git(*args):
            subprocess.run(["git", "-C", root, "-c", "user.email=t@test",
                            "-c", "user.name=t", "-c", "commit.gpgsign=false",
                            *args], check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)

        git("init", "-q")
        git("add", "src/auth/refresh.ts")
        git("commit", "-q", "-m", "evidence")
        p = subprocess.run(["git", "-C", root, "rev-parse", "--short",
                            "HEAD"], capture_output=True, encoding="utf-8")
        sha = p.stdout.strip()
        os.remove(os.path.join(root, "src/auth/refresh.ts"))
        return root, docs, sha

    def test_pinned_anchor_resolves_at_commit_not_tree(self):
        root, docs, sha = self._pinned_root()
        self._dec(docs, "D-001", "abolished fact")
        write(f"{docs}/tasks/T-001.md", f"""
            ## T-001: pinned
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**:
              - `git:{sha}:grep:rotateRefreshToken in src/auth`
              - `git:{sha}:file:src/auth/refresh.ts`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("D-001: implemented  (verified)", out)
        self.assertEqual(rc, 0)

    def test_dangling_pinned_anchor_is_drift(self):
        root, docs, sha = self._pinned_root()
        self._dec(docs, "D-001", "bad pin")
        write(f"{docs}/tasks/T-001.md", f"""
            ## T-001: dangling pin
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: `git:{sha}:file:src/auth/never-existed.ts`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("UNVERIFIED: drift", out)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_grep_anchor_scoped_to_dir(self):
        # "grep:<regex> in <dir>" resolves when the dir is a path prefix.
        root, docs = self._root()
        self._dec(docs, "D-001", "rotation")
        write(f"{docs}/tasks/T-001.md", """
            ## T-001: rotate
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**:
              - `grep:rotateRefreshToken in src/auth`
            - **Date done**: 2025-02-01
        """)
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("(verified)", out)
        self.assertEqual(rc, 0)


    # -- shared helpers for the anchor-engine tests -----------------------

    def _done(self, docs, evidence, tid="T-001"):
        write(f"{docs}/tasks/{tid}.md", f"""
            ## {tid}: anchor probe
            - **Status**: done
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**: {evidence}
            - **Date done**: 2025-02-01
        """)

    def _git(self, root, *args):
        subprocess.run(["git", "-C", root, "-c", "user.email=t@test",
                        "-c", "user.name=t", "-c", "commit.gpgsign=false",
                        *args], check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)

    def _head(self, root):
        return subprocess.run(["git", "-C", root, "rev-parse", "--short",
                               "HEAD"], capture_output=True,
                              encoding="utf-8").stdout.strip()

    # -- a record can never witness its own anchor ------------------------

    def test_unscoped_grep_cannot_match_its_own_record(self):
        # The only file containing the text is the task that declares it.
        root, docs = self._root()
        self._dec(docs, "D-001", "ghost")
        self._done(docs, "`grep:ghost_feature_xyz`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_test_id_cannot_match_its_own_record(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "ghost test")
        self._done(docs, "`test:ghost_suite_xyz`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_other_records_and_retrospectives_do_not_witness(self):
        # Neither a sibling record nor a retrospective quoting the text
        # counts; real code elsewhere still does.
        root, docs = self._root()
        self._dec(docs, "D-001", "ghost")
        self._done(docs, "`grep:ghost_feature_xyz`")
        write(f"{docs}/retrospectives/2025-03-01.md",
              "## Retrospective\n- quoted: ghost_feature_xyz\n")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 1)
        write(os.path.join(root, "src/ghost.py"), "ghost_feature_xyz = 1\n")
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("D-001: implemented  (verified)", out)
        self.assertEqual(rc, 0)

    def test_feature_scope_excludes_project_records_too(self):
        root, _docs = self._root()
        project = os.path.join(root, "docs")
        feature = os.path.join(project, "features", "web")
        self._dec(feature, "D-001", "ghost")
        self._done(feature, "`grep:ghost_feature_xyz`")
        write(f"{project}/tasks/T-900.md", "## T-900: mentions ghost_feature_xyz\n")
        run("reindex.py", feature)
        rc, out, _ = run("reconcile.py", feature, "--root", root)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_anchor_scoped_into_records_is_honoured(self):
        # An explicit claim about a record (scoped into docs/) still resolves.
        root, docs = self._root()
        self._dec(docs, "D-001", "record claim")
        self._done(docs, "`grep:Implements in docs/decisions`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 1)  # D-001.md has no "Implements" line
        self._done(docs, "`grep:Rationale in docs/decisions`")
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("(verified)", out)
        self.assertEqual(rc, 0)

    def test_record_exclusion_survives_scope_on_another_drive(self):
        # Windows relpath raises ValueError across drives (CI checks out on
        # D:, temp dirs live on C:); that must mean "no exclusion", not a
        # crash of every script that calls derive().
        import reconcile
        from unittest import mock
        with mock.patch.object(reconcile.os.path, "relpath",
                               side_effect=ValueError("different drives")):
            self.assertIsNone(reconcile.record_exclusion("C:/t/docs", "D:/repo"))

    def test_resolver_excludes_records(self):
        import reconcile
        root, docs = self._root()
        self._done(docs, "`grep:ghost_feature_xyz`")
        exclude = reconcile.record_exclusion(docs, root)
        r = lambda a: reconcile.resolve_anchor(a, root, exclude)
        self.assertFalse(r("grep:ghost_feature_xyz"))
        self.assertTrue(r("grep:rotateRefreshToken"))
        self.assertTrue(r("grep:ghost_feature_xyz in docs/tasks"))

    def test_pinned_anchor_cannot_match_record_committed_at_sha(self):
        root, docs, _sha = self._pinned_root()
        self._dec(docs, "D-001", "pinned ghost")
        self._done(docs, "`grep:ghost_feature_xyz`")
        self._git(root, "add", "docs")
        self._git(root, "commit", "-qm", "records")
        rsha = self._head(root)
        self._done(docs, f"`git:{rsha}:grep:ghost_feature_xyz`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)

    def test_packed_anchors_in_one_span_are_drift(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "packed")
        self._done(docs, "grep:rotateRefreshToken in src/auth; file:src/auth/refresh.ts")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("IMPLEMENTATION DRIFT: T-001", out)
        self.assertEqual(rc, 1)
        self._done(docs, "`grep:rotateRefreshToken in src/auth`, "
                         "`file:src/auth/refresh.ts`")
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("(verified)", out)
        self.assertEqual(rc, 0)

    # -- one engine, one rule set (no external search tool) ---------------

    def test_named_path_inside_skipped_dir_is_searched(self):
        # SKIP_DIRS (dist/, build/, ...) prunes only below the start point;
        # a file, directory, or glob prefix the anchor names is searched.
        import reconcile
        root, _docs = self._root()
        write(os.path.join(root, "dist/opencode/challenge-me/SKILL.md"),
              "Hard rule — rationale first.\n")
        f = "dist/opencode/challenge-me/SKILL.md"
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertTrue(r(f"grep:Hard rule in {f}"))
        self.assertTrue(r(f"grep:Hard rule in ./{f}"))
        self.assertTrue(r("grep:Hard rule in dist/opencode"))
        self.assertTrue(r("grep:Hard rule in dist/**/*.md"))
        self.assertFalse(r(f"grep:Hard rule in {f}.missing"))
        # Unscoped searches still skip generated output.
        self.assertFalse(r("grep:Hard rule"))

    def test_dist_anchor_verified_without_ripgrep(self):
        # Nothing external is needed: same verdict with an empty PATH.
        root, docs = self._root()
        write(os.path.join(root, "dist/opencode/challenge-me/SKILL.md"),
              "Hard rule — rationale first.\n")
        self._dec(docs, "D-001", "dist evidence")
        self._done(docs, "`grep:Hard rule — rationale first in "
                         "dist/opencode/challenge-me/SKILL.md`")
        run("reindex.py", docs)
        # The script is launched by absolute path (PY), so PATH needs
        # nothing on it.
        env = dict(os.environ, PATH=os.path.join(root, "no-such-bin"))
        rc, out, _ = run("reconcile.py", docs, "--root", root, env=env)
        self.assertIn("D-001: implemented  (verified)", out)
        self.assertEqual(rc, 0)

    def test_file_selection_rules(self):
        import reconcile
        root, _docs = self._root()
        write(f"{root}/.github/ci.yml", "only_in_hidden\n")
        write(f"{root}/src/a/b.py", "nested_marker\n")
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertTrue(r("grep:only_in_hidden"))      # hidden files count
        self.assertFalse(r("grep:nested_marker in src/*.py"))  # * = one segment
        self.assertTrue(r("grep:nested_marker in src/**/*.py"))
        self.assertTrue(r("grep:nested_marker in src/*/b.py"))
        self.assertTrue(r("grep:nested_marker in src/a/?.py"))
        self.assertTrue(r("grep:nested_marker in src/a/[ab].py"))
        self.assertFalse(r("grep:nested_marker in src/a/[!b].py"))

    def test_git_ignored_files_are_not_searched(self):
        import reconcile
        root, _docs = self._root()
        write(f"{root}/.gitignore", "gen/\n")
        write(f"{root}/gen/out.txt", "only_in_ignored\n")
        self._git(root, "init", "-q")
        self._git(root, "add", ".gitignore", "src")
        self._git(root, "commit", "-qm", "x")
        write(f"{root}/new.txt", "only_untracked\n")
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertFalse(r("grep:only_in_ignored"))
        self.assertTrue(r("grep:only_in_ignored in gen/out.txt"))  # named file
        self.assertTrue(r("grep:only_untracked"))  # in-flight work counts
        self.assertTrue(r("grep:rotateRefreshToken"))

    def test_matching_is_line_by_line_python_regex(self):
        import reconcile
        root, _docs = self._root()
        write(f"{root}/src/v.txt", "version 42 here\nfoo\nbar\n")
        with open(f"{root}/src/blob.bin", "wb") as fh:
            fh.write(b"\0binary_marker\n")
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertTrue(r("grep:version (?=42) in src/v.txt"))  # Python syntax
        self.assertTrue(r(r"grep:^foo$ in src/v.txt"))          # line anchors
        self.assertFalse(r(r"grep:foo\s+bar in src/v.txt"))     # no cross-line
        self.assertFalse(r("grep:binary_marker"))               # binary skipped

    def test_invalid_regex_is_malformed_not_literal(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "bad regex")
        write(f"{root}/src/p.txt", "call foo(\n")
        self._done(docs, "`grep:foo( in src/p.txt`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertIn("not a valid regex", out)
        self.assertEqual(rc, 1)
        self._done(docs, r"`grep:foo\( in src/p.txt`")
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 0, out)

    # -- pinned anchors use the same engine at the commit -----------------

    def test_pinned_search_uses_the_same_engine(self):
        import reconcile
        root, _docs = self._root()
        write(f"{root}/src/v.txt", "version 42 here\n-dash-start\n")
        write(f"{root}/dist/gen.txt", "generated_only\n")
        self._git(root, "init", "-q")
        self._git(root, "add", "src", "dist")
        self._git(root, "commit", "-qm", "x")
        sha = self._head(root)
        os.remove(f"{root}/src/v.txt")
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertTrue(r(rf"git:{sha}:grep:version \d+ in src/v.txt"))
        self.assertTrue(r(f"git:{sha}:grep:-dash-start in src/v.txt"))
        self.assertTrue(r(f"git:{sha}:grep:version (?=42) in src"))
        self.assertTrue(r(f"git:{sha}:grep:version in src/*.txt"))
        self.assertTrue(r(f"git:{sha}:symbol:src/v.txt:^-dash"))
        self.assertFalse(r(f"git:{sha}:grep:generated_only"))   # SKIP_DIRS
        self.assertTrue(r(f"git:{sha}:grep:generated_only in dist/gen.txt"))
        self.assertFalse(r("grep:version in src"))              # gone from tree
        self.assertFalse(r("git:0000000:file:src/v.txt"))       # unknown commit

    # -- scope grammar and failure reasons --------------------------------

    def test_scope_grammar(self):
        import anchors
        import reconcile
        root, _docs = self._root()
        write(f"{root}/notes/my dir/f.md", "logged in user\n")
        r = lambda a: reconcile.resolve_anchor(a, root)
        self.assertTrue(r('grep:logged in user in "notes/my dir/f.md"'))
        self.assertTrue(r(r"grep:logged in\ user"))
        self.assertFalse(r("grep:logged in user"))  # last " in user" = scope
        _k, parts, err = anchors.parse_anchor(r"grep:logged in\ user")
        self.assertIsNone(err)
        self.assertIsNone(parts["scope"])

    def test_drift_line_names_the_reason(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "reason")
        self._done(docs, "`grep:logged in user`")
        run("reindex.py", docs)
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 1)
        self.assertIn("path not found: 'user'", out)
        self.assertIn("write the space after 'in' as '\\ '", out)

    def test_check_mode(self):
        root, docs = self._root()
        self._dec(docs, "D-001", "x")
        rc, out, _ = run("reconcile.py", docs, "--root", root, "--check",
                         "`symbol:src/auth/refresh.ts:rotateRefreshToken`")
        self.assertEqual(rc, 0, out)
        self.assertIn("ok: symbol:", out)
        rc, out, _ = run("reconcile.py", docs, "--root", root,
                         "--check", "grep:nope_xyz in src",
                         "--check", "file:LICENSE")
        self.assertEqual(rc, 1)
        self.assertEqual(out.count("does not resolve"), 2)
        rc, _out, err = run("reconcile.py", docs, "--root", root,
                            "--check", "grep:a", "grep:b")
        self.assertEqual(rc, 2)
        self.assertIn("its own --check", err)

class TestBootstrap(unittest.TestCase):
    def test_fresh_feature_scope_bootstraps_project_root(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        feature = os.path.join(docs, "features", "billing")
        rc, out, _ = run("bootstrap.py", feature)
        self.assertEqual(rc, 0, out)
        for rel in ("CONVENTIONS-SPEC.md", "CONVENTIONS-EXAMPLES.md"):
            self.assertTrue(os.path.isfile(os.path.join(docs, rel)), rel)
        with open(os.path.join(docs, ".treenail-version"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), spec_version.SPEC_VERSION)
        for art in ("decisions", "risks", "tasks"):
            self.assertTrue(os.path.isfile(os.path.join(feature, art, "INDEX.md")))
        self.assertFalse(os.path.exists(os.path.join(feature, "CONVENTIONS-SPEC.md")))

    def test_idempotent_and_never_clobbers(self):
        tmp = tempfile.mkdtemp()
        docs = os.path.join(tmp, "docs")
        write(f"{docs}/decisions/INDEX.md", "D-001 | accepted | Keep me\n")
        write(f"{docs}/CONVENTIONS-SPEC.md", "locally edited\n")
        run("bootstrap.py", docs, "decisions")
        rc, out, _ = run("bootstrap.py", docs, "decisions")
        self.assertEqual(rc, 0)
        self.assertIn("already set up", out)
        with open(f"{docs}/decisions/INDEX.md", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "D-001 | accepted | Keep me\n")
        with open(f"{docs}/CONVENTIONS-SPEC.md", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "locally edited\n")

    def test_unknown_artifact_is_usage_error(self):
        rc, _, err = run("bootstrap.py", tempfile.mkdtemp(), "widgets")
        self.assertEqual(rc, 2)
        self.assertIn("unknown artifact", err)


class TestSettle(unittest.TestCase):
    """Settled decisions: accepted, implemented with verified Evidence, no
    open risk, and covered by a retrospective → out of the working set
    (decisions/archive/, Status still accepted); reversible on drift."""

    def _scope(self, boundary="2025-03-01", risk_disp=None):
        root = tempfile.mkdtemp()
        write(os.path.join(root, "src/auth/refresh.ts"),
              "export function rotateRefreshToken() { return 1; }\n")
        docs = os.path.join(root, "docs")
        write(f"{docs}/decisions/D-001.md", """
            ## D-001: Rotate refresh tokens
            - **Status**: accepted
            - **Date**: 2025-01-01
            - **Context**: x
            - **Decision**: y
            - **Rationale**: z
        """)
        write(f"{docs}/tasks/archive/T-001.md", """
            ## T-001: rotate
            - **Status**: done
            - **Size**: M
            - **Implements**: D-001
            - **Acceptance**: x.
            - **Evidence**:
              - `symbol:src/auth/refresh.ts:rotateRefreshToken`
            - **Date done**: 2025-02-01
        """)
        if boundary:
            write(f"{docs}/retrospectives/{boundary}.md", f"""
                ## Retrospective: {boundary}
                - **Cycle**: Q1
                - **Boundary-end**: {boundary}
                - **Date**: {boundary}
            """)
        if risk_disp:
            write(f"{docs}/risks/R-001.md", f"""
                ## R-001: Token replay
                - **Severity**: high
                - **Likelihood**: medium
                - **Disposition**: {risk_disp}
                - **Date**: 2025-01-02
                - **Description**: x.
                - **Disposition rationale**: y.
                - **Action**: Guard it. Tracked as T-001.
                - **Related decisions**: D-001
            """)
        run("reindex.py", docs)
        return root, docs

    def _cycle(self, root, docs, *extra):
        return run("archive_cycle.py", docs, "--root", root, *extra)

    def test_qualifying_decision_settles_and_stays_accepted(self):
        root, docs = self._scope()
        rc, out, _ = self._cycle(root, docs)
        self.assertEqual(rc, 0, out)
        self.assertIn("SETTLE  decisions/D-001", out)
        self.assertTrue(os.path.exists(f"{docs}/decisions/archive/D-001.md"))
        with open(f"{docs}/decisions/archive/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("D-001 | accepted | Rotate refresh tokens", fh.read())
        with open(f"{docs}/decisions/INDEX.md", encoding="utf-8") as fh:
            self.assertNotIn("D-001", fh.read())
        # reconcile summarizes it instead of listing it; audit stays clean;
        # compaction never touches it
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 0, out)
        self.assertIn("1 settled", out)
        self.assertIn("== SETTLED (still verified; not listed) ==", out)
        self.assertNotIn("D-001: implemented", out)
        rc, out, _ = run("audit.py", docs)
        self.assertEqual(rc, 0, out)
        rc, out, _ = run("compact-select.py", docs)
        self.assertNotIn("D-001", out)
        # idempotent: a second run moves nothing
        rc, out, _ = self._cycle(root, docs)
        self.assertIn("no records eligible to move", out)

    def test_waits_for_retrospective_boundary(self):
        root, docs = self._scope(boundary="2025-01-15")  # before Date done
        rc, out, _ = self._cycle(root, docs, "--dry-run")
        self.assertIn("skip  D-001  (settle awaiting retrospective boundary)", out)
        root, docs = self._scope(boundary=None)
        rc, out, _ = self._cycle(root, docs, "--dry-run")
        self.assertNotIn("SETTLE", out)

    def test_open_risk_blocks_settling_but_accept_does_not(self):
        root, docs = self._scope(risk_disp="mitigate")
        rc, out, _ = self._cycle(root, docs, "--dry-run")
        self.assertNotIn("SETTLE", out)
        root, docs = self._scope(risk_disp="accept")
        rc, out, _ = self._cycle(root, docs, "--dry-run")
        self.assertIn("SETTLE  decisions/D-001", out)

    def test_drift_unsettles(self):
        root, docs = self._scope()
        self._cycle(root, docs)
        self.assertTrue(os.path.exists(f"{docs}/decisions/archive/D-001.md"))
        os.remove(os.path.join(root, "src/auth/refresh.ts"))  # code ripped out
        rc, out, _ = run("reconcile.py", docs, "--root", root)
        self.assertEqual(rc, 1)  # drift
        self.assertIn("SETTLED DECISION REOPENED: D-001", out)
        rc, out, _ = self._cycle(root, docs)
        self.assertEqual(rc, 0, out)
        self.assertIn("UNSETTLE  decisions/D-001", out)
        self.assertTrue(os.path.exists(f"{docs}/decisions/D-001.md"))
        with open(f"{docs}/decisions/INDEX.md", encoding="utf-8") as fh:
            self.assertIn("D-001 | accepted", fh.read())

    def test_new_implementing_task_unsettles(self):
        root, docs = self._scope()
        self._cycle(root, docs)
        write(f"{docs}/tasks/T-002.md", """
            ## T-002: extend rotation to service tokens
            - **Status**: todo
            - **Size**: S
            - **Implements**: D-001
            - **Acceptance**: x.
        """)
        run("reindex.py", docs, "tasks")
        rc, out, _ = self._cycle(root, docs)
        self.assertIn("UNSETTLE  decisions/D-001  (no longer settled: in_progress)", out)


class TestWaves(unittest.TestCase):
    """Parallel-wave selection: dependency gating, conflict splitting by
    shared decision or overlapping footprint, unscoped tasks alone, --max."""

    def _task(self, docs, tid, implements, evidence="", status="todo",
              depends="", mitigates=""):
        extra = ""
        if depends:
            extra += f"\n- **Depends on**: {depends}"
        if mitigates:
            extra += f"\n- **Mitigates**: {mitigates}"
        if evidence:
            extra += f"\n- **Evidence**: {evidence}"
        write(f"{docs}/tasks/{tid}.md", f"""
## {tid}: task {tid}
- **Status**: {status}
- **Size**: S
- **Implements**: {implements}{extra}
- **Acceptance**: x.
""")

    def _docs(self):
        return os.path.join(tempfile.mkdtemp(), "docs")

    def _wave(self, out):
        block = out.split("WAVE (", 1)[1].split("\n\n", 1)[0]
        return re.findall(r"^  (T-\d+)", block, re.MULTILINE)

    def test_disjoint_tasks_share_a_wave(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001", "`grep:login in src/auth/`")
        self._task(docs, "T-002", "D-002", "`file:src/billing/invoice.ts`")
        self._task(docs, "T-003", "D-003", "`symbol:cli/main.js:run`")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._wave(out), ["T-001", "T-002", "T-003"])

    def test_overlapping_footprint_and_shared_decision_split(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001", "`grep:login in src/auth/`")
        self._task(docs, "T-002", "D-002", "`file:src/auth/session.ts`")
        self._task(docs, "T-003", "D-001", "`file:docs/guide.md`")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out), ["T-001"])
        self.assertIn("T-002  conflicts with T-001: overlapping footprint src/auth/session.ts", out)
        self.assertIn("T-003  conflicts with T-001: both implement D-001", out)

    def test_whole_tree_grep_conflicts_with_everything(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001", "`grep:featureFlag`")
        self._task(docs, "T-002", "D-002", "`file:src/a.ts`")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out), ["T-001"])
        self.assertIn("(whole tree)", out)

    def test_dependencies_gate_eligibility(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001", "`file:src/a.ts`")
        self._task(docs, "T-002", "D-002", "`file:src/b.ts`", depends="T-001")
        self._task(docs, "T-003", "D-003", "`file:src/c.ts`", status="done")
        self._task(docs, "T-004", "D-004", "`file:src/d.ts`", depends="T-003")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out), ["T-001", "T-004"])
        self.assertIn("T-002  waiting on T-001:todo", out)

    def test_unscoped_runs_alone_only_when_nothing_scoped_is_eligible(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001")  # no anchors
        self._task(docs, "T-002", "D-002", "`file:src/b.ts`")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out), ["T-002"])
        self.assertIn("T-001  unscoped", out)
        docs = self._docs()
        self._task(docs, "T-001", "D-001")
        self._task(docs, "T-002", "D-002")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out), ["T-001"])

    def test_max_caps_and_priority_orders_the_wave(self):
        docs = self._docs()
        write(f"{docs}/risks/R-001.md", """
            ## R-001: Breach
            - **Severity**: critical
            - **Likelihood**: high
            - **Disposition**: mitigate
            - **Description**: x.
        """)
        for n in range(1, 8):
            self._task(docs, f"T-00{n}", f"D-00{n}", f"`file:src/m{n}.ts`")
        self._task(docs, "T-009", "D-009", "`file:src/m9.ts`", mitigates="R-001")
        self._task(docs, "T-010", "D-010", "`file:src/m10.ts`", status="in_progress")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(self._wave(out),
                         ["T-010", "T-009", "T-001", "T-002", "T-003"])
        self.assertIn("wave is full (--max 5)", out)
        rc, out, _ = run("waves.py", docs, "--max", "2")
        self.assertEqual(self._wave(out), ["T-010", "T-009"])

    def test_only_restricts_and_nothing_eligible_exits_1(self):
        docs = self._docs()
        self._task(docs, "T-001", "D-001", "`file:src/a.ts`")
        self._task(docs, "T-002", "D-002", "`file:src/b.ts`")
        rc, out, _ = run("waves.py", docs, "--only", "T-002")
        self.assertEqual(self._wave(out), ["T-002"])
        self._task(docs, "T-001", "D-001", "`file:src/a.ts`", status="done")
        self._task(docs, "T-002", "D-002", "`file:src/b.ts`", status="done")
        rc, out, _ = run("waves.py", docs)
        self.assertEqual(rc, 1)
        rc, _, err = run("waves.py", docs, "--max", "0")
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
