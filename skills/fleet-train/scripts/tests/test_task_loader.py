"""task_loader.py: fix by class, footprint leases, released claims of landed work, the gate packet first.

Usage: py -3 tests/test_task_loader.py"""
from __future__ import annotations

import subprocess, sys, tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import task_loader as tl  # noqa: E402


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


PLAN = """
| class | problem | gates |
|---|---|---|
| K1 | untyped stored data | stored_untyped |
| K2 | raw parameter reads | raw_params |

| area | group |
|---|---|
| alpha | G1 |
| beta | G1 |
| gamma | G2 |

| id | areas | deps | class | gate | replaces |
|---|---|---|---|---|---|
| P1 | core | - | gate | shrink-only counters stored_untyped, raw_params | - |
| P2 | alpha | P1 | K1 | stored_untyped | OLD9 |
| P3 | beta | P1 | K1 | stored_untyped | - |
| P4 | gamma | P1 | K1 | stored_untyped | - |
| P5 | gamma | P1 | K2 | raw_params | - |
| P6 | alpha | - | one-off | tests/regress_x | - |
| P7 | gamma | - | one-off | - | - |
| P8 | delta | - |  | - | - |
| P9 | delta | - | K2 | raw_params | - |
"""
plan = tl.read_plan(PLAN)
none_on_main = lambda g: False  # noqa: E731
check("reads three tables", (len(plan.classes), len(plan.groups), len(plan.packets)) == (2, 3, 9),
      (plan.classes, plan.groups))
check("deps and absorbs parsed", plan.packets[1].deps == ("P1",) and plan.packets[1].absorbs == ("OLD9",))
bad = tl.class_problems(plan, [p.task for p in plan.packets], none_on_main)
check("no class cell is refused", "no class" in bad.get("P8", ""), bad)
check("one-off without its check is refused", "one-off" in bad.get("P7", ""), bad)
check("one-off naming its check passes", "P6" not in bad, bad)
check("same class on one group: the later is held", "duplicate class K1 in G1 with P2" in bad.get("P3", ""), bad)
check("same class on another group is free", "P4" not in bad, bad)
check("a gate not on main and no gate dep is refused", "not on main" in bad.get("P9", ""), bad)
check("a gate delivered by the gate packet passes", "P5" not in bad, bad)
check("the gate on main passes without the dep", "P9" not in tl.class_problems(plan, ["P9"], lambda g: True))

first = tl.listing(plan, set(), set(), set(), set(), none_on_main)
check("the gate packet lists first and alone (sweeps wait for it)", first.listed[:1] == ["P1"] and
      all("waits for P1" in first.held.get(t, "") for t in ("P2", "P4", "P5")), first)
after = tl.listing(plan, set(), set(), {"P1"}, set(), none_on_main)
check("after the gate: disjoint sweeps list, overlapping ones hold",
      "P2" in after.listed and "P4" in after.listed and "overlaps P4" in after.held.get("P5", ""), after)
check("a one-off overlapping a listed sweep holds", "overlaps P2" in after.held.get("P6", ""), after)
check("a refused packet never lists", "P8" not in after.listed and "P8" in after.held, after)
check("no areas: reported unknown", tl.listing(tl.read_plan(PLAN.replace("| P6 | alpha", "| P6 | -")),
                                                set(), set(), {"P1"}, set(), none_on_main).unknown == ["P6"])

flying = tl.listing(plan, {"P4"}, set(), {"P1"}, set(), none_on_main)
check("a claimed packet stays listed and leases its areas",
      "P4" in flying.listed and "overlaps P4" in flying.held.get("P5", ""), flying)
landed = tl.listing(plan, {"P1", "P4"}, set(), {"P1", "P4"}, set(), none_on_main)
check("a claim whose push the base holds is released and leases nothing",
      landed.release == ["P1", "P4"] and "P5" in landed.listed, landed)
pushed = tl.listing(plan, set(), {"P4"}, {"P1"}, set(), none_on_main)
check("pushed but not on the base is still in flight", "overlaps P4" in pushed.held.get("P5", ""), pushed)
absorb = tl.listing(plan, {"OLD9"}, set(), {"P1"}, set(), none_on_main)
check("a packet waits while one it replaces is in flight", "waits for OLD9" in absorb.held.get("P2", ""), absorb)
prev = tl.listing(plan, set(), set(), {"P1"}, {"P5"}, none_on_main)
check("the last publish keeps its place (never displaced)", "P5" in prev.listed and "P4" in prev.held, prev)

paths = tl.read_plan(PLAN.replace("| P2 | alpha |", "| P2 | crates/core, src/io.rs |")
                     .replace("| P4 | gamma |", "| P4 | crates/ui |"))
check("path areas stay whole", paths.packets[1].areas == frozenset({"crates/core", "src/io.rs"}), paths.packets[1])
check("different paths under one folder do not overlap", not paths.packets[1].overlap(paths.packets[3]))

with tempfile.TemporaryDirectory() as d:
    g = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)  # noqa: E731
    g("init", "-q", "-b", "main")
    Path(d, "gates.txt").write_text("stored_untyped\n", encoding="utf-8")
    g("add", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "gates")
    on = tl.git_on_main(d, "gates.txt")
    check("git_on_main finds a declared gate", on("stored_untyped") and not on("raw_params"))
    Path(d, "plan.md").write_text(PLAN, encoding="utf-8")
    rc = tl.main(["--plan", str(Path(d, "plan.md")), "--repo", d, "--gate-dir", "gates.txt", "--check"])
    check("--check exits 1 on a plan with refusals", rc == 1)

# Settings a project's own plan reader sets (each a ClassPlan field or argument; the defaults are the cases above).
fp = lambda t, areas="", **kw: tl.Footprint(t, frozenset(areas.split()), **kw)  # noqa: E731
mods = {"M1": fp("M1", "crates/a/src/x crates/a/src/y"), "M2": fp("M2", "crates/a/src/z crates/b/src/w"),
        "M3": fp("M3", "crates/a/src/y"), "M4": fp("M4", "crates/b")}
check("areas: a key inside another's overlaps it (the inner key); sibling modules do not",
      mods["M3"].overlap(mods["M1"]) == {"crates/a/src/y"} and mods["M4"].overlap(mods["M2"]) == {"crates/b/src/w"}
      and not mods["M1"].overlap(mods["M2"]))
k1 = tl.ClassPlan({"K1": frozenset({"stored_untyped"})})
sweeps = {t: tl.Footprint(t, f.areas, klass="K1", gate="stored_untyped") for t, f in mods.items()}
mp = tl.class_problems(k1, list(sweeps), lambda g: True, fps=sweeps)
check("fps: footprints read elsewhere are judged; a duplicate class inside a whole-area packet is found",
      set(mp) == {"M3", "M4"} and mp["M3"] == "duplicate class K1 in crates/a/src/y with M1", mp)
one = tl.ClassPlan(one_offs=frozenset({"O1"}))
check("one_offs: a one-off outside the plan's one-off table is refused; inside it passes",
      tl.class_refusal(fp("O2", klass="one-off", gate="tests/x"), one, none_on_main).startswith("class one-off outside")
      and tl.class_refusal(fp("O1", klass="one-off", gate="tests/x"), one, none_on_main) == "")
both = tl.ClassPlan({"K1": frozenset({"stored_untyped", "tests/budget"})})
counted = tl.ClassPlan(both.classes, counters=frozenset({"stored_untyped"}))
gated = fp("C1", klass="K1", gate="stored_untyped tests/budget")
check("counters: only counters need main or a gate dep; a structural gate never waits",
      "gate counter stored_untyped, tests/budget is not on main" in tl.class_refusal(gated, both, none_on_main)
      and "gate counter stored_untyped is not on main" in tl.class_refusal(gated, counted, none_on_main)
      and tl.class_refusal(fp("C2", klass="K1", gate="tests/budget"), counted, none_on_main) == "")
check("exempt: a class cell the plan exempts passes the class rule",
      tl.class_refusal(fp("Q1", klass="hold"), tl.ClassPlan(exempt=frozenset({"hold"})), none_on_main) == ""
      and "none of the plan's classes" in tl.class_refusal(fp("Q1", klass="hold"), tl.ClassPlan(), none_on_main))
ops = (PLAN.replace("| replaces |", "| replaces | manager |").replace("|---|---|---|---|---|---|", "|---|" * 7)
       .replace("| tests/regress_x | - |", "| tests/regress_x | - | ops |"))
owned = tl.listing(tl.read_plan(ops), set(), set(), {"P1"}, set(), none_on_main)
check("manager: a manager-owned packet is held with its owner, never listed",
      owned.held.get("P6", "").startswith("manager-owned (ops)") and "P6" not in owned.listed, owned)
order3 = ["P1", "P2", "P3"]
check("lease order: the gate packet, then the last publish's, then the given order; unknown ids last",
      tl.lease_order(["X", "P3", "P2", "P1"], {t: fp(t, klass="gate" if t == "P1" else "K1") for t in ("X", *order3)},
                     {"P3"}, order3) == ["P1", "P3", "P2", "X"])
check("cells: fntable's splitter, escaped pipes kept, code ticks dropped",
      tl._cells("| a \\| b | `c` |") == ["a | b", "c"], tl._cells("| a \\| b | `c` |"))

done()
