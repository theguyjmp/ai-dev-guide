"""Records what land.py selects on every land fixture (parallel-build-core section 4, M5e): the acceptance ids each
regression call runs, by the land step that called it, and the rows each regate selects. Its first use (M5e's
first commit, the old selector) wrote fixtures/land_selection.json; test_land_selection.py reruns the same suites
on the current code and checks each recorded set is a subset of today's.

In process it wraps land.run_ids, land.regate_rows (the old selector) and affected.affected (the new one); the
suites start land.py through LAND, which run_suites points at this file, so a CLI land records the same way.
    py -3 tests/land_selection.py --write   (the old code only: regenerates the golden file)
"""
import json
import os
import sys
import unittest

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
GOLDEN = os.path.join(SCRIPTS, "tests", "fixtures", "land_selection.json")
STEPS = ("regate", "gate_branch", "gate_merged", "proven_check")  # the land steps that select, innermost first
RECORD, TEST = "LAND_SELECTION_RECORD", "LAND_SELECTION_TEST"
# Tests whose two lands race: which one regates is timing, and the test accepts either (a regate set may be absent).
RACES = frozenset({"tests.test_land_throughput.ParallelLandTest.test_two_parallel_lands_from_the_cli_both_land"})


def _step():
    """'<land step>:<fid>' of the innermost selecting step on the stack (a parallel test's lands keep apart)."""
    f = sys._getframe(2)
    while f is not None:
        if f.f_code.co_name in STEPS:
            ctx = f.f_locals.get("ctx")
            fid = f.f_locals.get("fid") or (ctx.get("fid") if isinstance(ctx, dict) else "") or ""
            return f"{f.f_code.co_name}:{fid}"
        f = f.f_back
    return "other"


def _write(kind, items):
    path = os.environ.get(RECORD)
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(json.dumps({"test": os.environ.get(TEST, ""), "kind": kind, "set": sorted(items)}) + "\n")


def install(land):
    """Wrap the selection points of the imported land module (and of affected, when it has one)."""
    run_ids = land.run_ids

    def recorded_run_ids(template, ids, *a, **k):
        if k.get("sweep") and sys._getframe(1).f_code.co_name == "regression":
            _write("nodes@" + _step(), ids)
        return run_ids(template, ids, *a, **k)

    land.run_ids = recorded_run_ids
    if hasattr(land, "regate_rows"):
        regate_rows = land.regate_rows

        def recorded_regate_rows(repo, old, new, fpath, apath, rows_now, fid):
            sel = regate_rows(repo, old, new, fpath, apath, rows_now, fid)
            every = {r for r, row in rows_now.items() if row["status"] == "proven" and r != fid}
            _write(f"rows@regate:{fid}", every if sel is None else sel[0])
            return sel

        land.regate_rows = recorded_regate_rows
    sel_mod = getattr(land, "affected", None)
    if sel_mod is not None and not getattr(sel_mod.affected, "recorded", False):
        select = sel_mod.affected

        def recorded_affected(*a, **k):
            got = select(*a, **k)
            _write("rows@" + _step(), got.rows)
            return got

        recorded_affected.recorded = True
        sel_mod.affected = recorded_affected


class _Named(unittest.TextTestResult):
    def startTest(self, test):
        os.environ[TEST] = test.id()
        super().startTest(test)


def run_suites(record_path):
    """Run the land suites in process with every land (in process or CLI) recording to record_path; the result."""
    import land
    from tests import test_land, test_land_gate, test_land_throughput, test_plan_land, test_stub_gate
    os.environ[RECORD] = record_path
    install(land)
    mods = [test_land, test_land_throughput, test_land_gate, test_stub_gate, test_plan_land]
    for m in mods:
        if hasattr(m, "LAND"):
            m.LAND = os.path.abspath(__file__)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in mods)
    with open(os.devnull, "w") as quiet:
        return unittest.TextTestRunner(stream=quiet, resultclass=_Named).run(suite)


RED = "_red"


def red(result):
    """The sorted ids of the tests a unittest result failed or errored."""
    return sorted(t.id() for t, _ in result.failures + result.errors)


def read_records(path):
    """{test id: {kind: sorted union of the recorded sets}}."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            got = out.setdefault(r["test"], {}).setdefault(r["kind"], set())
            got |= set(r["set"])
    return {t: {k: sorted(v) for k, v in kinds.items()} for t, kinds in out.items()}


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    import tempfile
    rec = os.path.join(tempfile.mkdtemp(prefix="landsel-"), "rec.jsonl")
    open(rec, "w").close()
    res = run_suites(rec)
    golden = {RED: red(res), **read_records(rec)}  # RED: the tests red on this host before the switch
    with open(GOLDEN, "w", encoding="utf-8", newline="\n") as f:
        json.dump(golden, f, indent=1, sort_keys=True)
        f.write("\n")
    print(f"wrote {GOLDEN}: {res.testsRun} tests, red {golden[RED]}")
elif __name__ == "__main__":  # land.py's CLI, as tests/lite_reporter.py runs it, recording
    import lite_reporter  # noqa: F401 - registers the suites' runner reporter
    import land
    install(land)
    sys.exit(land.main())
