#!/usr/bin/env python3
"""reconcile.py — compute the implementation view per decision and resolve
Evidence anchors against the working tree (deterministic, read-only).

This is the mechanical half of the `reconcile-status` skill. The view
derivation (mapping each accepted decision to implemented / partial /
in_progress / not_started / reversed / uncovered from current task
statuses) and the Evidence-anchor resolution (does the code a `done` task
points at actually exist in the tree?) are PURELY mechanical, and
plan↔code drift is the highest-signal output the pipeline produces — so,
exactly like `audit.py` for structural invariants, it belongs in a script
rather than in LLM prose, where a model could "believe" an anchor resolves
without running the search and where two runs could disagree.

The skill keeps the judgment layer on top: what to DO about an anomaly,
and the quality smells in `reconcile_smells.py`. This script writes
nothing — implementation status is never stored, it is derived on read.

Anchors are resolved by one built-in engine (see `Resolver`) — no external
search tool — so the answer never depends on what is installed.

Usage:
    reconcile.py <scope-dir> [--root <repo-root>]
    reconcile.py <scope-dir> --check '<anchor>' [--check '<anchor>' ...]
                 [--root <repo-root>]

  <scope-dir>  docs root for the scope, e.g. `docs` or
               `docs/features/<feature>`.
  --root       repo root that Evidence paths are relative to (default: the
               current directory, which is where the skills are run from).
  --check      resolve the given anchor(s) exactly as reconcile will, and
               print why any fails — run before writing Evidence.

Exit codes:
  0  computed cleanly (no implementation drift) / every --check resolves
  1  implementation drift — a `done` task's Evidence anchor no longer
     resolves in the tree (the decision is marked implemented but the code
     says otherwise). CI-gateable. / some --check anchor does not resolve
  2  usage error
"""

import os
import re
import subprocess
import sys

import anchors
import reindex  # same dir; reuses parse_record / record_files / PREFIX / ids_in

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__",
             "dist", "build", ".mypy_cache", ".pytest_cache"}

# Planning records are where anchors are *authored*, so they can never be
# the evidence for one: an unscoped `grep:foo` (or a `test:` id searched
# across the tree) would otherwise find "foo" in the very Evidence line
# that declares it, and could never drift. Every search below drops
# matches inside the record directories of the project scope and of every
# feature scope — unless the anchor itself is scoped into them, which is a
# deliberate claim about a record and is honoured.
RECORD_DIRS = ("decisions", "risks", "tasks", "retrospectives")


# --------------------------------------------------------------------------
# record loading
# --------------------------------------------------------------------------

def load(scope, artifact):
    """id -> (title, fields, is_active), unioning active + archive. The
    archive union is not optional: `done` tasks are reaped continuously, so
    omitting it would make every shipped decision look uncovered."""
    prefix = reindex.PREFIX[artifact]
    base = os.path.join(scope, artifact)
    out = {}
    for active, d in ((True, base), (False, os.path.join(base, "archive"))):
        for path in reindex.record_files(d, prefix):
            rid, title, fields = reindex.parse_record(path)
            if rid:
                out[rid] = (title, fields, active)
    return out


# --------------------------------------------------------------------------
# implementation view (mirrors the reconcile-status SKILL rule exactly)
# --------------------------------------------------------------------------

def view_for(impl):
    """impl: list of (task_id, status). Returns (view, why)."""
    if not impl:
        return "uncovered", "no implementing tasks"
    dropped = [t for t in impl if t[1] == "dropped"]
    live = [t for t in impl if t[1] != "dropped"]
    if not live:
        return "reversed", "all implementing tasks dropped"
    statuses = {s for _, s in live}
    if statuses == {"done"}:
        if dropped:
            return "partial", "live tasks all done; some coverage dropped"
        return "implemented", "all implementing tasks done"
    if statuses == {"todo"}:
        return "not_started", "all live tasks todo"
    return "in_progress", "work underway"


# --------------------------------------------------------------------------
# Evidence anchor resolution
# --------------------------------------------------------------------------

def extract_anchors(ev):
    return anchors.extract_anchor_texts(ev)


# One engine, one set of rules. Every check — the working tree, a git-pinned
# commit, and `--check` before an anchor is written — selects files the
# same way and matches with the same Python `re`, so an anchor resolves
# identically on every machine (no optional external search tool with its
# own ignore rules and regex dialect).
#
# Which files a search sees:
#   * a single file the anchor names is always searched, wherever it lives;
#   * otherwise the search starts at the named directory, at the literal
#     prefix of a glob, or at the root, and every file below that point is
#     a candidate EXCEPT: files under a SKIP_DIRS directory found below the
#     start point; in the working tree of a git checkout, files git ignores;
#     and planning records (RECORD_DIRS, see `record_exclusion`);
#   * a binary file (NUL in its first 8000 bytes, git's rule) never matches.
# Globs: `*` and `?` stay within one path segment, `**` crosses segments.
# Matching is line by line, like grep.

BINARY_SNIFF = 8000


def _norm(path):
    """Root-relative, forward-slash, no leading './' — the one path shape
    every comparison below uses."""
    p = path.replace(os.sep, "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def record_exclusion(scope, root):
    """Compiled regex matching root-relative paths inside planning record
    directories, derived from the scope being reconciled. A feature scope
    (`<docs>/features/<f>`) excludes the whole docs tree it belongs to, so a
    project record cannot witness a feature anchor or vice versa. None if
    the scope is not under `root`."""
    try:
        rel = _norm(os.path.relpath(os.path.abspath(scope),
                                    os.path.abspath(root)))
    except ValueError:
        return None   # Windows: scope and root on different drives
    if rel == ".." or rel.startswith("../"):
        return None
    parts = [] if rel in ("", ".") else rel.split("/")
    if len(parts) >= 2 and parts[-2] == "features":
        parts = parts[:-2]
    prefix = re.escape("/".join(parts)) + "/" if parts else ""
    dirs = "|".join(RECORD_DIRS)
    return re.compile(rf"^{prefix}(?:features/[^/]+/)?(?:{dirs})/")


def _filter_for(scope, exclude):
    """The exclusion to apply for this anchor: none when the anchor is
    deliberately scoped into a record directory."""
    if exclude is None:
        return None
    if scope and exclude.match(_norm(scope).rstrip("/") + "/"):
        return None
    return exclude


def _is_glob(s):
    return any(c in s for c in "*?[")


def glob_regex(glob):
    """Translate a path glob to an anchored regex: `**/` = zero or more
    directories, `**` = anything, `*` / `?` = within one segment,
    `[...]` = a character class (`[!...]` negates)."""
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if glob.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        c = glob[i]
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[" and glob.find("]", i + 2) != -1:
            j = glob.find("]", i + 2)
            body = glob[i + 1:j]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body.replace("\\", "\\\\") + "]")
            i = j + 1
            continue
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def _glob_base(glob):
    """The literal directory prefix of a glob — where its search starts."""
    base = []
    for seg in glob.split("/")[:-1]:
        if _is_glob(seg):
            break
        base.append(seg)
    return "/".join(base)


def _matches(rx, data):
    """True if any line of `data` (bytes) matches; binary never matches."""
    if b"\0" in data[:BINARY_SNIFF]:
        return False
    text = data.decode("utf-8", errors="replace")
    return any(rx.search(line.rstrip("\r")) for line in text.split("\n"))


class Resolver:
    """Resolves Evidence anchors under the rules above. Holds per-run caches
    (file listings, pinned commits) so repeated unscoped searches are cheap.
    `exclude` is the record exclusion from `record_exclusion`."""

    def __init__(self, root, exclude=None):
        self.root = root
        self.exclude = exclude
        self._tree_cache = {}
        self._commit_cache = {}

    # -- git plumbing -------------------------------------------------------

    def _git(self, *args, input=None):
        try:
            r = subprocess.run(["git", "--literal-pathspecs", *args],
                               cwd=self.root, input=input,
                               stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
        except (FileNotFoundError, OSError):
            return None
        return r.stdout if r.returncode == 0 else None

    # -- file sources -------------------------------------------------------

    def _tree_listing(self, base):
        """Root-relative files under `base` in the working tree: git's view
        (tracked + untracked-not-ignored) in a git checkout, else a walk."""
        if base in self._tree_cache:
            return self._tree_cache[base]
        out = self._git("ls-files", "-z", "--cached", "--others",
                        "--exclude-standard", *(["--", base] if base else []))
        if out is not None:
            paths = sorted({p for p in out.decode("utf-8", "replace").split("\0")
                            if p and os.path.isfile(os.path.join(self.root, p))})
        else:
            paths = []
            start = os.path.join(self.root, base) if base else self.root
            for dirpath, dirnames, filenames in os.walk(start):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for name in filenames:
                    paths.append(_norm(os.path.relpath(
                        os.path.join(dirpath, name), self.root)))
            paths.sort()
        self._tree_cache[base] = paths
        return paths

    def _commit(self, sha):
        """(listing, reader) for a commit, or None if it does not exist."""
        if sha in self._commit_cache:
            return self._commit_cache[sha]
        result = None
        if self._git("rev-parse", "--verify", "--quiet",
                     f"{sha}^{{commit}}") is not None:
            out = self._git("ls-tree", "-r", "-z", "--name-only", sha)
            if out is not None:
                listing = [p for p in out.decode("utf-8", "replace").split("\0")
                           if p]
                result = (listing, set(listing))
        self._commit_cache[sha] = result
        return result

    def _read_blobs(self, sha, paths):
        """Yield (path, bytes) for each path at `sha` through one
        `git cat-file --batch` process."""
        if not paths:
            return
        try:
            p = subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.root,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
        except (FileNotFoundError, OSError):
            return
        try:
            for path in paths:
                p.stdin.write(f"{sha}:{path}\n".encode("utf-8"))
                p.stdin.flush()
                header = p.stdout.readline().split()
                if len(header) != 3:
                    continue           # "<obj> missing"
                size = int(header[2])
                data = p.stdout.read(size)
                p.stdout.read(1)       # trailing newline
                if header[1] == b"blob":
                    yield path, data
        finally:
            p.stdin.close()
            p.stdout.close()
            p.wait()

    # -- candidate selection (shared by tree and commit) --------------------

    def _candidates(self, scope, listing, is_file):
        """Root-relative candidate files for `scope`, or (None, reason)."""
        s = _norm(scope).rstrip("/") if scope else ""
        exclude = _filter_for(s, self.exclude)
        if s and not _is_glob(s) and is_file(s):
            return ([] if exclude and exclude.match(s) else [s]), None
        if s and _is_glob(s):
            base, grx = _glob_base(s), glob_regex(s)
        else:
            base, grx = s, None
        prefix = base + "/" if base else ""
        out = []
        for p in listing(base):
            if prefix and not p.startswith(prefix):
                continue
            if any(d in SKIP_DIRS for d in p[len(prefix):].split("/")[:-1]):
                continue
            if exclude and exclude.match(p):
                continue
            if grx and not grx.match(p):
                continue
            out.append(p)
        if s and not out:
            if grx:
                return None, f"no file matches glob {s!r}"
            if not any(p.startswith(prefix) for p in listing(base)):
                hint = ""
                if "/" not in s and "." not in s:
                    hint = (f"; if ' in {s}' is part of the searched text, "
                            f"write the space after 'in' as '\\ '")
                return None, f"path not found: {s!r}{hint}"
        return out, None

    # -- searches -----------------------------------------------------------

    def _search_tree(self, rx, scope):
        files, why = self._candidates(
            scope, self._tree_listing,
            lambda s: os.path.isfile(os.path.join(self.root, s)))
        if files is None:
            return False, why
        for rel in files:
            try:
                with open(os.path.join(self.root, rel), "rb") as fh:
                    if _matches(rx, fh.read()):
                        return True, None
            except OSError:
                continue
        return False, "pattern not found"

    def _search_commit(self, sha, rx, scope):
        commit = self._commit(sha)
        if commit is None:
            return False, f"commit {sha} not found (or git unavailable)"
        listing, members = commit
        files, why = self._candidates(scope, lambda _b: listing,
                                      lambda s: s in members)
        if files is None:
            return False, f"{why} at {sha}"
        for _path, data in self._read_blobs(sha, files):
            if _matches(rx, data):
                return True, None
        return False, f"pattern not found at {sha}"

    def resolve(self, anchor):
        """(resolved, reason). `reason` says why an anchor failed."""
        kind, parts, err = anchors.parse_anchor(anchor)
        if err:
            return False, f"malformed: {err}"
        sha = None
        if kind == "git":
            sha, kind, parts = parts["sha"], parts["kind"], parts["parts"]
            if self._commit(sha) is None:
                return False, f"commit {sha} not found (or git unavailable)"

        def search(pattern, scope):
            rx = re.compile(pattern)   # validated by parse_anchor
            if sha:
                return self._search_commit(sha, rx, scope)
            return self._search_tree(rx, scope)

        def exists(path):
            p = _norm(path).rstrip("/")
            if sha:
                listing, members = self._commit(sha)
                return p in members or any(m.startswith(p + "/")
                                           for m in listing)
            return os.path.exists(os.path.join(self.root, p))

        if kind == "file":
            return (True, None) if exists(parts["path"]) else \
                (False, f"path not found: {parts['path']!r}")
        if kind == "grep":
            return search(parts["pattern"], parts.get("scope"))
        if kind == "symbol":
            if not exists(parts["path"]):
                return False, f"path not found: {parts['path']!r}"
            return search(parts["pattern"], parts["path"])
        if kind == "test":
            t = parts["target"]
            if exists(t):
                return True, None
            ok, _why = search(re.escape(t), None)
            return (True, None) if ok else \
                (False, f"no test file or test id {t!r} found")
        return False, "unknown anchor kind"


def resolve_anchor(anchor, root, exclude=None):
    """True if the anchor's target is present (presence, not passing).
    `git:` pins resolve against their named commit, not the working tree."""
    return Resolver(root, exclude).resolve(anchor)[0]


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# derivation (shared with archive_cycle.py's settle/unsettle pass)
# --------------------------------------------------------------------------

# Dispositions that mean a risk is still an open concern about a decision.
# `accept` is a closed concern: the residual was judged acceptable.
OPEN_RISK = {"pending", "fix", "mitigate", "defer"}


def derive(scope, root):
    """Load the scope and derive everything the view needs. Returns
    (decs, risks, tasks, drift, no_anchor, views) where views maps every
    accepted decision — active AND settled (archived while accepted) — to
    (view, why, impl, promoted, active)."""
    decs = load(scope, "decisions")
    risks = load(scope, "risks")
    tasks = load(scope, "tasks")

    by_impl = {}
    for tid, (_t, fields, _a) in tasks.items():
        status = fields.get("Status", "").strip()
        for did in reindex.ids_in(fields.get("Implements", ""), "D"):
            by_impl.setdefault(did, []).append((tid, status))

    # resolve every done task's anchors once (dedup), record failures
    drift = {}         # tid -> [failed anchors]
    no_anchor = set()  # done tasks with no Evidence anchor at all
    resolver = Resolver(root, record_exclusion(scope, root))
    for tid, (_t, fields, _a) in tasks.items():
        if fields.get("Status", "").strip() != "done":
            continue
        found = extract_anchors(fields.get("Evidence", ""))
        if not found:
            no_anchor.add(tid)
            continue
        failed = []
        for a in found:
            ok, why = resolver.resolve(a)
            if not ok:
                failed.append(f"{a} [{why}]")
        if failed:
            drift[tid] = failed

    views = {}
    for did, (title, fields, active) in decs.items():
        if fields.get("Status", "").strip() != "accepted":
            continue
        impl = by_impl.get(did, [])
        view, why = view_for(impl)
        promoted = fields.get("Promoted from", "").strip() != ""
        views[did] = (view, why, impl, promoted, active)
    return decs, risks, tasks, drift, no_anchor, views


def verification(impl, drift, no_anchor):
    """'verified' | 'drift' | 'no anchor' | None for a decision's tasks."""
    done = [t for t, s in impl if s == "done"]
    if not done:
        return None
    if any(t in drift for t in done):
        return "drift"
    if any(t in no_anchor for t in done):
        return "no anchor"
    return "verified"


def settle_check(did, views, risks, tasks, drift, no_anchor):
    """Is an accepted decision *settled* — out of the working set? Returns
    (True, last_done_date) or (False, reason). Settled means: implemented
    (or partial), every contributing done task's anchors verified, and no
    open risk about it in the active set. The retrospective-boundary gate
    on settling is archive_cycle's (it does not apply to staying settled)."""
    view, _why, impl, _promoted, _active = views[did]
    if view not in ("implemented", "partial"):
        return False, view
    ver = verification(impl, drift, no_anchor)
    if ver != "verified":
        return False, f"unverified: {ver or 'no done task'}"
    open_risks = sorted(
        rid for rid, (_t, f, active) in risks.items()
        if active and f.get("Disposition", "").strip() in OPEN_RISK
        and did in reindex.ids_in(f.get("Related decisions", ""), "D"))
    if open_risks:
        return False, f"open risk(s) {','.join(open_risks)}"
    dates = [tasks[t][1].get("Date done", "").strip()
             for t, s in impl if s == "done" and t in tasks]
    return True, max(dates) if all(dates) else None


def check_anchors(scope, root, checks):
    """`--check` mode: resolve each anchor exactly as derive() would."""
    resolver = Resolver(root, record_exclusion(scope, root))
    bad = 0
    for a in checks:
        for text in anchors.extract_anchor_texts(a) or [a]:
            ok, why = resolver.resolve(text)
            if ok:
                print(f"ok: {text}")
            else:
                bad += 1
                print(f"does not resolve: {text} [{why}]")
    return 1 if bad else 0


def main(argv):
    args, checks, root = [], [], "."
    rest = iter(argv[1:])
    for a in rest:
        if a in ("--root", "--check"):
            value = next(rest, None)
            if value is None:
                print(f"reconcile.py: {a} needs a value", file=sys.stderr)
                return 2
            if a == "--root":
                root = value
            else:
                checks.append(value)
        elif not a.startswith("--"):
            args.append(a)
    if len(args) != 1:
        if len(args) > 1:
            print(f"reconcile.py: unexpected argument(s) {args[1:]} — "
                  f"pass each anchor as its own --check", file=sys.stderr)
        print("usage: reconcile.py <scope-dir> [--root <repo-root>] "
              "[--check '<anchor>' ...]", file=sys.stderr)
        return 2
    scope = os.path.expanduser(args[0])
    if not os.path.isdir(scope):
        print(f"reconcile.py: no such scope dir: {scope}", file=sys.stderr)
        return 2
    if checks:
        return check_anchors(scope, root, checks)

    decs, risks, tasks, drift, no_anchor, views = derive(scope, root)

    # A settled decision that still passes settle_check is reported as one
    # ID in a summary line — it is out of the working set, and listing it
    # in full every run is exactly the O(history) cost settling removes.
    # One that no longer passes is reported in full, like an active one.
    quiet_settled = []
    reopened = {}
    for did, (_v, _w, _i, _p, active) in views.items():
        if active:
            continue
        ok, why = settle_check(did, views, risks, tasks, drift, no_anchor)
        if ok:
            quiet_settled.append(did)
        else:
            reopened[did] = why

    # ---- report -----------------------------------------------------------
    n_settled = sum(1 for v in views.values() if not v[4])
    print(f"reconcile {scope}: {len(views)} accepted decision(s) "
          f"({len(views) - n_settled} active, {n_settled} settled)\n")

    order = ["implemented", "partial", "in_progress", "not_started",
             "reversed", "uncovered"]
    by_view = {}
    for did, (view, why, impl, promoted, _active) in views.items():
        if did in quiet_settled:
            continue
        by_view.setdefault(view, []).append((did, why, impl, promoted))

    for view in order:
        rows = by_view.get(view)
        if not rows:
            continue
        print(f"== {view.upper()} ==")
        for did, why, impl, promoted in sorted(rows):
            tag = ""
            if view in ("implemented", "partial"):
                tag = {"drift": "  [UNVERIFIED: drift]",
                       "no anchor": "  (unverified: no anchor)",
                       "verified": "  (verified)",
                       None: ""}[verification(impl, drift, no_anchor)]
            if did in reopened:
                tag += "  [SETTLED — reopens on next archive-cycle]"
            tlist = ",".join(f"{t}:{s}" for t, s in sorted(impl)) or "—"
            promo = "  [promoted-from; project tasks accrue over time]" if (
                promoted and view == "uncovered") else ""
            print(f"  {decs[did][0]}")
            print(f"    {did}: {view}{tag} — {why} [{tlist}]{promo}")
        print()
    if quiet_settled:
        print(f"== SETTLED (still verified; not listed) ==\n  "
              f"{len(quiet_settled)}: {', '.join(sorted(quiet_settled))}\n")

    # ---- anomalies --------------------------------------------------------
    anomalies = []

    for d in sorted(reopened):
        anomalies.append(
            f"SETTLED DECISION REOPENED: {d} is settled but no longer qualifies "
            f"({reopened[d]}) — archive-cycle will move it back to the active set.")

    if drift:
        for tid in sorted(drift):
            impl_ds = reindex.ids_in(tasks[tid][1].get("Implements", ""), "D")
            anomalies.append(
                f"IMPLEMENTATION DRIFT: {tid} (implements {','.join(impl_ds) or '—'}) "
                f"done but anchor(s) do not resolve: {', '.join(drift[tid])}. "
                f"Re-open the task or update its Evidence if the code moved.")

    reversed_ds = [d for d, (v, *_) in views.items() if v == "reversed"]
    for d in sorted(reversed_ds):
        anomalies.append(
            f"SILENT REVERSAL: {d} is accepted but every implementing task is "
            f"dropped — it likely wants superseded/deprecated (via /challenge-me).")

    uncovered = [d for d, (v, _w, _i, promo, _a) in views.items()
                 if v == "uncovered" and not promo]
    for d in sorted(uncovered):
        anomalies.append(
            f"UNCOVERED: {d} is accepted with zero implementing tasks — already "
            f"built? environmental? planning gap?")

    orphans = []
    for tid, (_t, fields, _a) in sorted(tasks.items()):
        impl = reindex.ids_in(fields.get("Implements", ""), "D")
        mit = reindex.ids_in(fields.get("Mitigates", ""), "R")
        if not impl and not mit:
            orphans.append(tid)
    for tid in orphans:
        anomalies.append(
            f"ORPHAN TASK: {tid} has neither Implements nor Mitigates.")

    # mitigation coverage: a mitigate risk whose tasks are all dropped/missing
    for rid, (title, fields, active) in sorted(risks.items()):
        if not active or fields.get("Disposition", "").strip() != "mitigate":
            continue
        tids = reindex.ids_in(fields.get("Action", ""), "T")
        if not tids:
            continue
        present = [t for t in tids if t in tasks]
        if present and all(tasks[t][1].get("Status", "").strip() == "dropped"
                           for t in present):
            anomalies.append(
                f"MITIGATION NOTIONAL: {rid} is mitigate but all its tasks "
                f"({','.join(tids)}) are dropped — no longer mitigated in practice.")

    if anomalies:
        print("== ANOMALIES (surface to the owner; this script fixes nothing) ==")
        for a in anomalies:
            print(f"  {a}")
    else:
        print("== ANOMALIES ==\n  none")

    print("\nNote: structural validity is audit.py's; quality smells "
          "(un-red-teamed decision, thin defer, mitigation complete) are "
          "reconcile_smells.py's. This script stores nothing.")
    return 1 if drift else 0


if __name__ == "__main__":
    # Report output is machine-parsed, so emit deterministic UTF-8
    # regardless of console code page — Windows cp1252 or a POSIX C
    # locale must never crash on report typography (—, ≤, →) (R-010).
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8", errors="replace")
    from skill_version import check_skill_version
    from spec_version import check_spec_version, scope_from_argv
    argv = check_skill_version(sys.argv)
    check_spec_version(scope_from_argv(argv))
    sys.exit(main(argv))
