"""skill_lint.py's keep-check (skill-shared-code rulings 1-3, parallel-build-core M3a): over a skills folder it refuses
every way to the shared code but the one bootstrap, any import the engine makes outside itself and the stdlib (M3b), a SKILL.md Requires: line that leaves out an imported shared
module, and a partial install (the line printed); its allow-list only shrinks.

Usage: py -3 tests/test_skill_lint.py"""
from __future__ import annotations

import shutil, subprocess, sys, tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import skill_lint  # noqa: E402
from testcheck import check, done  # noqa: E402

SKILLS = SCRIPTS.parents[1]  # this checkout's skills folder, laid out as check_skills.py installs it
PLANTED = "x/scripts/planted.py"
TODAY = frozenset()  # ALLOW when M3b landed: the last entry (test_codewatch.py's planted folder) is gone
SHARED = skill_lint.SHARED  # the shared skill's folder name, from its one owner
REQ = "Requires: the overhaul-build skill installed beside this one; scripts/ import its `fntable.py`."
BOOT = 'sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))\n'
HEAD = "import os, sys\nfrom pathlib import Path\n"
FILES = {
    "ok_inline.py": HEAD + BOOT + "import fntable\n",
    "ok_const.py": HEAD + 'QS = Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"\nsys.path.append(str(QS))\n'
                   'TOOL = QS / "plan_validate.py"\n',
    "ok_own.py": HEAD + "HERE = Path(__file__).resolve().parent\nsys.path.insert(0, str(HERE))\n"
                 "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n",
    "ok_prose.py": HEAD + '"""Reads FUNCTIONS through overhaul-build\'s reader."""\nprint("run overhaul-build first")\n',
    "bad_var.py": HEAD + "def load(qs):\n    sys.path.insert(0, qs)\n",
    "bad_home.py": HEAD + 'QS = Path.home() / ".claude/skills/overhaul-build/scripts"\n',
    "bad_join.py": HEAD + 'Q = os.path.join(os.path.dirname(__file__), "..", "..", "overhaul-build", "scripts")\n',
    "tests/ok_test.py": HEAD + 'sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))\n',
    "tests/bad_depth.py": HEAD + 'sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))\n',
}


def layout(root: Path, req: str = REQ) -> None:
    (root / SHARED / "scripts").mkdir(parents=True)
    (root / SHARED / "SKILL.md").write_text("# overhaul-build\n", encoding="utf-8")
    for name in ("fntable.py", "land.py", "plan_validate.py"):
        (root / SHARED / "scripts" / name).write_text("", encoding="utf-8")
    (root / "x" / "scripts" / "tests").mkdir(parents=True)
    (root / "x" / "SKILL.md").write_text(f"# x\n{req}\n", encoding="utf-8")
    for name, text in FILES.items():
        (root / "x" / "scripts" / name).write_text(text, encoding="utf-8")


def found(root: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for f in skill_lint.keep_check(root):
        out.setdefault(f.path.split("/", 2)[-1] if f.path.startswith("x/scripts/") else f.path, set()).add(f.kind)
    return out


with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "skills"
    layout(root)
    got = found(root)
    check("a planted sys.path write of a variable is refused", got.get("bad_var.py") == {"path-write"}, got)
    check("a Path join naming overhaul-build outside the bootstrap is refused",
          got.get("bad_home.py") == {"join"} and got.get("bad_join.py") == {"join"}, got)
    check("a bootstrap that misses the skills folder is refused", got.get("tests/bad_depth.py") == {"join", "path-write"}, got)
    check("the bootstrap, inline or through a module-level name, passes",
          not {"ok_inline.py", "ok_const.py", "tests/ok_test.py"} & set(got), got)
    check("the script's own folder from __file__ (parent, dirname, abspath) passes", "ok_own.py" not in got, got)
    check("a docstring or message naming overhaul-build passes", "ok_prose.py" not in got, got)
    check("an imported shared module listed in Requires: passes", not any("Requires" in str(f) and "fntable" in str(f)
                                                                         for f in skill_lint.keep_check(root)), got)
    (root / "x" / "scripts" / "uses_land.py").write_text(HEAD + BOOT + "import land\n", encoding="utf-8")
    miss = [str(f) for f in skill_lint.keep_check(root) if f.kind == "requires"]
    check("a shared module the Requires: line does not list is refused", len(miss) == 1 and "`land.py`" in miss[0], miss)
    (root / "x" / "scripts" / "uses_land.py").unlink()

    (root / SHARED / "scripts" / "fntable.py").unlink()
    part = [str(f) for f in skill_lint.keep_check(root) if f.kind == "partial-install"]
    check("a partial install (a listed module missing) fails with the requirements line",
          len(part) == 1 and "fntable.py" in part[0] and REQ in part[0], part)
    shutil.rmtree(root / SHARED)
    part = [str(f) for f in skill_lint.keep_check(root) if f.kind == "partial-install"]
    check("a partial install (the required skill missing) fails with the requirements line",
          len(part) == 1 and "overhaul-build," in part[0] and REQ in part[0], part)
    run = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--code", str(root)], capture_output=True, text=True)
    check("--code exits 1 and prints the requirements line", run.returncode == 1 and REQ in run.stdout, run.stdout[-400:])

    real = skill_lint.ALLOW
    skill_lint.ALLOW = real | {("x/scripts/gone.py", "sys.path.insert(0, qs)")}
    stale = [f for f in skill_lint.keep_check(root) if f.kind == "stale-allow"]
    skill_lint.ALLOW = real
    check("an allow-list entry that matches nothing is itself a finding", "x/scripts/gone.py" in [f.path for f in stale], stale)

with tempfile.TemporaryDirectory() as d:  # N40: ALLOW is keyed by (file, exact expression), never by file
    root = Path(d) / "skills"
    layout(root)
    planted = root / PLANTED
    planted.write_text(HEAD + "sys.path.insert(0, str(Path.home()))\n", encoding="utf-8")
    real = skill_lint.ALLOW
    skill_lint.ALLOW = real | {(PLANTED, "sys.path.insert(0, str(Path.home()))")}
    got = [f.text for f in skill_lint.keep_check(root) if f.path == PLANTED]
    check("an allowed (file, expression) passes", got == [], got)
    planted.write_text(HEAD + "sys.path.insert(0, str(Path.home()))\nsys.path.insert(0, str(Path.cwd()))\n", encoding="utf-8")
    got = [f.text for f in skill_lint.keep_check(root) if f.path == PLANTED]
    check("a second path write in an allowed file fails", got == ["sys.path.insert(0, str(Path.cwd()))"], got)
    planted.write_text(HEAD + "sys.path.insert(0, str(Path.home()))\nsys.path.insert(0, str(Path.home()))\n", encoding="utf-8")
    got = [f.text for f in skill_lint.keep_check(root) if f.path == PLANTED]
    check("an allowed expression written a second time fails: an entry absorbs one write",
          got == ["sys.path.insert(0, str(Path.home()))"], got)
    skill_lint.ALLOW = real

DIRECTION = {  # M3b: planted engine files -> whether the direction rule refuses them
    "ok_stdlib.py": ("import os, json\nfrom pathlib import Path\nimport importlib\nimportlib.import_module('json')\n", False),
    "ok_sibling.py": ("import fntable\nfrom land import x\nimport importlib\nimportlib.import_module('plan_validate')\n", False),
    "ok_remote.py": ("import remote\n", False),  # fleet-train holds a remote.py too: the engine's own resolves
    "ok_load_sibling.py": ("import importlib.util\nHERE = __import__('pathlib').Path(__file__).resolve().parent\n"
                           "importlib.util.spec_from_file_location('m', HERE / 'fntable.py')\n", False),
    "ok_third_party.py": ("try:\n    import psutil\nexcept ImportError:\n    psutil = None\n", False),
    "bad_harness.py": ("import harness\n", True),
    "bad_from_harness.py": ("from harness import run\n", True),
    "bad_fleet.py": ("import desk_lease\n", True),
    "bad_fleet_from.py": ("from rules_gate import read_arch\n", True),
    "bad_importlib.py": ("import importlib\nimportlib.import_module('desk_lease')\n", True),
    "bad_dunder.py": ("__import__('harness')\n", True),
    "bad_dynamic.py": ("import importlib\ndef f(n):\n    return importlib.import_module(n)\n", True),
    "bad_loader_path.py": ("import importlib.util\nP = __import__('pathlib').Path(__file__).resolve().parents[2] / 'fleet-train' / 'scripts' / 'desk_lease.py'\n"
                           "importlib.util.spec_from_file_location('d', P)\n", True),
    "bad_loader_var.py": ("import importlib.util\ndef f(p):\n    return importlib.util.spec_from_file_location('d', p)\n", True),
    "tests/bad_in_tests.py": ("import harness\n", True),
}
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "skills"
    layout(root)
    (root / "fleet-train" / "scripts").mkdir(parents=True)
    (root / "fleet-train" / "SKILL.md").write_text("# fleet-train\n", encoding="utf-8")
    for name in ("desk_lease.py", "remote.py", "rules_gate.py"):
        (root / "fleet-train" / "scripts" / name).write_text("", encoding="utf-8")
    (root / SHARED / "scripts" / "remote.py").write_text("", encoding="utf-8")
    (root / SHARED / "scripts" / "tests").mkdir()
    for name, (text, _) in DIRECTION.items():
        (root / SHARED / "scripts" / name).write_text(text, encoding="utf-8")
    bad = {f.path.split("/", 2)[-1] for f in skill_lint.keep_check(root) if f.kind == "direction"}
    want = {n for n, (_, refused) in DIRECTION.items() if refused}
    check("an engine import of the harness, a fleet-train module (name, from or importlib) or an unresolvable load is refused",
          bad == want, {"wrong": bad ^ want})
    check("an engine import of the stdlib, a sibling (remote.py included), a sibling load or an installed package passes",
          not bad & {n for n in DIRECTION if n.startswith("ok_")}, bad)
    line = [f for f in skill_lint.keep_check(root) if f.path.endswith("bad_harness.py")]
    check("the finding names the file, the line and the import", len(line) == 1 and line[0].line == 1
          and "import harness" in str(line[0]), [str(f) for f in line])
    (root / "fleet-train" / "scripts" / "uses_harness.py").write_text("import harness\n", encoding="utf-8")
    check("a skill other than the engine may import what it needs: the rule binds overhaul-build only",
          not [f for f in skill_lint.keep_check(root) if f.kind == "direction" and f.path.startswith("fleet-train")])

# The trace-writer check (T1): one writer of log.jsonl and events.jsonl, tracelog.emit.
WRITERS = {  # file: (text, refused)
    "x/scripts/w_open.py": ('import os\ndef f(repo):\n    with open(os.path.join(repo, ".overhaul", "log.jsonl"), "a")'
                            ' as fh:\n        fh.write("x")\n', True),
    "x/scripts/w_path.py": ('from pathlib import Path\nST = Path("state")\ndef f():\n    p = ST / "events.jsonl"\n'
                            '    with p.open(mode="a", encoding="utf-8") as fh:\n        fh.write("x")\n', True),
    "x/scripts/w_module.py": ('LOG = "state/events.jsonl"\nclass W:\n    def f(self):\n        def g():\n'
                              '            return open(LOG, "ab")\n        return g\n', True),
    "x/scripts/w_io.py": ('import io\nio.open("log.jsonl", "a+")\n', True),
    "x/scripts/w_os.py": ('import os\nfd = os.open(r"C:\\p\\log.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT)\n', True),
    "x/scripts/ok_read.py": ('import json\nrows = [json.loads(x) for x in open("log.jsonl", encoding="utf-8")]\n'
                             'open("events.jsonl", "w").write("")\n', False),
    "x/scripts/ok_other.py": ('open("trunk-events.jsonl", "a").write("x")\nopen("perf-debt.jsonl", "a").write("x")\n',
                              False),
    "x/scripts/ok_param.py": ('def f(path):\n    open(path, "a").write("x")\n', False),
    "x/scripts/tests/ok_fixture.py": ('open("log.jsonl", "a").write("{}")\n', False),
    f"{SHARED}/scripts/tracelog.py": ('open("log.jsonl", "a").write("x")\n', False),
}
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "skills"
    for name, (text, _) in WRITERS.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    got = {f.path for f in skill_lint.trace_writers(root)}
    want = {n for n, (_, bad) in WRITERS.items() if bad}
    check("a second writer appending to log.jsonl or events.jsonl is refused (open, Path.open, a module or enclosing "
          "name, io.open, os.open O_APPEND)", got == want, {"wrong": got ^ want})
    one = [f for f in skill_lint.trace_writers(root) if f.path == "x/scripts/w_open.py"]
    check("the finding names the file, the line, the call and the owner", len(one) == 1 and one[0].line == 3
          and one[0].kind == "trace-writer" and "tracelog.emit" in one[0].text, [str(f) for f in one])
    run = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--code", str(root)], capture_output=True,
                         text=True)
    check("skill_lint --code fails on a planted second writer", run.returncode == 1 and "trace-writer" in run.stdout,
          run.stdout[-400:])
bad = [str(f) for f in skill_lint.trace_writers(SKILLS)]
check("this checkout's skills folder appends its trace files through tracelog.emit alone", not bad, bad)

# The trace-reader and log checks (T1r): one reader of the trace, tracelog.read; a new .jsonl is an event or a typed ledger.
READERS = {  # file: (text, reader refused, log refused)
    "x/scripts/r_raw.py": ('import json\nrows = [json.loads(x) for x in open(".overhaul/log.jsonl", encoding="utf-8")]\n',
                           True, False),
    "x/scripts/r_path.py": ('from pathlib import Path\ndef f(ov):\n    log = ov / "log.jsonl"\n'
                            '    return log.read_text(encoding="utf-8").splitlines()\n', True, False),
    "x/scripts/r_bytes.py": ('from pathlib import Path\nPath("state/events.jsonl").read_bytes()\n', True, False),
    "x/scripts/r_seek.py": ('def f(ov):\n    with (ov / "log.jsonl").open("rb") as fh:\n        fh.seek(9)\n', True, False),
    "x/scripts/r_param.py": ('import os\ndef jl(p):\n    return [line for line in open(p, encoding="utf-8")]\n'
                             'ev = jl(os.path.join("H", "state", "events.jsonl"))\n', True, False),
    "x/scripts/r_param_kw.py": ('class D:\n    def lines(self, f):\n        return (self.st / f).read_text().splitlines()\n'
                                '    def run(self):\n        name = "events.jsonl"\n        return self.lines(f=name)\n',
                                True, False),
    "x/scripts/r_param_on.py": ('def raw(q):\n    return open(q).read()\ndef via(p):\n    return raw(p)\n'
                                'via("log.jsonl")\n', True, False),
    "x/scripts/r_unpack.py": ('import os\ndef f(repo, clock):\n    end, log = clock() + 9, os.path.join(repo, "log.jsonl")\n'
                              '    with open(log, "rb") as fh:\n        return fh.read()\n', True, False),
    "x/scripts/ok_param_other.py": ('def jl(p):\n    return open(p).read()\njl("queue.json")\n', False, False),
    "x/scripts/l_new.py": ('import json\ndef f(st):\n    with open(st / "new-log.jsonl", "a", encoding="utf-8") as fh:\n'
                           '        fh.write(json.dumps({"event": "x"}) + "\\n")\n', False, True),
    "x/scripts/ok_ledger.py": ('import json\nfrom dataclasses import asdict\ndef f(st, r):\n'
                               '    with open(st / "receipts.jsonl", "a", encoding="utf-8") as fh:\n'
                               '        fh.write(json.dumps(asdict(r)) + "\\n")\n', False, False),
    "x/scripts/ok_ledger_read.py": ('import json\nrows = [json.loads(x) for x in open("receipts.jsonl")]\n', False, False),
    "x/scripts/ok_size.py": ('import os\nos.path.getsize("log.jsonl")\n', False, False),
    "x/scripts/tests/ok_fixture.py": ('open("log.jsonl").read()\nopen("x.jsonl", "a").write("{}")\n', False, False),
    f"{SHARED}/scripts/tracelog.py": ('open("log.jsonl").read()\nopen("x.jsonl", "a").write("{}")\n', False, False),
}
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "skills"
    for name, (text, _, _) in READERS.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    got = {f.path for f in skill_lint.trace_readers(root)}
    want = {n for n, (_, bad, _) in READERS.items() if bad}
    check("a planted raw reader of log.jsonl or events.jsonl is refused (open, Path.open, read_text, read_bytes, json "
          "parse), through a parameter a caller passes it (by position, keyword or on through another function) or an "
          "unpacked local", got == want, {"wrong": got ^ want})
    got = {f.path for f in skill_lint.jsonl_logs(root)}
    want = {n for n, (_, _, bad) in READERS.items() if bad}
    check("a planted new .jsonl log is refused; a typed ledger's json.dumps(asdict(record)) append is not",
          got == want, {"wrong": got ^ want})
    run = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--code", str(root)], capture_output=True,
                         text=True)
    check("skill_lint --code fails on a planted reader and log", run.returncode == 1 and "trace-reader" in run.stdout
          and "jsonl-log" in run.stdout, run.stdout[-400:])
bad = [str(f) for f in skill_lint.trace_readers(SKILLS) + skill_lint.jsonl_logs(SKILLS)]
check("this checkout's skills folder reads its traces through tracelog.read and keeps no other .jsonl log", not bad, bad)
# The closure check (T2): every refusal or hold decided in CLOSED emits through tracelog.emit_why, once.
_S = f"{SHARED}/scripts"
CLOSURE = {  # file: text. A function named bad_* is refused, one named ok_* is not.
    f"{_S}/land.py": """import tracelog
class LandFail(Exception):
    pass
class LandTimeout(LandFail):
    pass
def say(path, e):
    tracelog.emit_why(path, tracelog.Kind.REFUSE, type(e).__name__, ("x",))
def bad_swallow(repo):
    try:
        gate(repo)
    except LandFail as e:
        return str(e)
def bad_sub(repo):
    try:
        gate(repo)
    except (OSError, LandTimeout):
        pass
def ok_reraise(repo):
    try:
        gate(repo)
    except LandFail as e:
        e.step = "judge"
        raise
def ok_direct(repo):
    try:
        gate(repo)
    except LandFail as e:
        tracelog.emit_why(repo, tracelog.Kind.REFUSE, "r", ("i",))
def ok_wrapper(repo):
    try:
        gate(repo)
    except LandFail as e:
        say(repo, e)
def ok_raise(repo):
    raise LandFail("a raise is closed by its handler")
def bad_held(state, outcome):
    apply_outcome(state, outcome)
def ok_other(repo):
    try:
        gate(repo)
    except ValueError:
        return ""
def finish(repo):
    try:
        gate(repo)
    except Exception as e:
        tracelog.emit_defect(repo, e, "land")
def main_polish(repo):
    try:
        gate(repo)
    except Exception as e:
        say(repo, e)
""",
    f"{_S}/plan_land.py": """def bad_ff(repo):
    return False, f"{repo} is not ahead"
def bad_word(repo):
    return 1, "refused, main unchanged"
def ok_green(repo):
    return True, "main moved"
""",
    f"{_S}/drive.py": """class Driver:
    def bad_event(self):
        self.log(None, "reset_refused", "already proven")
    def ok_event(self):
        self.log(None, "reset_applied", "done")
    def run(self):
        try:
            loop()
        except BaseException:
            self.abort()
            raise
""",
    f"{_S}/verdict.py": "def ok_nothing():\n    return 0\n",
    f"{_S}/supervise.py": "def other():\n    return 0\n",
}
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "skills"
    for name, text in CLOSURE.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    found = skill_lint.refusal_sites(root)
    got = {f.text.split(" ", 1)[0] for f in found}
    want = {"bad_swallow", "bad_sub", "bad_held", "bad_ff", "bad_word", "Driver.bad_event", "loop"}
    check("a silent refusal is refused: a swallowed refusal type (a derived one too), a refused return, a *_refused "
          "event, a held write; an emitting, wrapping or re-raising handler and a bare raise are not", got == want,
          {"wrong": got ^ want, "found": [str(f) for f in found]})
    tops = sorted(f.text for f in found if f.text.startswith("loop top"))
    check("a loop top without a defect handler is refused and a gone one is named (Driver.run, Supervisor.supervise)",
          len(tops) == 2 and "Driver.run: an uncaught" in tops[0] and "Supervisor.supervise is gone" in tops[1], tops)
    one = next((f for f in found if f.text.startswith("bad_swallow")), None)
    check("the finding names the file, the line of the handler, what it decides and the emitter", one is not None
          and one.path == f"{_S}/land.py" and one.line == 11 and one.kind == "closure"
          and "handles LandFail" in one.text and "tracelog.emit_why" in one.text, str(one))
    run = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--code", str(root)], capture_output=True,
                         text=True)
    check("skill_lint --code fails on a planted silent refusal", run.returncode == 1 and "closure" in run.stdout,
          run.stdout[-400:])
bad = [str(f) for f in skill_lint.refusal_sites(SKILLS)]
check("this checkout's drive, land, plan_land and verdict emit every refusal and hold, and every loop top its "
      "defect: the recorded list is empty", not bad, bad)

check("the allow-list only shrinks: every entry was there when it landed", skill_lint.ALLOW <= TODAY, skill_lint.ALLOW - TODAY)
req = skill_lint.requires(SKILLS / "devping")
check("requires() reads a SKILL.md Requires: line", req.skills == ("overhaul-build",) and "fntable" in req.modules
      and req.line.startswith("Requires:"), req)
bad = [str(f) for f in skill_lint.keep_check(SKILLS)]
check("this checkout's skills folder has no path-finder, no unlisted shared import and no missing module", not bad, bad)
done()
