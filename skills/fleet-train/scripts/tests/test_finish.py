"""finish.py, the lane finisher that mirrors the train's gate before a submit: it waits while the running train gates
the row (a resubmit supersedes the whole run), pins the tests that quote a changed or moved file or a directory
holding one, scopes unit and lint to the touched crates, and runs every build after the train's compile stage inside
a machine-wide build slot. The gate marks its compile stages for it. Temp repo and fakes only.

  py -3 tests/test_finish.py
"""
from __future__ import annotations

import inspect, json, os, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402


def g(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, files, msg="c"):
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    g(repo, "add", "-A")
    g(repo, "commit", "-qm", msg)


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    repo = root / "repo"
    repo.mkdir()
    os.environ.update(HARNESS_HOME=str(root / "home"), HARNESS_WT=str(root / "wt"), HARNESS_REPO=str(repo),
                      HARNESS_STACK="rust", HARNESS_CRATE="app")
    (root / "home" / "state").mkdir(parents=True)
    sys.path.insert(0, str(HERE))
    import cargo_slots  # noqa: E402
    import finish as f  # noqa: E402
    h = f.h

    # ---- the running train holds the row
    start = {"event": "train_start", "rows": ["CLEAN-a", "R1"]}
    check("held while the running train gates it", f.train_holds([start], "CLEAN-a"))
    check("free once that train ended", not f.train_holds([start, {"event": "train_end"}], "CLEAN-a"))
    check("free once that train rejected it", not f.train_holds([start, {"event": "reject", "row": "CLEAN-a"}], "CLEAN-a"))
    check("a reject from an older train does not count",
          f.train_holds([{"event": "reject", "row": "CLEAN-a"}, start], "CLEAN-a"))
    check("free when the train gates other rows", not f.train_holds([start], "CLEAN-b"))
    check("free with no train yet", not f.train_holds([], "CLEAN-a"))

    # ---- pins: a test quoting a changed or moved file, or a directory holding one
    g(repo, "init", "-q", "-b", "main")
    g(repo, "config", "user.email", "t@t")
    g(repo, "config", "user.name", "t")
    commit(repo, {"crates/geo/src/old.rs": "x", "crates/geo/src/lib.rs": "l", "crates/ui/src/lib.rs": "u",
                  "tests/acceptance/moved_pin.rs": 'read("crates/geo/src/old.rs")',
                  "tests/acceptance/scan_dir.rs": 'scan("crates/geo/src")',
                  "tests/acceptance/scan_crate.rs": 'scan("crates/geo/")',
                  "tests/acceptance/root_only.rs": 'scan("crates")',
                  "tests/acceptance/other.rs": 'read("crates/ui/src/lib.rs")'})
    g(repo, "checkout", "-q", "-b", "lane")
    g(repo, "mv", "crates/geo/src/old.rs", "crates/geo/src/new.rs")
    commit(repo, {"crates/geo/src/lib.rs": "l2"})
    files = [c.path for c in f.affected.changed(repo, "main", "HEAD", f.anchors.Tree(repo, "HEAD"))]
    check("changed files include a moved file's old path", "crates/geo/src/old.rs" in files and "crates/geo/src/new.rs" in files, files)
    sel = f.selection(repo, "main")
    pins = list(sel.tests)
    check("pins: the moved file's path pin and both source scans of the touched crate, nothing else",
          pins == ["tests/acceptance/moved_pin.rs", "tests/acceptance/scan_crate.rs", "tests/acceptance/scan_dir.rs"], pins)
    check("no ARCHITECTURE: every path is outside every module, so the scope is the whole workspace", sel.pkgs is None, sel)
    arch = f.archmap.read("## Module geo\nPaths: crates/geo/\n\n## Module app\nPaths: src/, tests/acceptance/\n\n"
                          "## Module text\nPaths: spec/\n\n## Module any\nPaths: crates/*/src/\n")
    check("crates scope: one -p per touched crate, the root package for src/ and tests/",
          f.packages({"geo", "app", "text"}, arch) == "-p app -p app-geo", f.packages({"geo", "app", "text"}, arch))
    check("crates scope: a module path naming no one crate scopes the whole workspace", f.packages({"any"}, arch) is None)

    # ---- the push's size and rule limits, judged by main's own
    check("limits: no limits file, nothing judged", f.limits_problems(repo, "main") == "")
    commit(repo, {"brevity_budget.json": json.dumps({"caps": [{"glob": "notes/*.md", "words": 5}]})})
    g(repo, "branch", "-f", "main", "HEAD")
    commit(repo, {"notes/ok.md": "one two three"})
    check("limits: a push within main's caps passes", f.limits_problems(repo, "main") == "")
    commit(repo, {"notes/long.md": "one two three four five six seven"})
    bad = f.limits_problems(repo, "main")
    check("limits: a push over a cap names the file and the numbers", "notes/long.md words 7 > 5" in bad, bad)
    g(repo, "rm", "-q", "brevity_budget.json")
    commit(repo, {})
    gone = f.limits_problems(repo, "main")
    check("limits: a push deleting the limits file is refused", "brevity_budget.json deleted or renamed" in gone, gone)

    # ---- every build waits out the train's compile stage, then holds a build slot
    sleeps, stage = [], ["unit", "unit", ""]
    slots = cargo_slots.CargoSlots(lambda pid, start: h.pid_alive(pid), path=root / "slots.json", cap=1)
    rc = f.run(f'"{sys.executable}" -c "print(42)"', repo, root / "logs" / "one.txt", slots,
               sleep=sleeps.append, compiling=lambda: stage.pop(0))
    check("waits while the train compiles, then runs", rc == 0 and sleeps == [f.POLL, f.POLL]
          and (root / "logs" / "one.txt").read_text().strip() == "42", (rc, sleeps))

    class Busy:
        tries = 0

        def claim(self, fleet, tag, spawn):
            Busy.tries += 1
            if Busy.tries < 3:
                raise cargo_slots.Full("2/2")
            return spawn()
    sleeps.clear()
    rc = f.run(f'"{sys.executable}" -c "raise SystemExit(3)"', repo, root / "logs" / "two.txt", Busy(),
               sleep=sleeps.append, compiling=lambda: "")
    check("a full machine waits for a slot, and the exit code is the command's", rc == 3 and sleeps == [15, 15], (rc, sleeps))

    # ---- the gate marks the compile stages finish.py yields to
    src = inspect.getsource(h.gate)
    check("the gate marks each compile stage", all(f'train_stage("{s}")' in src for s in f.COMPILE_STAGES), f.COMPILE_STAGES)

done()
