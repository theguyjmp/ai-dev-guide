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

# TG15d (function-tags 8d): every `claude` spawn in the skill and the harness tree passes through worker.spawn_env
SPAWN_SKILL = {
    "worker.py": 'def spawn_env(launch, role):\n    return {"OVERHAUL_LAUNCH": launch}\n',
    "bad_argv.py": 'import subprocess\ndef go(b):\n    subprocess.run(["claude", "-p", b])\n',
    "bad_base.py": 'import memcap\nclass L:\n    def __init__(self):\n        self.base = memcap.resolve(["claude"])\n',
    "bad_ssh.py": 'def go(run, wt):\n    run(["ssh", "h", f"cd {wt} && type b.txt | claude -p --max-turns 9"])\n',
    "ok_through.py": 'import memcap, worker\nclass L:\n    def __init__(self):\n        self.base = memcap.resolve(["claude"])\n'
                     '    def start(self, run):\n        run(self.base, env=worker.spawn_env("alarm", worker.Role.build))\n',
    "ok_help.py": 'def probe(run):\n    run(["claude", "--help"])\n    run("claude --version")\n',
    "ok_prose.py": '"""One `claude -p` per key."""\ndef f():\n    """Starts a `claude -p` child."""\n    return ".claude/settings.json", "claude CLI not on PATH"\n'
                   'EXES = frozenset({"claude"})\ndef g(x):\n    return {"via": "claude"}, x == "claude"\n',
    "tests/ok_fake.py": 'FAKE = "claude -p x"\n',
}
SPAWN_HARNESS = {
    "harness.py": 'import shutil\nCLAUDE_BIN = shutil.which("claude")\ndef claude_env(launch, role):\n'
                  '    return load("worker").spawn_env(launch, role)\n',
    "gatekit/ok_review.py": 'def review(h):\n    h.sh([h.CLAUDE_BIN, "-p"], env=h.claude_env("review", "review"))\n'
                            'def flags(h):\n    return h.sh([h.CLAUDE_BIN, "--help"])\n',
    "bad_cloud.py": 'def fire(h):\n    h.sh([h.CLAUDE_BIN, "-p", "go"], env=dict(h.environ))\n',
}


def plant(root: Path, files: dict) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


with tempfile.TemporaryDirectory() as d:
    skills, harness = Path(d) / "skills", Path(d) / "harness"
    plant(skills / SHARED / "scripts", SPAWN_SKILL)
    plant(harness, SPAWN_HARNESS)
    got = {f.path.rsplit("/", 1)[-1] for f in skill_lint.claude_spawns(skills) if f.kind == "claude-spawn"}
    check("a claude argv, a memcap.resolve([\"claude\"]) base and a claude word in an ssh command string outside spawn_env "
          "each fail", got == {"bad_argv.py", "bad_base.py", "bad_ssh.py"}, got)
    hgot = {f.path for f in skill_lint.claude_spawns(harness, [skills]) if f.kind == "claude-spawn"}
    check("in the harness tree a CLAUDE_BIN spawn outside spawn_env fails; one through claude_env, which calls the "
          "skill's spawn_env, and `claude --help` pass", hgot == {"bad_cloud.py"}, hgot)
    cli = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--spawns", str(harness), str(skills)],
                         capture_output=True, text=True, timeout=120)
    check("--spawns <tree> <skills> (harness_push.sh's run) fails on the harness tree's spawn and names it",
          cli.returncode == 1 and "bad_cloud.py" in cli.stdout and "bad_argv.py" not in cli.stdout, cli.stdout[-300:])
    cli = subprocess.run([sys.executable, str(SCRIPTS / "skill_lint.py"), "--code", str(skills)],
                         capture_output=True, text=True, timeout=120)
    check("--code runs the spawn check over the skills folder", cli.returncode == 1 and "claude-spawn" in cli.stdout,
          cli.stdout[-300:])

check("the allow-list only shrinks: every entry was there when it landed", skill_lint.ALLOW <= TODAY, skill_lint.ALLOW - TODAY)
req = skill_lint.requires(SKILLS / "devping")
check("requires() reads a SKILL.md Requires: line", req.skills == ("overhaul-build",) and "fntable" in req.modules
      and req.line.startswith("Requires:"), req)
bad = [str(f) for f in skill_lint.keep_check(SKILLS)]
check("this checkout's skills folder has no path-finder, no unlisted shared import and no missing module", not bad, bad)
done()
