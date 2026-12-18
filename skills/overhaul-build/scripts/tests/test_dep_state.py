"""PB4 (parallel-build-core section 3): stack.py is the one dep-state owner. `buildable` and `open_row` are pure over
plain records; drive's `deps_ok`/`to_stack` and verdict's `ready_slots` are adapters giving today's sets; skill_lint's
dep-walk check refuses a dep-list walk outside stack.py.

Every body of the rule was found with GREP over both repos (the harness's are H1's).
Usage: py -3 -m unittest tests.test_dep_state"""
from __future__ import annotations

import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import skill_lint  # noqa: E402
import stack  # noqa: E402
import verdict as vd  # noqa: E402
from stack import DepState as S, StackMode as M  # noqa: E402

GREP = r'git grep -nE "for d in .*(deps|blocking)|deps_ok|unmet_deps|_deps\("'
SKILLS = SCRIPTS.parents[1]
# DEP_ALLOW when PB4 landed: each walk that reads no dep state. Only shrinks.
TODAY = frozenset({
    ("fleet-train/scripts/harness.py", "for d in r['deps']"),
    ("fleet-train/scripts/harness.py", "(1 for d in rows[i]['deps'] if d in queued)"),
    ("fleet-train/scripts/task_loader.py", "(d in plan.gate_packets for d in fp.deps)"),
    ("fleet-train/scripts/task_loader.py", "(d for d in fp.deps if d not in done)"),
    ("overhaul-build/scripts/check_cycles.py", "for (dep, n) in mod['deps']"),
    ("overhaul-build/scripts/check_cycles.py", "{d for d, _ in v['deps'] if d in mods and d != m}"),
    ("overhaul-build/scripts/drive.py", "for d in f.blocking"),
    ("overhaul-build/scripts/drive.py", "[d for d in f.deps if d in self.deferred]"),
    ("overhaul-build/scripts/drive.py", "[d for d in f.deps if d not in self.fns]"),
    ("overhaul-build/scripts/plan_validate.py", "for d in m['deps']"),
    ("overhaul-build/scripts/plan_validate.py", "((e := entry_match.parse_entry(by_id[d]['entry'])).prefix in "
     "('cli', 'http') and (not e.implied) for d in row_deps(r) if d in by_id)"),  # N49 (3): row_deps(...) seen
    # the derived-value widening sees these two module-graph walks (Depends on: lists, no row's deps); no row hit
    ("overhaul-build/scripts/check_cycles.py", "for cyc in cycles(allowed)"),
    ("overhaul-build/scripts/plan_validate.py", "for cyc in find_cycles({k: v['deps'] or [] for k, v in mods.items()})"),
})
STATUSES = ("proven", "held", "landing", "planned", "building", "review", "deferred", None)  # None: no record


def drv(recs: dict, stacked: bool):
    """A fake Drive over `recs`: a record's proven or held is its row's FUNCTIONS cell (RS1), its stage planned."""
    cells = {i: r["status"] for i, r in recs.items() if r.get("status") in stack.LANDED}
    st = {"functions": {i: {**r, "status": "planned"} if i in cells else r for i, r in recs.items()}}
    d = SimpleNamespace(st=st, stack_mode=M.load(stacked), fns={i: SimpleNamespace(status=c, order=0) for i, c in cells.items()})
    d.stage = lambda fid: stack.stage_of(d.st["functions"].get(fid))
    d.state = lambda fid: d.fns[fid].status if getattr(d.fns.get(fid), "status", "") in stack.LANDED else d.stage(fid).value
    return d


class Pure(unittest.TestCase):
    def test_buildable_on_plain_records(self):
        self.assertTrue(stack.buildable({}, M.OFF))
        self.assertTrue(stack.buildable({"A": S.PROVEN, "B": S.PROVEN}, M.OFF))
        self.assertFalse(stack.buildable({"A": S.PROVEN, "B": S.REVIEWED}, M.OFF))
        self.assertTrue(stack.buildable({"A": S.PROVEN, "B": S.REVIEWED}, M.REVIEWED))
        self.assertFalse(stack.buildable({"A": S.REVIEWED, "B": S.PLANNED}, M.REVIEWED))
        self.assertEqual(stack.unproven_deps({"A": S.PROVEN, "B": S.HELD, "C": S.PLANNED}), ["B", "C"])
        self.assertEqual(stack.stacked_deps({"A": S.PROVEN, "B": S.REVIEWED, "C": S.HELD}, M.REVIEWED), ["B"])

    def test_a_held_dep_never_admits(self):
        for mode, other in itertools.product(M, S):
            self.assertFalse(stack.buildable({"A": S.HELD, "B": other}, mode), (mode, other))
        self.assertIs(stack.dep_state("held", True), S.HELD)  # held, even queued or landing, is never reviewed
        self.assertIs(stack.dep_state("proven", True), S.PROVEN)
        self.assertIs(stack.dep_state("deferred", False), S.PLANNED)  # deferred is a row's cell, never a dep state

    def test_open_row_offers_only_planned(self):
        self.assertEqual([c for c in ("planned", "held", "proven", "deferred", "building", "landing")
                          if stack.open_row(c)], ["planned"])

    def test_stacked_starts_loads_as_a_mode(self):
        self.assertEqual([M.load(v) for v in (True, False, None, "reviewed", "off")],
                         [M.REVIEWED, M.OFF, M.OFF, M.REVIEWED, M.OFF])
        for bad in ("stubs?", 1):
            with self.assertRaises(ValueError):
                M.load(bad)

    def test_stack_base_is_typed_on_disk(self):
        rec = {"stacked_on": {"F0": "old"}}
        on = [stack.StackBase("F1", S.REVIEWED, "abc"), stack.StackBase("F2", S.REVIEWED, "def")]
        stack.keep(rec, on)
        self.assertEqual(json.loads(json.dumps(rec)), {"stacked_on": {"F1": {"kind": "reviewed", "sha": "abc"},
                                                                     "F2": {"kind": "reviewed", "sha": "def"}}})
        self.assertEqual(stack.bases(json.loads(json.dumps(rec))), on)  # written, saved, read back: the same bases
        stack.keep(rec, [])
        self.assertEqual((rec, stack.bases(rec)), ({}, []))

    def test_bases_reads_the_old_shape(self):
        self.assertEqual(stack.bases({"stacked_on": {"F1": "abc"}}), [stack.StackBase("F1", S.REVIEWED, "abc")])

    def test_a_base_of_no_stackable_kind_is_refused(self):
        for kind in ("proven", "held", "planned", "stubs?"):
            with self.assertRaises(ValueError, msg=kind):
                stack.bases({"stacked_on": {"F1": {"kind": kind, "sha": "abc"}}})


class DriveAdapter(unittest.TestCase):
    """off and reviewed give today's startable sets: deps_ok against the old rule on every dep-status combination."""

    @staticmethod
    def old_rule(recs, deps, stacked, no_stack):
        proven = {i for i, r in recs.items() if r["status"] == "proven"}
        on = stacked and not no_stack
        return all(d in proven or (on and recs.get(d, {}).get("status") == "landing") for d in deps)

    def test_deps_ok_matches_today_on_every_combination(self):
        for a, b, stacked, no_stack in itertools.product(STATUSES, STATUSES, (False, True), (False, True)):
            recs = {"F9": {"status": "planned", "no_stack": no_stack}}
            recs.update({k: {"status": v} for k, v in (("F1", a), ("F2", b)) if v})
            f = SimpleNamespace(id="F9", blocking=["F1", "F2", "F1"])
            self.assertEqual(stack.deps_ok(drv(recs, stacked), f),
                             self.old_rule(recs, ["F1", "F2"], stacked, no_stack), (a, b, stacked, no_stack))

    def test_to_stack_lists_reviewed_deps_in_plan_order(self):
        recs = {"F1": {"status": "landing"}, "F2": {"status": "proven"}, "F3": {"status": "landing"},
                "F4": {"status": "held"}, "F9": {"status": "planned"}}
        d = drv(recs, True)
        d.fns.update(F1=SimpleNamespace(status="planned", order=2), F3=SimpleNamespace(status="planned", order=1))
        f = SimpleNamespace(id="F9", blocking=["F1", "F2", "F3", "F4"])
        self.assertEqual(stack.to_stack(d, f), ["F3", "F1"])
        self.assertEqual(stack.to_stack(drv(recs, False), f), [])
        self.assertTrue(stack.stackable(d, "F1"))
        self.assertFalse(stack.stackable(d, "F4"))


class VerdictAdapter(unittest.TestCase):
    def view(self, *rows):
        return [{"id": i, "status": s, "deps": deps, "files": f"src/{i}.py", "module": "m", "blocked_on": None}
                for i, s, deps in rows]

    def test_dep_clause_reads_stack(self):
        v = self.view(("F1", "held", "-"), ("F2", "planned", "F1"), ("F3", "landing", "-"), ("F4", "planned", "F3"),
                      ("F5", "proven", "-"), ("F6", "planned", "F5, F6"))
        self.assertEqual(vd.ready_slots(v, M.OFF, None), 1)  # F6 (its own id is no dep); F2's dep is held
        self.assertEqual(vd.ready_slots(v, M.REVIEWED, None), 2)  # and F4 stacks on reviewed F3

    def test_a_width_record_is_drive_s_count(self):
        v = self.view(("F1", "planned", "-"))
        self.assertEqual(vd.ready_slots(v, M.OFF, {"ready": 4, "free": 2}), 4)


class DepCellOwner(unittest.TestCase):
    """The deps cell's one reader and the plan's dep faults live in stack.py (N49 (3))."""

    def test_parse_deps_leaves_out_the_dash_and_the_rows_own_id(self):
        self.assertEqual(stack.parse_deps("F1, `F2`,F3", "F2"), ["F1", "F3"])
        self.assertEqual((stack.parse_deps("-"), stack.parse_deps(None)), ([], []))

    def test_well_formed_is_a_dash_or_comma_separated_ids(self):
        self.assertEqual([stack.well_formed(c) for c in ("-", "F1, F2", "`F1`", "", "F1 F2", "F1,,F2", "F1;F2")],
                         [True, True, True, False, False, False, False])

    def test_dep_faults_name_each_dep_once(self):
        phases = {"A": 1, "B": 3, "C": 1, "D": None}
        got = stack.dep_faults(["A", "B", "X", "C", "D"], phases, 2, lambda d: d == "C", False)
        self.assertEqual(got, [stack.DepFault("B", "later_phase"), stack.DepFault("X", "unknown"),
                               stack.DepFault("C", "deferred")])
        self.assertEqual(stack.dep_faults(["C"], phases, 2, lambda d: True, True), [])

    def test_chain_depth_counts_levels_and_a_cycle_once(self):
        self.assertEqual(stack.chain_depth({"a": [], "b": ["a"], "c": ["b"], "d": ["zz"]}), 3)
        self.assertEqual(stack.chain_depth({"a": ["b"], "b": ["a"]}), 2)


class DepWalkCheck(unittest.TestCase):
    PLANTED = {
        "plain.py": "def f(row):\n    for d in row.deps:\n        print(d)\n",
        "call.py": ("def f(rows, proven):\n"
                    "    return [r for r in rows if any(d not in proven for d in _deps(r.get('deps')))]\n"),
        "key.py": "def f(rows, proven):\n    return sum(1 for r in rows if any(d not in proven for d in r['deps']))\n",
        "pred.py": "def f(row, is_proven):\n    return all(is_proven(d) for d in row.blocking)\n",
        "map.py": "def f(row, built):\n    return all(map(built.__contains__, row.needs))\n",
        "modules.py": "def f(arch, m, module_deps):\n    return [d for d in module_deps(arch, m)]\n",
        # N49 (3): a row_deps(...) call, a dep list held in a local (bound, wrapped, rebound, closed over) and walked
        "rowdeps.py": "def f(r):\n    for d in row_deps(r):\n        print(d)\n",
        "local.py": "def f(row, proven):\n    ds = row.deps\n    for d in ds:\n        print(d in proven)\n",
        "localcall.py": "def f(r, ok):\n    ds = row_deps(r)\n    return all(ok(d) for d in ds)\n",
        "wrapped.py": "def f(row, ok):\n    return [d for d in sorted(row.blocking) if ok(d)]\n",
        "rebound.py": ("def f(row, ok):\n    if (ds := list(row.deps)):\n        mine = ds\n"
                       "        return any(ok(d) for d in mine)\n"),
        "closure.py": ("def f(row, ok):\n    ds = row.deps\n\n    def g():\n"
                       "        return all(map(ok, ds))\n    return g\n"),
        # N49 (3), the hole left: a list DERIVED from a deps field through any call chain, then walked
        "derived_split.py": ("def f(r):\n    cell = bare(r['deps'])\n    deps = [bare(d) for d in cell.split(',')]\n"
                             "    for d in deps:\n        print(d)\n"),
        "derived_chain.py": "def f(r, ok):\n    return all(ok(d) for d in clean(r['deps']).strip().split(','))\n",
        "derived_comp.py": ("def f(r, ok):\n    ds = [x.strip() for x in r.deps.split(',')]\n"
                            "    return any(ok(d) for d in ds)\n"),
        "derived_call.py": "def f(r):\n    ds = parse(r['deps'])\n    return [d for d in ds if d]\n",
        "get_default.py": "def f(info, ok):\n    return all(ok(d) for d in info.get('deps', ()))\n",
        "get_local.py": "def f(info):\n    ds = info.get('deps', ())\n    return [d for d in ds]\n",
        "derived_tuple.py": "def f(r):\n    ds = tuple(x for x in r.needs.split())\n    for d in ds:\n        print(d)\n",
        # no dep list: review NOs in a local named `blocking`, and a dep list's local in another function's scope
        "nos.py": ("def f(nos):\n    blocking = [n for n in nos if n.get('severe')]\n"
                   "    return [n for n in blocking if n]\n"),
        "count.py": "def f(row):\n    n = len(row.deps)\n    return [i for i in range(n)]\n",
        "scope.py": "def f(row):\n    ds = row.deps\n    return len(ds)\n\n\ndef g(ds):\n    return [d for d in ds]\n",
    }
    REFUSED = ("plain.py", "call.py", "key.py", "pred.py", "map.py", "rowdeps.py", "local.py", "localcall.py",
               "wrapped.py", "rebound.py", "closure.py", "derived_split.py", "derived_chain.py", "derived_comp.py",
               "derived_call.py", "derived_tuple.py", "get_default.py", "get_local.py")

    def tree(self, d: str) -> Path:
        root = Path(d)
        for name, text in self.PLANTED.items():
            (root / "x" / name).parent.mkdir(parents=True, exist_ok=True)
            (root / "x" / name).write_text(text, encoding="utf-8")
        own = root / skill_lint.DEP_OWNER
        own.parent.mkdir(parents=True)
        own.write_text(self.PLANTED["plain.py"], encoding="utf-8")
        return root

    def test_planted_copies_are_refused_and_the_owner_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            got = {f.path for f in skill_lint.dep_walks(self.tree(d), {}) if f.kind == "dep-walk"}
        self.assertEqual(got, {f"x/{n}" for n in self.REFUSED})

    def test_an_entry_absorbs_one_walk_and_a_stale_one_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = self.tree(d)
            (root / "x" / "plain.py").write_text(self.PLANTED["plain.py"] * 2, encoding="utf-8")
            allow = {("x/plain.py", "for d in row.deps"): "test", ("x/gone.py", "for d in f.deps"): "test"}
            got = [(f.path, f.kind) for f in skill_lint.dep_walks(root, allow) if f.path in ("x/plain.py", "x/gone.py")]
        self.assertEqual(sorted(got), [("x/gone.py", "stale-allow"), ("x/plain.py", "dep-walk")])

    def test_this_checkout_walks_dep_lists_only_in_stack_py(self):
        self.assertLessEqual(set(skill_lint.DEP_ALLOW), TODAY, "the allow-list only shrinks")
        self.assertTrue(all(skill_lint.DEP_ALLOW.values()), "each entry says why it reads no dep state")
        self.assertEqual([str(f) for f in skill_lint.dep_walks(SKILLS)], [])

    def test_the_grep_finds_no_dep_rule_body_outside_stack_py(self):
        out = subprocess.run(GREP + ' -- skills ":!*/test_dep_state.py"', shell=True, cwd=SKILLS.parent,
                             capture_output=True, text=True, encoding="utf-8").stdout.splitlines()
        rule = [ln for ln in out if "deps_ok" in ln or "unmet_deps" in ln]
        code = [ln for ln in rule if "/tests/" not in ln.split(":")[0]]
        self.assertEqual({ln.split(":")[0] for ln in code},
                         {"skills/overhaul-build/scripts/stack.py", "skills/overhaul-build/scripts/drive.py"}, rule)
        self.assertTrue(all("stack.deps_ok(" in ln for ln in rule if ln not in code or "drive.py" in ln), rule)


if __name__ == "__main__":
    unittest.main()
