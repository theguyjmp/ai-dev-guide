"""Size and rule limits (brevity_budget.json) on what agents read and write.

  py -3 brevity_check.py                        scan every covered file of the project; exit 1 on a breach
  py -3 brevity_check.py --tree DIR --base REF  the files a push changes, judged by REF's own limits
  py -3 brevity_check.py --hook                 PreToolUse Write|Edit: refuses a breaching write (exit 2)
  py -3 brevity_check.py --session-start        SessionStart: prints the project's rules file
  py -3 brevity_check.py --tighten              lower the ratchet to today's sizes (never raises)

The project is the nearest folder above the file holding brevity_budget.json (full scan: --root, else the current
folder). A doc's "read X" is also looked up in each --also folder. Limits only tighten; a loosening is refused.
"""
from __future__ import annotations

import argparse, json, os, subprocess, sys
from dataclasses import replace
from pathlib import Path

from brevity_limits import (  # noqa: F401 (the limits model; its names are this module's API too)
    BUDGET, CASE, COPY_GLOBS, Ctx, Guard, Project, RULE_MIN_WORDS, Root, cap_of, caps_for, glob_re, judge, load_budget,
    loosened, matches, measure, norm, raised, read, register_measure, resolve, rule_parts, rule_words, rules_of,
    section_words, strict_json)


def nearest(path: Path) -> tuple[Root, str] | None:
    """(Root, path): the nearest folder above holding the limits file."""
    p = path.resolve()
    return next(((Root("", d), p.relative_to(d).as_posix()) for d in p.parents if (d / BUDGET).is_file()), None)


def locate(path: Path, project: Project | None = None) -> tuple[Project, Root, str] | None:
    """(project, root, path in it) of a file; None outside every covered folder."""
    loc = (project.finder or nearest)(path) if project else nearest(path)
    if loc is None:
        return None
    return (project or Project(loc[0].folder), *loc)


def ctx_for(b: dict, root: Path, rules_texts: list[str], also: tuple = ()) -> Ctx:
    refs = tuple(dict.fromkeys((root, *also)))
    return Ctx(root, sorted({r for t in rules_texts for r in rules_of(t)}), refs, b["rules_file"])


def root_ctx(b: dict, root: Path, project: Project) -> Ctx:
    """The rules of the root's and the home's rules file."""
    files = dict.fromkeys(d / b["rules_file"] for d in (root, project.home))
    return ctx_for(b, root, [read(f) for f in files if f.is_file()], (project.home, *project.also))


def check_text(b: dict, rel: str, new: str, old: str | None, ctx: Ctx, root: Root | None = None,
               project: Project | None = None) -> list[str]:
    """Breaches of a file whose next text is `new` (`old`: None for a new file)."""
    root, kept = root or Root("", ctx.root), project.kept_cases if project else ()
    defaults = project.defaults if project else None
    if rel == BUDGET and root.limits:
        return loosened(resolve(strict_json(old), defaults), resolve(strict_json(new), defaults)) if old else []
    lost = sorted(set(CASE.findall(old)) - set(CASE.findall(new))) if root.key(rel) in kept and old else []
    out = [f"BREVITY {rel} drops a case: {c}" for c in lost]
    caps = caps_for(b, rel, root.name)
    if not caps:
        return out
    before = measure(old, caps, ctx) if old is not None else None
    return out + judge(root.key(rel), measure(new, caps, ctx), caps, b["ratchet"].get(root.key(rel), {}), before)


def next_text(tool: str, inp: dict, path: Path) -> tuple[str, str | None]:
    """(text after, text before) a Write or Edit; an Edit with no old text creates the file."""
    old = read(path) if path.is_file() else None
    if tool == "Write":
        return inp.get("content", ""), old
    a, z = inp.get("old_string", ""), inp.get("new_string", "")
    if not a and old is None:
        return z, None
    if old is None or not a or a not in old:
        raise ValueError("the hook cannot replay this Edit")
    return (old.replace(a, z) if inp.get("replace_all") else old.replace(a, z, 1)), old


def deny(reason: str) -> int:
    """The reason as JSON and on stderr; exit 2 blocks."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    print(reason, file=sys.stderr)
    return 2


def hook_breaches(event: dict, project: Project | None = None) -> list[str]:
    inp = event.get("tool_input") or {}
    if event.get("tool_name") not in ("Write", "Edit") or not inp.get("file_path"):
        return []
    path = Path(inp["file_path"])
    if (loc := locate(path, project)) is None:
        return []
    project, root, rel = loc
    if path.resolve() in {Path(f).resolve() for f in project.frozen}:
        return [f"BREVITY {path}: the hook's own checker and limits change only by a land"]
    b = load_budget(project.home, project.defaults)
    if matches(b, "no_hand_writes", root.key(rel)):
        return [f"BREVITY {root.key(rel)}: made by a script, never written by hand"]
    new, old = next_text(event["tool_name"], inp, path)
    return check_text(b, rel, new, old, root_ctx(b, root.folder, project), root, project)


def hook(stdin, project: Project | None = None) -> int:
    """Silent outside covered files; a breach, or any failure to judge, refuses."""
    try:
        found = hook_breaches(json.load(stdin), project)
    except Exception as e:  # fail closed
        return deny(f"BREVITY brevity_check.py could not judge this write ({type(e).__name__}: {e})")
    if not found:
        return 0
    return deny("\n".join(found[:8]) + f"\nLimits: {BUDGET} (one owner). Shrink the text or move it to its owner; "
                "never raise a limit.")


def session_start(stdin, project: Project | None = None) -> int:
    """In a project with limits, print its rules file into the context."""
    raw = stdin.read()
    loc = locate(Path((json.loads(raw) if raw.strip() else {}).get("cwd") or ".") / "_", project)
    if loc and loc[1].session and (rules := loc[0].home / load_budget(loc[0].home)["rules_file"]).is_file():
        print(read(rules))
    return 0


def git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def changes(name_status_z: str) -> list[tuple[str, str | None, str]]:
    """(status, path at base or None, path now) per file of `git diff --name-status -z`, every path whole."""
    f, out = name_status_z.split("\0"), []
    while len(f) > 1:
        st = f[0][:1]
        if st in "RC":
            out.append((st, f[1] if st == "R" else None, f[2]))
            f = f[3:]
        else:
            out.append((st, None if st == "A" else f[1], f[1]))
            f = f[2:]
    return out


def covered(b: dict, root: Root) -> list[Path]:
    """Every file of `root` a cap covers."""
    folder = root.folder
    ls = set(git(folder, "ls-files", "-z").stdout.split("\0")) if root.tracked else set()
    found = {p for c in b["caps"] if c.get("root", "") == root.name for p in folder.glob(c["glob"])
             if p.is_file() and ".git" not in p.parts and (len(ls) < 2 or p.relative_to(folder).as_posix() in ls)}
    return sorted(p for p in found if caps_for(b, p.relative_to(folder).as_posix(), root.name))


def base_text(top: Path, base: str, rel: str) -> str | None:
    shown = git(top, "show", f"{base}:{rel}")
    return shown.stdout if shown.returncode == 0 else None


def guard(top: Path, base: str, changed: list[str], g: Guard | None) -> list[str]:
    """A push changing a guarded file: the base's guard test passes on this tree."""
    if g is None or not {g.test, *g.files} & set(changed):
        return []
    if (test := base_text(top, base, g.test)) is None:
        return [f"BREVITY {base} has no {g.test} to judge this change"]
    r = subprocess.run([sys.executable, "-"], input=test, capture_output=True, encoding="utf-8", timeout=600,
                       env={**os.environ, "BREVITY_TREE": str(top), "PYTHONIOENCODING": "utf-8"})
    fails = [x for x in r.stdout.splitlines() if x.startswith("FAIL")] or [r.stderr.strip()[-300:]]
    return [] if r.returncode == 0 else [f"BREVITY {base}'s {g.test} fails on this tree: {x}" for x in fails]


def tree_limits(top: Path, base: str, root: Root, project: Project) -> dict | str:
    """A push's judge: its base's own limits, else the project's."""
    if not root.limits:
        return load_budget(project.home, project.defaults)
    was = base_text(top, base, BUDGET)
    if not (top / BUDGET).is_file():
        return f"BREVITY {BUDGET} deleted or renamed: the limits' own files stay" if was else ""
    return resolve(strict_json(was), project.defaults) if was else load_budget(top, project.defaults)


def tree_breaches(folder: Path, base: str, also: tuple = (), project: Project | None = None) -> list[str]:
    """The push step: changed covered files against `base` (every doc when the rules file changes)."""
    top = Path(git(folder, "rev-parse", "--show-toplevel").stdout.strip() or folder)
    project = project or Project(top, also=also)
    if (root := (project.finder(top / "_") or (None,))[0] if project.finder else Root("", top)) is None:
        return [f"BREVITY {folder}: no limits cover this tree"]
    b = tree_limits(top, base, replace(root, folder=top), project)
    if isinstance(b, str):
        return [b] if b else []
    diff = git(top, "diff", "--name-status", "-z", "-M", f"{base}...HEAD")
    if diff.returncode:
        return [f"BREVITY git diff {base}: {diff.stderr.strip()[-200:]}"]
    moved, g = changes(diff.stdout), project.guard if root.limits else None
    locked = (BUDGET, b["rules_file"], *((g.test, *g.files) if g else ())) if root.limits else ()
    out = [f"BREVITY {was} deleted or renamed: the limits' own files stay" for st, was, _ in moved
           if st in "DR" and was in locked]
    pairs = {to: was if was == to else None for st, was, to in moved if st != "D"}  # a moved file is new
    out += [f"BREVITY {to} added to a closed folder (git history is the archive)" for to, was in pairs.items()
            if was is None and matches(b, "closed", root.key(to))]
    if b["rules_file"] in pairs:
        pairs.update({p.relative_to(top).as_posix(): p.relative_to(top).as_posix()
                      for p in covered(b, replace(root, folder=top)) if p.suffix == ".md"})
    out += guard(top, base, [x for _, was, to in moved for x in (was, to)], g)
    texts = [base_text(top, base, b["rules_file"]), *(read(f) for f in dict.fromkeys(
        (top / b["rules_file"], project.home / b["rules_file"])) if f.is_file())]
    ctx = ctx_for(b, top, [t for t in texts if t is not None], (project.home, *project.also))
    for rel, was in sorted(pairs.items()):
        if (top / rel).is_file():
            out += check_text(b, rel, read(top / rel), base_text(top, base, was) if was else None, ctx, root, project)
    return out


def scan(b: dict, root: Path | None = None, also: tuple = (), project: Project | None = None) -> dict:
    """{key: (caps, measures)} of every covered file."""
    project, out = project or Project(root, also=also), {}
    for r in project.covered():
        ctx = root_ctx(b, r.folder, project)
        for p in covered(b, r):
            rel = p.relative_to(r.folder).as_posix()
            out[r.key(rel)] = (caps_for(b, rel, r.name), measure(read(p), caps_for(b, rel, r.name), ctx))
    return out


def session_breaches(b: dict, project: Project) -> list[str]:
    """The rules every session loads against `session_rules`."""
    if "session_rules" not in b:
        return []
    docs = [project.home / b["rules_file"]] + [r.folder / rel for r, rel in map(project.split, b.get(
        "session_docs", [])) if r]
    n = sum(len(rule_parts(read(d))[0]) for d in docs if d.is_file())
    if n <= b["session_rules"]:
        return []
    return [f"BREVITY session rules {n} > {b['session_rules']} ({b['rules_file']}, {', '.join(b['session_docs'])}): "
            "merge rules, never raise the cap"]


def totals_breaches(b: dict, project: Project) -> list[str]:
    """Stray copies, log sizes (`<name>_max_bytes`), live notes words, session rules."""
    home = project.home
    copies = sorted({p.relative_to(home).as_posix() for g in project.copy_globs for p in home.glob(g)})
    out = [f"BREVITY copies {len(copies)} > 0 ({', '.join(copies[:3])}): delete them, git history keeps them"] \
        if copies else []
    for k in (k for k in b if k.endswith("_max_bytes")):
        name = k.removesuffix("_max_bytes")
        f = b.get(f"{name}_file") or f"state/{name.replace('_', '-')}.jsonl"
        if (home / f).exists() and (home / f).stat().st_size > b[k]:
            out.append(f"BREVITY {f} bytes {(home / f).stat().st_size} > {b[k]}")
    notes = home / "notes"
    live = sum(len(read(p).split()) for p in notes.rglob("*.md") if "archive" not in p.relative_to(notes).parts) \
        if "live_notes_words" in b and notes.is_dir() else 0
    out += [f"BREVITY notes/ live-words {live} > {b['live_notes_words']}"] if live > b.get("live_notes_words", live) else []
    return out + session_breaches(b, project)


def breaches(root: Path | None = None, also: tuple = (), project: Project | None = None) -> list[str]:
    project = project or Project(root, also=also)
    b = load_budget(project.home, project.defaults)
    out = [x for key, (caps, now) in scan(b, project=project).items()
           for x in judge(key, now, caps, b["ratchet"].get(key, {}), None)]
    return out + totals_breaches(b, project)


def gone(b: dict, project: Project, key: str) -> bool:
    """Uncovered now, or in none of its root's checkouts; a root not present here keeps its entries."""
    root, rel = project.split(key)
    if root is None:
        return False
    return not caps_for(b, rel, root.name) or not any((d / rel).is_file() for d in (root.folder, *root.elsewhere))


def tighten(root: Path | None = None, project: Project | None = None) -> int:
    """Lower each ratchet value to today's; drop values within their cap and the files that are gone. An old flat
    file is rewritten in the caps format."""
    project = project or Project(root)
    if not (p := project.home / BUDGET).is_file():
        return 0
    b = load_budget(project.home, project.defaults)
    now, changed = scan(b, project=project), 0
    for key, listed in list(b["ratchet"].items()):
        if key not in now:
            if gone(b, project, key):
                changed += len(listed)
                del b["ratchet"][key]
            continue
        caps, m = now[key]
        for k in list(listed):
            cap, v = cap_of(caps, k), m.get(k, 0)
            if cap is None or v <= cap or v < listed[k]:
                changed += 1
                listed[k] = v
                if cap is None or v <= cap:
                    del listed[k]
        if not listed:
            del b["ratchet"][key]
    p.write_text(json.dumps(b, indent=1) + "\n", encoding="utf-8")
    return changed


def main(argv: list[str], project: Project | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    for flag in ("--hook", "--session-start", "--tighten"):
        mode.add_argument(flag, action="store_true")
    mode.add_argument("--tree", type=Path)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--also", type=Path, action="append", default=[], help="another folder a doc's \"read X\" may name")
    a = ap.parse_args(argv)
    if a.hook or a.session_start:
        sys.stdin.reconfigure(encoding="utf-8")
        return hook(sys.stdin, project) if a.hook else session_start(sys.stdin, project)
    whole = project or Project(a.root.resolve(), also=tuple(a.also))
    if a.tighten:
        print(f"tightened {tighten(project=whole)} ratchet values")
        return 0
    found = tree_breaches(a.tree, a.base, tuple(a.also), project) if a.tree else breaches(project=whole)
    print("\n".join(found) if found else "BREVITY OK")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
