"""Main-red acceptance tests: an unowned failing test red alone on main is quarantined with a fix request (Healed),
a test flaky in a verifier gate likewise (flaky()); past CAP, MainBroken pauses the train. Functions take the harness
module `h` (tests pass a fake); its Settings are h.QUARANTINE.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CAP = 3
RECHECK_SECS = 2 * 3600  # a red test can cost 900 s a run
KNOWN = "accept-known-red.json"  # {test: reason str | entry dict}
FLAKY = "flaky"  # an entry's kind (flaky())
BASELINE = "accept-main-baseline.json"  # {"sha", "red": {test: tail}, "green": [test]}
CHECKS = "quarantine-checks.json"  # {test: ts}
BROKEN = "main-broken.json"
TAIL = 1500


@dataclass(frozen=True)
class Settings:
    """A host's h.QUARANTINE; the defaults are the train's."""
    no_verdict: tuple = ()  # no-verdict run_alone tails besides h.BUILD_FAILED
    stamped: bool = False  # BASELINE through h.load_checked/h.save_checked
    on_known: Callable | None = None  # on_known(h): after new entries, and first in release


def settings(h) -> Settings:
    return h.QUARANTINE


def known_changed(h) -> None:
    """Settings.on_known."""
    if (hook := settings(h).on_known) is not None:
        hook(h)


class MainBroken(Exception):
    """More than CAP tests red on main: a human fix of main is needed."""


def stem(test: str) -> str:
    return Path(test.split("::")[0]).stem


def request_path(h, test: str) -> Path:
    return h.HOME / "notes" / "requests" / f"fix-test-{stem(test)}.md"


REQUEST_MIN_AGE = 600  # its writer may be starting it
REQUEST_OWNED = ("split-",)  # prefixes another alarm owns


def open_requests(h, now: float, min_age: float = REQUEST_MIN_AGE) -> list:
    """notes/requests/*.md older than min_age that no other alarm owns (done ones move to notes/archive/)."""
    out = []
    for p in sorted((h.HOME / "notes" / "requests").glob("*.md")):
        if p.name.startswith(REQUEST_OWNED + ("_", "README")) or now - p.stat().st_mtime < min_age:
            continue
        out.append(p)
    return out


def unowned(fails, rows: dict, ids) -> list:
    """Failing tests no batch row owns."""
    own = {t for i in ids for t in rows.get(i, {}).get("tests", [])}
    return sorted({t for t in fails if "::" in t and t not in own})


def on_main(h, test: str, base: str | None = None) -> bool:
    """A test file only the batch adds is its own test, never quarantined."""
    return h.git("cat-file", "-e", f"{base or h.BASE_REF}:{test.split('::')[0]}", check=False).returncode == 0


def main_baseline(h, tests, base: str | None = None) -> tuple:
    """({test: tail} red alone at base, {test: tail} no verdict, never cached)."""
    s, sha = settings(h), h.git("rev-parse", base or h.BASE_REF).stdout.strip()
    code, cache = h.load_checked(BASELINE, {}) if s.stamped else ("", h.load(BASELINE, {}))
    if cache.get("sha") != sha:
        cache = {"sha": sha, "red": {}, "green": []}
    todo = [t for t in tests if t not in cache["red"] and t not in cache["green"]]
    if todo:
        with h.at_main(base) if base else h.at_main():
            red = h.run_alone(todo)
        none = {t: red[t][-TAIL:] for t in todo if t in red and red[t].startswith((h.BUILD_FAILED, *s.no_verdict))}
        cache["red"].update({t: red[t][-TAIL:] for t in todo if t in red and t not in none})
        cache["green"] = sorted(set(cache["green"]) | {t for t in todo if t not in red})
        h.save_checked(BASELINE, code, cache) if s.stamped else h.save(BASELINE, cache)
        h.event("main_baseline", sha=sha, tests=todo[:10], red=sorted(t for t in todo if t in red)[:10],
                no_verdict=len(none), build_failed=next((v for v in none.values() if v.startswith(h.BUILD_FAILED)), ""))
    else:
        none = {}
    return {t: cache["red"][t] for t in tests if t in cache["red"]}, none


@dataclass(frozen=True)
class Healed:
    """What one heal quarantined; falsy: nothing."""
    proven: frozenset = frozenset()

    def __bool__(self) -> bool:
        return bool(self.proven)

    def covers(self, fails) -> bool:
        """All failures proven main-red."""
        return bool(fails) and set(fails) <= self.proven


def heal(h, merged: list, rows: dict, fails, ids=None, *, base: str | None = None) -> Healed:
    """Quarantine unowned failing tests (`ids`: landing rows, None: merged's) red alone at base. MainBroken
    past CAP. Unbuilt: no verdict, left to blame."""
    ids = [q["row"] for q in merged] if ids is None else ids
    cand = [t for t in unowned(fails, rows, ids) if on_main(h, t, base)]
    known = h.known_red()
    red, _ = main_baseline(h, [t for t in cand if t not in known], base)
    if not red:
        return Healed()
    sha = h.git("rev-parse", base or h.BASE_REF).stdout.strip()
    why = f"red alone on main {sha[:10]} (batch {[q['row'] for q in merged][:6]})"
    enter(h, {t: ({"by": "train", "main": sha, "reason": why}, tail) for t, tail in red.items()}, sha, REQUEST,
          f"red on main {sha[:10]}: a human fix of main is needed")
    return Healed(frozenset(red))


def flaky(h, reasons: dict, sha: str, evidence: str = "") -> list:
    """Quarantine the new tests of `reasons` ({test: why}), red in the gate of `sha` with no push to
    blame (kind FLAKY). Returns them."""
    known = h.known_red()
    if new := {t: why for t, why in reasons.items() if t not in known}:
        entries = {t: ({"by": "verifier", "kind": FLAKY, "sha": sha, "reason": why}, evidence) for t, why in new.items()}
        enter(h, entries, sha, FLAKY_REQUEST, f"flaky in the gate of {sha[:10]}: a human fix of the tests is needed")
    return sorted(new)


def enter(h, entries: dict, sha: str, request: str, broken: str) -> None:
    """heal's and flaky's writer: each test joins KNOWN with its fix request (`request`: the template).
    Past CAP: the BROKEN pause and MainBroken (`broken`: why), nothing written."""
    known = h.known_red()
    if len(known) + len(entries) > CAP:
        h.save(BROKEN, {"t": h.iso(), "sha": sha, "quarantined": sorted(known), "red": sorted(entries)})
        h.event("quarantine_cap", sha=sha, quarantined=sorted(known), red=sorted(entries)[:10])
        raise MainBroken(f"{len(known)} quarantined + {len(entries)} more {broken}")
    with h.lock("state"):
        kr = h.load(KNOWN, {})
        for t, (fields, tail) in entries.items():
            kr[t] = {**fields, "since": h.iso(), "request": request_path(h, t).relative_to(h.HOME).as_posix(),
                     "evidence": tail[-TAIL:]}
        h.save(KNOWN, kr)
    known_changed(h)
    for t, (fields, tail) in entries.items():
        write_request(h, t, tail, sha, request)
        h.event("quarantine", test=t, sha=sha, request=request_path(h, t).name,
                entry_kind=fields.get("kind", "main-red"))


def is_flaky(entry) -> bool:
    """A KNOWN entry flaky() wrote."""
    return isinstance(entry, dict) and entry.get("kind") == FLAKY


def close_request(h, test: str) -> bool:
    """The test's request becomes .done; False if none."""
    if not (p := request_path(h, test)).exists():
        return False
    p.replace(p.with_name(p.name + ".done"))
    return True


def slow(h, tests: dict, sha: str) -> None:
    """Quarantine tests whose alone re-run hit its time cap ({test: tail}): no verdict, never red (slow-tests class)."""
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

Written by the land train {t} (quarantine.py). This acceptance test fails run ALONE on main {sha} (not any row's
fault), so the gate skips it (state/accept-known-red.json) until it passes on main again. Make the CODE pass inside the
gate's budget (900 s a test run; aim well under 120 s) and keep every assertion. Clean slot: `py -3 harness.py
clean-start --slot <N> --name fix-{stem}`; time `{name}` of `{file}` run alone; quality-check OK;
clean-submit. The train returns the test to the gate by itself once it passes alone on main
(event `unquarantine`, this file becomes .done): never edit state/accept-known-red.json by hand.

Failure on main (tail):
```
{tail}
```
"""

FLAKY_REQUEST = """# Fix request: {test}
> RULE ZERO: valuable, well made, clean, extensible code; never loosen a check (no timeout raise, no test weakening).

Written by the verifier {t} (quarantine.py). This test was red in the verifier's gate of {sha}, yet no push there can
have caused it (green run alone at that candidate, or red there with only pushes no test reads since a green main): it
is FLAKY, so the gate skips it (state/accept-known-red.json) and nothing was reverted. Find the nondeterminism (an input
derived from another run's timing, a race in the code under test, state shared between runs) and make the test or the
code deterministic; keep every assertion and every budget. A race in the product is a product bug: fix the code. Once
the fix has landed, rename this file to .md.done: the train then returns the test to the gate when it passes alone on
main (event `unquarantine`). Never edit state/accept-known-red.json by hand. Test: `{name}` of `{file}` (fix-{stem}).

Gate failure (tail):
```
{tail}
```
"""


def write_request(h, test: str, tail: str, sha: str, template: str = REQUEST) -> None:
    p = request_path(h, test)
    p.parent.mkdir(parents=True, exist_ok=True)
    file, name = test.split("::", 1)
    text = template.format(test=test, t=h.iso(), sha=sha[:10], stem=stem(test), file=file, name=name, tail=tail[-TAIL:])
    if p.exists():
        if test in p.read_text(encoding="utf-8"):
            return
        text = p.read_text(encoding="utf-8") + "\n" + text
    p.write_text(text, encoding="utf-8")


def release(h) -> list:
    """Release the quarantined tests now green alone on main; returns them. A flaky one once its request
    is closed."""
    known_changed(h)
    known = h.known_red()
    checks = h.load(CHECKS, {})
    due = [t for t in sorted(known) if h.now() - checks.get(t, 0) >= RECHECK_SECS
           and not (is_flaky(known[t]) and request_path(h, t).exists())]
    if not due:
        return []
    red, none = main_baseline(h, due)
    checks.update({t: h.now() for t in due})
    green = [t for t in due if t not in red and t not in none]
    with h.lock("state"):
        kr = h.load(KNOWN, {})
        for t in green:
            kr.pop(t, None)
            checks.pop(t, None)
        h.save(KNOWN, kr)
    h.save(CHECKS, {t: ts for t, ts in checks.items() if t in kr})
    for t in green:
        if not any(stem(k) == stem(t) for k in kr):
            close_request(h, t)
        h.event("unquarantine", test=t, sha=h.git("rev-parse", h.BASE_REF).stdout.strip())
    return green


def paused(h) -> bool:
    """True while a quarantine_cap pause holds: main unchanged and its tests not recovered."""
    b = h.load(BROKEN, None)
    if b is None:
        return False
    sha = h.git("rev-parse", h.BASE_REF).stdout.strip()
    if sha == b.get("sha") and not recovered(h, b):
        return True
    (h.ST / BROKEN).unlink(missing_ok=True)
    h.event("main_unpaused", was=b.get("sha"), sha=sha)
    return False


def recovered(h, b: dict) -> bool:
    """Every test behind the pause passes alone on main (uncached, at most every RECHECK_SECS)."""
    if h.now() - b.get("checked", 0) < RECHECK_SECS:
        return False
    tests = sorted(set(b.get("quarantined", [])) | set(b.get("red", [])))
    if not tests:
        return True
    with h.at_main():
        red = h.run_alone(tests)
    b["checked"] = h.now()
    h.save(BROKEN, b)
    return not red


FIX_PREFIX = "CLEAN-"  # fix rows (clean-submit): the only rows that can repair a red main


def train_queue(h, queue: list) -> list:
    """Rows the train may pick: only fix rows while a pause holds."""
    if not paused(h):
        return queue
    return [q for q in queue if q["row"].startswith(FIX_PREFIX)]


DISPATCH_RE = re.compile(r"^\s*([\w.-]+)\s*\|\s*\w+\s*\|\s*(\S+)\s*\|\s*(\w+)")


def fix_status(h, test: str) -> str:
    """Alarm text: the fix request or brief for `test`, and whether a DISPATCH.md lane works it."""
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
