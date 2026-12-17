"""skill_lint.py's keep-check (skill-shared-code rulings 1-3, parallel-build-core M3a): over a skills folder it refuses
every way to the shared code but the one bootstrap, a SKILL.md Requires: line that leaves out an imported shared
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
CW_TEST = "overhaul-build/scripts/tests/test_codewatch.py"
TODAY = frozenset({(CW_TEST, "sys.path.insert(0, str(self.dir))")})  # ALLOW when it landed, re-keyed by N40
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
    planted = root / CW_TEST
    planted.parent.mkdir(parents=True)
    allowed = (SKILLS / CW_TEST).read_text(encoding="utf-8")
    planted.write_text(allowed + "sys.path.insert(0, str(Path.home()))\n", encoding="utf-8")
    got = [f.text for f in skill_lint.keep_check(root) if f.path == CW_TEST]
    check("a second path write in test_codewatch.py fails; its allowed one passes",
          got == ["sys.path.insert(0, str(Path.home()))"], got)
    planted.write_text(allowed + "sys.path.insert(0, str(self.dir))\n", encoding="utf-8")
    got = [f.text for f in skill_lint.keep_check(root) if f.path == CW_TEST]
    check("an allowed expression written a second time fails: an entry absorbs one write",
          got == ["sys.path.insert(0, str(self.dir))"], got)

check("the allow-list only shrinks: every entry was there when it landed", skill_lint.ALLOW <= TODAY, skill_lint.ALLOW - TODAY)
req = skill_lint.requires(SKILLS / "devping")
check("requires() reads a SKILL.md Requires: line", req.skills == ("overhaul-build",) and "fntable" in req.modules
      and req.line.startswith("Requires:"), req)
bad = [str(f) for f in skill_lint.keep_check(SKILLS)]
check("this checkout's skills folder has no path-finder, no unlisted shared import and no missing module", not bad, bad)
done()
