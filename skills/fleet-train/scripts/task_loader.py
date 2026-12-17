"""Task loader of the landing cycle: which packets a session may claim. Plan format and rules: CYCLE.md "Task loader".

    py -3 task_loader.py --plan PLAN.md --state loader.json [--repo R --gate-dir DIR]   # prints the Listing JSON
    py -3 task_loader.py --plan PLAN.md --check [--repo R --gate-dir DIR]               # exit 1 on a refusal"""
from __future__ import annotations

import argparse, json, re, subprocess, sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

sys.path.append(str(Path(__file__).resolve().parents[2] / "overhaul-build" / "scripts"))  # the one bootstrap: skills' shared code
import fntable  # noqa: E402  overhaul-build's one row splitter

GATE, ONE_OFF = "gate", "one-off"
_ID = re.compile(r"[A-Za-z][\w./-]*")


def area_within(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/")


@dataclass(frozen=True)
class Footprint:
    task: str
    areas: frozenset = frozenset()
    deps: tuple = ()
    source: str = ""  # where its areas were read
    klass: str = ""
    gate: str = ""
    absorbs: tuple = ()
    manager: str = ""  # does it instead of a session

    def overlap(self, other: "Footprint", groups: dict | None = None) -> frozenset:
        """Shared areas (or groups): equal, or the inner key of a nested pair."""
        g = groups or {}
        mine, theirs = {g.get(a, a) for a in self.areas}, {g.get(a, a) for a in other.areas}
        return frozenset(a if area_within(a, b) else b for a in mine for b in theirs
                         if area_within(a, b) or area_within(b, a))


@dataclass(frozen=True)
class ClassPlan:
    classes: dict = field(default_factory=dict)  # class id -> frozenset of gate names
    groups: dict = field(default_factory=dict)  # area -> group
    packets: tuple = ()  # Footprints in plan order
    one_offs: frozenset | None = None  # None: no one-off table
    counters: frozenset | None = None  # gates main must declare; None: all
    exempt: frozenset = frozenset()  # classes the rule passes

    @property
    def gate_packets(self) -> tuple:
        return tuple(p.task for p in self.packets if p.klass == GATE)


@dataclass
class Listing:
    listed: list = field(default_factory=list)  # claimable now, plus claimed packets (a claim is never displaced)
    held: dict = field(default_factory=dict)  # packet -> why it is not listed
    release: list = field(default_factory=list)  # claims to drop: their push is on the published base
    unknown: list = field(default_factory=list)  # packets with no areas: overlap nothing, logged


def _cells(line: str) -> list:
    return [c.strip("`") for c in fntable.cells(line.strip())]


def tables(text: str) -> list:
    """[(header cells lower-cased, [row cell lists])] of every Markdown table in text."""
    out, lines = [], text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            head, rows, i = [c.lower() for c in _cells(lines[i])], [], i + 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            out.append((head, rows))
        else:
            i += 1
    return out


def _ids(cell: str, own: str = "") -> tuple:
    return tuple(dict.fromkeys(t for t in _ID.findall(cell) if t != own and t != "-"))


def read_plan(text: str) -> ClassPlan:
    classes, groups, packets = {}, {}, []
    for head, rows in tables(text):
        cols = set(head)
        for r in rows:
            row = dict(zip(head, r + [""] * (len(head) - len(r))))
            if {"id", "areas", "class"} <= cols:
                t = row["id"]
                areas = frozenset(_ids(row["areas"]))
                packets.append(Footprint(t, areas, _ids(row.get("deps", ""), t), "areas" if areas else "", row["class"],
                                         row.get("gate", "").strip(" -"), _ids(row.get("replaces", ""), t),
                                         row.get("manager", "").strip(" -")))
            elif {"class", "gates"} <= cols:
                classes[row["class"]] = frozenset(_ids(row["gates"]))
            elif {"area", "group"} <= cols:
                groups[row["area"]] = row["group"]
    return ClassPlan(classes, groups, tuple(packets))


def class_refusal(fp: Footprint, plan: ClassPlan, on_main: Callable[[str], bool]) -> str:
    """Why the packet's own class and gate cells refuse it, or ""."""
    gate = fp.gate.strip(" -")
    if fp.klass in plan.exempt:
        return ""
    if not fp.klass:
        return ("no class cell: fix by class (CYCLE.md); listed only while a session holds it, and the class packet "
                "whose `replaces` names it absorbs the rest")
    if fp.klass == ONE_OFF:
        if plan.one_offs is not None and fp.task not in plan.one_offs:
            return "class one-off outside the plan's one-off table"
        return "" if gate else "a one-off must name its regression test or check in its gate cell"
    if fp.klass == GATE:
        if plan.gate_packets[:1] != (fp.task,):
            return f"class gate belongs to the plan's one gate packet ({', '.join(plan.gate_packets[:1]) or 'none'})"
        return "" if gate else "the gate packet must name its mechanism in its gate cell"
    if fp.klass not in plan.classes:
        return f"class {fp.klass!r} is none of the plan's classes ({', '.join(sorted(plan.classes))}), gate, one-off"
    if not (named := plan.classes[fp.klass] & set(_ids(gate))):
        gates = ", ".join(sorted(plan.classes[fp.klass])) or "none"
        return f"its gate cell names none of class {fp.klass}'s gates ({gates})"
    delivered = any(d in plan.gate_packets for d in fp.deps)
    checked = named if plan.counters is None else named & plan.counters
    missing = sorted(g for g in checked if not delivered and not on_main(g))
    return f"gate counter {', '.join(missing)} is not on main and no packet in its deps delivers it" if missing else ""


def class_problems(plan: ClassPlan, open_ids: list, on_main: Callable[[str], bool], fps: dict | None = None) -> dict:
    """{open packet: why refused}: its cells, or a later packet of one class on a shared group (unless deps link them).
    `fps`: {id: Footprint} read elsewhere; default the plan's."""
    fps = {p.task: p for p in plan.packets} if fps is None else fps
    out = {t: why for t in open_ids if t in fps and (why := class_refusal(fps[t], plan, on_main))}
    seen = []
    for t in open_ids:
        fp = fps.get(t)
        if fp is None or fp.klass not in plan.classes:
            continue
        for o in seen:
            common = fp.overlap(o, plan.groups) if o.klass == fp.klass else set()
            if common and t not in o.deps and o.task not in fp.deps:
                out.setdefault(t, f"duplicate class {fp.klass} in {', '.join(sorted(common))} with {o.task}")
                break
        seen.append(fp)
    return out


def lease_order(tasks: list, fps: dict, previous: set, order: list) -> list:
    """Gate packet, the last publish's packets (never displaced), then `order`."""
    rank = {t: i for i, t in enumerate(order)}
    return sorted(tasks, key=lambda t: (fps[t].klass != GATE, t not in previous, rank.get(t, len(rank)), t))


def held_why(fp: Footprint, refused: dict, done: set, flying: set) -> str:
    waits = [*(d for d in fp.deps if d not in done), *(a for a in fp.absorbs if a in flying)]
    if fp.manager:
        return f"manager-owned ({fp.manager}): the manager does it, never a fleet session"
    if fp.task in refused:
        return refused[fp.task]
    return "waits for " + ", ".join(dict.fromkeys(waits)) if waits else ""


def listing(plan: ClassPlan, claimed: set, unbased: set, done: set, previous: set,
            on_main: Callable[[str], bool]) -> Listing:
    """`done` = pushes the published base holds: not in flight, claims released. Lease order: gate packet, the last
    publish's packets, plan order."""
    fps = {p.task: p for p in plan.packets}
    order = [p.task for p in plan.packets]
    flying = (set(claimed) - set(done)) | set(unbased)
    out = Listing(release=sorted(set(claimed) & set(done) - set(unbased)))
    open_ids = [t for t in order if t not in done]
    refused = {t: w for t, w in class_problems(plan, open_ids, on_main).items() if t not in flying}
    leased = [fps[t] for t in order if t in flying]
    out.listed = [t for t in order if t in flying and t in claimed]
    for t in lease_order([t for t in open_ids if t not in flying], fps, previous, order):
        fp = fps[t]
        hit = next(((o.task, s) for o in leased if (s := fp.overlap(o))), None)
        if why := held_why(fp, refused, set(done), flying):
            out.held[t] = why
        elif hit:
            out.held[t] = f"overlaps {hit[0]} ({', '.join(sorted(hit[1]))})"
        else:
            out.listed.append(t)
            leased.append(fp)
    out.unknown = sorted(t for t in open_ids if not fps[t].areas)
    return out


def git_on_main(repo: str, gate_dir: str) -> Callable[[str], bool]:
    """True when main's gate_dir names the gate as a word; a failed grep raises (no verdict is no pass)."""
    def on_main(name: str) -> bool:
        r = subprocess.run(["git", "-C", repo, "grep", "-q", "-w", "-F", name, "main", "--", gate_dir],
                           capture_output=True, text=True)
        if r.returncode > 1:
            raise RuntimeError(f"git grep {name} failed: {r.stderr.strip()[-200:]}")
        return r.returncode == 0
    return on_main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", required=True)
    ap.add_argument("--state")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--gate-dir", default=".", help="where main declares its gates (counters, owner names)")
    ap.add_argument("--check", action="store_true", help="refuse the plan if any packet fails the class check")
    a = ap.parse_args(argv)
    plan = read_plan(Path(a.plan).read_text(encoding="utf-8"))
    on_main = git_on_main(a.repo, a.gate_dir)
    if a.check:
        bad = class_problems(plan, [p.task for p in plan.packets], on_main)
        print("\n".join(f"{t}: {w}" for t, w in bad.items()) or f"PLAN OK {len(plan.packets)} packets")
        return 1 if bad else 0
    st = json.loads(Path(a.state).read_text(encoding="utf-8")) if a.state else {}
    res = listing(plan, set(st.get("claimed", [])), set(st.get("unbased", [])), set(st.get("done", [])),
                  set(st.get("previous", [])), on_main)
    print(json.dumps(asdict(res), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
