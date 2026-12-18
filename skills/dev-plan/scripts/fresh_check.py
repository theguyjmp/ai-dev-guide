"""The done check for a dev-plan spec (a fresh project, no OLD): overhaul-build's plan_validate.py plus the
feature-map checks only dev-plan has.

Usage: py -3 fresh_check.py <NEW repo dir> [<FLEET dir>] [--plan-validate PATH] [--no-run]
Prints one `MISS <line>` per problem, then a one-line summary. Exit 0 only with no miss.

1. plan_validate.py --repo NEW --run prints PLAN OK (each of its problem lines is a miss).
2. prep/FEATURES.md has at least one "now" row.
3. spec/FEATURE-MAP.md has one row per "now" row (`| # | System | Function | FUNCTIONS ids |`), each naming at
   least one id that exists in spec/FUNCTIONS.md; every FUNCTIONS id is named by some row (no row without a feature).
4. spec/LATER.md has one row per "later" and "maybe" row (`| Id | System | Function | When | Seam |`), and each
   Seam names a module of spec/ARCHITECTURE.md (`## Module <name>`); no LATER row is in FUNCTIONS.md.
FLEET is accepted for older callers and not read.
"""
import re
import subprocess
import sys
from pathlib import Path

QS = Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"  # the one bootstrap: skills' shared code
sys.path.append(str(QS))
import archmap  # noqa: E402  overhaul-build's one ARCHITECTURE reader
import fntable  # noqa: E402  overhaul-build's one FUNCTIONS reader and table-row splitter

misses = []


def miss(msg):
    """tags: check, miss, record, report, fail, message, print, plan check, validation, collect"""
    misses.append(msg)
    print("MISS", msg)


def rows(path):
    """Data rows of the markdown tables in `path`, as lists of stripped cells ([] if the file is missing).

    tags: markdown, table, rows, parse, read, cells, file, extract, data rows, header, skip separator
    """
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("|") and not fntable.is_separator(fntable.cells(line)):
            out.append(fntable.cells(line))
    return out[1:] if out else []  # drop the header row of the first table


def function_ids(path):
    """The ids of spec/FUNCTIONS.md through the one reader; a table problem is a miss (no ids read past it).

    tags: functions, ids, read, parse, table, spec, FUNCTIONS, set, collect, error, miss, markdown
    """
    if not path.is_file():
        return set()
    try:
        return set(fntable.read(path.read_text(encoding="utf-8", errors="replace")).by_id())
    except fntable.FnTableError as e:
        miss(f"spec/FUNCTIONS.md: {e}")
        return set()


def norm(text):
    """tags: normalize, text, lowercase, whitespace, strip, markdown, compare, string, clean, regex"""
    return re.sub(r"\s+", " ", re.sub(r"[`*_]", "", text)).strip().lower()


def check_plan(repo, argv):
    """tags: plan, validate, run, subprocess, check, validator, PLAN OK, miss, tool, exit code, spec"""
    tool = Path(argv[argv.index("--plan-validate") + 1]) if "--plan-validate" in argv else QS / "plan_validate.py"
    if not tool.is_file():
        miss(f"plan_validate.py not found at {tool}")
        return
    cmd = [sys.executable, str(tool), "--repo", str(repo)] + ([] if "--no-run" in argv else ["--run"])
    run = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = (run.stdout + run.stderr).splitlines()
    if run.returncode == 0 and any(l.startswith("PLAN OK") for l in lines):
        return
    found = [l for l in lines if l.strip() and not l.startswith("PLAN FAIL") and "critical path" not in l]
    for line in found or [f"plan_validate.py exited {run.returncode} without PLAN OK"]:
        miss(f"plan: {line.strip()}")


def check_features(repo):
    """tags: features, map, check, coverage, spec, functions, ids, now later, compare, table, miss, plan"""
    features = rows(repo / "prep" / "FEATURES.md")  # | System | Function | When | Source | Notes |
    now = [(norm(r[0]), norm(r[1])) for r in features if len(r) > 2 and norm(r[2]) == "now"]
    later = [(norm(r[0]), norm(r[1])) for r in features if len(r) > 2 and norm(r[2]) in ("later", "maybe")]
    if not now:
        miss("prep/FEATURES.md has no \"now\" row: run dev-prep first")
    ids = {i for i in function_ids(repo / "spec" / "FUNCTIONS.md") if re.fullmatch(r"[A-Z]+\d+[a-z]?", i)}
    fmap = rows(repo / "spec" / "FEATURE-MAP.md")  # | # | System | Function | FUNCTIONS ids |
    mapped, named = set(), set()
    for r in fmap:
        if len(r) < 4:
            continue
        key = (norm(r[1]), norm(r[2]))
        refs = set(re.findall(r"[A-Z]+\d+[a-z]?", r[3]))
        unknown = refs - ids
        if key not in now:
            miss(f"spec/FEATURE-MAP.md row `{r[2]}` is not a \"now\" row of prep/FEATURES.md")
        if not refs:
            miss(f"spec/FEATURE-MAP.md row `{r[2]}` names no FUNCTIONS id")
        for u in sorted(unknown):
            miss(f"spec/FEATURE-MAP.md row `{r[2]}` names {u}, which is not in spec/FUNCTIONS.md")
        mapped.add(key)
        named |= refs
    for key in now:
        if key not in mapped:
            miss(f"\"now\" feature `{key[1]}` has no row in spec/FEATURE-MAP.md")
    for i in sorted(ids - named):
        miss(f"{i} in spec/FUNCTIONS.md has no feature behind it in spec/FEATURE-MAP.md")
    modules = set(archmap.read((repo / "spec" / "ARCHITECTURE.md").read_text(encoding="utf-8", errors="replace"))
                  .modules) if (repo / "spec" / "ARCHITECTURE.md").is_file() else set()
    seen = set()
    for r in rows(repo / "spec" / "LATER.md"):  # | Id | System | Function | When | Seam |
        if len(r) < 5:
            continue
        key = (norm(r[1]), norm(r[2]))
        seen.add(key)
        if key not in later:
            miss(f"spec/LATER.md row {r[0]} `{r[2]}` is not a \"later\" or \"maybe\" row of prep/FEATURES.md")
        if key in now:
            miss(f"spec/LATER.md row {r[0]} `{r[2]}` is a \"now\" feature")
        if r[4].strip("` ") not in modules:
            miss(f"spec/LATER.md row {r[0]} seam `{r[4]}` is not a module of spec/ARCHITECTURE.md")
    for key in later:
        if key not in seen:
            miss(f"\"later\"/\"maybe\" feature `{key[1]}` has no row in spec/LATER.md")


def main():
    """tags: cli, main, entry point, fresh check, plan, repo, argv, run, exit code, report, misses"""
    argv = sys.argv[1:]
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--plan-validate")]
    if not args:
        print(__doc__)
        sys.exit(2)
    repo = Path(args[0])
    check_plan(repo, argv)
    check_features(repo)
    print(f"SUMMARY misses={len(misses)}")
    sys.exit(1 if misses else 0)


if __name__ == "__main__":
    main()
