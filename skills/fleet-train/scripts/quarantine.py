"""Main-red acceptance tests: an unowned failing test red alone on main is quarantined with a fix request (heal,
from the verifier's gate); past CAP, MainBroken: no verdict. Functions take the harness module `h` (tests pass a fake).
"""
from __future__ import annotations

import re
from pathlib import Path

CAP = 3
RECHECK_SECS = 2 * 3600  # a red test can cost 900 s a run
KNOWN = "accept-known-red.json"  # {test: reason str | entry dict}
BASELINE = "accept-main-baseline.json"  # {"sha", "red": {test: tail}, "green": [test]}
CHECKS = "quarantine-checks.json"  # {test: ts}
TAIL = 1500


class MainBroken(Exception):
    """More than CAP tests red on main: a human fix of main is needed (the verifier gives no verdict).

    tags: main broken, error, exception, quarantine, cap, red tests, main, no verdict, human fix, verifier, failure
    """


def stem(test: str) -> str:
    """tags: stem, test, name, file, path, split, basename, id, helper, quarantine, parse"""
    return Path(test.split("::")[0]).stem


def request_path(h, test: str) -> Path:
    """tags: request, path, fix request, notes, test, file, markdown, quarantine, location, stem, home"""
    return h.HOME / "notes" / "requests" / f"fix-test-{stem(test)}.md"


REQUEST_MIN_AGE = 600  # its writer may be starting it
REQUEST_OWNED = ("split-",)  # prefixes another alarm owns


def open_requests(h, now: float, min_age: float = REQUEST_MIN_AGE) -> list:
    """notes/requests/*.md older than min_age that no other alarm owns (done ones move to notes/archive/).

    tags: requests, open, notes, fix requests, age, alarm, glob, unowned, stale, list, archive, quarantine
    """
    out = []
    for p in sorted((h.HOME / "notes" / "requests").glob("*.md")):
        if p.name.startswith(REQUEST_OWNED + ("_", "README")) or now - p.stat().st_mtime < min_age:
            continue
        out.append(p)
    return out


def unowned(fails, rows: dict, ids) -> list:
    """Failing tests no batch row owns.

    tags: unowned, failing tests, rows, owner, batch, filter, tests, acceptance, ids, not owned, quarantine
    """
    own = {t for i in ids for t in rows.get(i, {}).get("tests", [])}
    return sorted({t for t in fails if "::" in t and t not in own})


def on_main(h, test: str) -> bool:
    """A test file only the batch adds is its own test, never quarantined.

    tags: on main, test file, git cat file, base ref, exists, added by batch, own test, check, quarantine, tracked
    """
    return h.git("cat-file", "-e", f"{h.BASE_REF}:{test.split('::')[0]}", check=False).returncode == 0


def main_baseline(h, tests) -> tuple:
    """({test: tail} red alone on main, {test: tail} unbuilt there: no verdict, never cached).

    tags: baseline, main, red alone, run alone, cache, sha, unbuilt, build failed, tests, quarantine, green, event
    """
    sha = h.git("rev-parse", h.BASE_REF).stdout.strip()
    cache = h.load(BASELINE, {})
    if cache.get("sha") != sha:
        cache = {"sha": sha, "red": {}, "green": []}
    todo = [t for t in tests if t not in cache["red"] and t not in cache["green"]]
    if todo:
        with h.at_main():
            red = h.run_alone(todo)
        # a build failure is no verdict: never cached
        unbuilt = {t: red[t][-TAIL:] for t in todo if t in red and red[t].startswith(h.BUILD_FAILED)}
        cache["red"].update({t: red[t][-TAIL:] for t in todo if t in red and t not in unbuilt})
        cache["green"] = sorted(set(cache["green"]) | {t for t in todo if t not in red})
        h.save(BASELINE, cache)
        h.event("main_baseline", sha=sha, tests=todo[:10], red=sorted(t for t in todo if t in red)[:10], unbuilt=len(unbuilt))
    else:
        unbuilt = {}
    return {t: cache["red"][t] for t in tests if t in cache["red"]}, unbuilt


def heal(h, rows: dict, fails, cause: str, ids=()) -> frozenset:
    """Quarantine and return the failing tests no `ids` row owns that are red alone on BASE_REF; MainBroken past CAP.

    tags: heal, quarantine, red tests, main, unowned, known red, cap, main broken, fix request, verifier, baseline, record
    """
    cand = [t for t in unowned(fails, rows, ids) if on_main(h, t)]
    known = h.known_red()
    red, _ = main_baseline(h, [t for t in cand if t not in known])
    if not red:
        return frozenset()
    if len(known) + len(red) > CAP:
        sha = h.git("rev-parse", h.BASE_REF).stdout.strip()
        h.event("quarantine_cap", sha=sha, quarantined=sorted(known), red=sorted(red)[:10])
        raise MainBroken(f"{len(known)} quarantined + {len(red)} more red on main {sha[:10]}: a human fix of main is needed")
    sha = h.git("rev-parse", h.BASE_REF).stdout.strip()
    with h.lock("state"):
        kr = h.load(KNOWN, {})
        for t, tail in red.items():
            req = request_path(h, t)
            kr[t] = {"by": "verifier", "since": h.iso(), "main": sha, "request": req.relative_to(h.HOME).as_posix(),
                     "reason": f"red alone on main {sha[:10]} ({cause})", "evidence": tail}
        h.save(KNOWN, kr)
    for t, tail in red.items():
        write_request(h, t, tail, sha)
        h.event("quarantine", test=t, sha=sha, request=request_path(h, t).name)
    return frozenset(red)


def slow(h, tests: dict, sha: str) -> None:
    """Quarantine tests whose alone re-run hit its time cap ({test: tail}): no verdict, never red (slow-tests class).

    tags: slow, quarantine, time cap, alone re-run, no verdict, known red, fix request, tests, state lock, record, event
    """
    if not tests:
        return
    with h.lock("state"):
        kr = h.load(KNOWN, {})
        for t, tail in tests.items():
            kr.setdefault(t, {"by": "time-cap", "since": h.iso(), "main": sha, "evidence": tail,
                              "request": request_path(h, t).relative_to(h.HOME).as_posix(),
                              "reason": f"alone re-run hit its time cap at {sha[:10]}: no verdict (class slow tests)"})
        h.save(KNOWN, kr)
    for t, tail in tests.items():
        write_request(h, t, tail, sha)
        h.event("quarantine_slow", test=t, sha=sha)


REQUEST = """# Fix request: {test}
> RULE ZERO: valuable, well made, clean, extensible code; never loosen a check (no timeout raise, no test weakening).

Written by the verifier's gate {t} (quarantine.py). This acceptance test fails run ALONE on main {sha} (not any row's
fault), so the gate skips it (state/accept-known-red.json) until it passes on main again. Make the CODE pass inside the
gate's budget (900 s a test run; aim well under 120 s) and keep every assertion. Clean slot: `py -3 harness.py
clean-start --slot <N> --name fix-{stem}`; time `{name}` of `{file}` run alone; quality-check OK;
`bash push.sh <N> fix-{stem}`. quarantine.release returns the test to the gate once it passes alone on main
(event `unquarantine`, this file becomes .done): never edit state/accept-known-red.json by hand.

Failure on main (tail):
```
{tail}
```
"""


def write_request(h, test: str, tail: str, sha: str) -> None:
    """tags: write, request, fix request, note, markdown, quarantine, test, tail, template, file, append, failing test"""
    p = request_path(h, test)
    p.parent.mkdir(parents=True, exist_ok=True)
    file, name = test.split("::", 1)
    text = REQUEST.format(test=test, t=h.iso(), sha=sha[:10], stem=stem(test), file=file, name=name, tail=tail[-TAIL:])
    if p.exists():
        if test in p.read_text(encoding="utf-8"):
            return
        text = p.read_text(encoding="utf-8") + "\n" + text
    p.write_text(text, encoding="utf-8")


def release(h) -> list:
    """Release the quarantined tests now green alone on main; returns them.

    tags: release, unquarantine, green, recheck, known red, main baseline, request done, quarantine, event, lock, interval
    """
    known = h.known_red()
    checks = h.load(CHECKS, {})
    due = [t for t in sorted(known) if h.now() - checks.get(t, 0) >= RECHECK_SECS]
    if not due:
        return []
    red, unbuilt = main_baseline(h, due)
    checks.update({t: h.now() for t in due})
    green = [t for t in due if t not in red and t not in unbuilt]
    with h.lock("state"):
        kr = h.load(KNOWN, {})
        for t in green:
            kr.pop(t, None)
            checks.pop(t, None)
        h.save(KNOWN, kr)
    h.save(CHECKS, {t: ts for t, ts in checks.items() if t in kr})
    for t in green:
        p = request_path(h, t)
        if p.exists() and not any(stem(k) == stem(t) for k in kr):
            p.replace(p.with_name(p.name + ".done"))
        h.event("unquarantine", test=t, sha=h.git("rev-parse", h.BASE_REF).stdout.strip())
    return green


FIX_PREFIX = "CLEAN-"  # fix rows (clean-start): the only rows that can repair a red main


DISPATCH_RE = re.compile(r"^\s*([\w.-]+)\s*\|\s*\w+\s*\|\s*(\S+)\s*\|\s*(\w+)")


def fix_status(h, test: str) -> str:
    """Alarm text: the fix request or brief for `test`, and whether a DISPATCH.md lane works it.

    tags: fix status, alarm, fix request, brief, dispatch, lane, quarantine, red test, parse, notes, worker, report
    """
    rel = request_path(h, test).relative_to(h.HOME).as_posix()
    briefs = {rel} | set(re.findall(r"notes/(?:briefs|requests)/[\w.-]+\.md", str(h.known_red().get(test, ""))))
    disp = h.HOME / "notes" / "DISPATCH.md"
    lanes = []
    for line in (disp.read_text(encoding="utf-8", errors="replace").splitlines() if disp.exists() else []):
        m = DISPATCH_RE.match(line)
        brief = h.HOME / m.group(2) if m else None
        if m and (m.group(2) in briefs or (brief.is_file() and stem(test) in brief.read_text(encoding="utf-8", errors="replace"))):
            lanes.append((m.group(1), m.group(3)))
    if any(st != "done" for _, st in lanes):
        return f"fix worked by {[ln for ln, st in lanes if st != 'done'][0]}"
    if lanes:
        return f"fix lane {lanes[-1][0]} done but the test is still red on main: brief a new approach"
    have = sorted(b for b in briefs if (h.HOME / b).is_file())
    return f"fix brief {have[0]} NOT dispatched: launch one fix agent from it (add its DISPATCH.md line)" if have else \
        f"NO fix request: write {rel} and launch one fix agent"
