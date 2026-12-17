"""packet_check.py: one unit = one function, sized to one agent (overhaul-build R9 and F7). Two modes:

  py -3 packet_check.py brief <brief.md> [--repo <repo>] [--budget 60000]
      The dispatcher runs it on every brief it writes and drops any brief that fails. Required reading = the brief +
      every file named on its `Read:` lines (INDEX.md files, the owner files it edits); tokens ~ bytes / 4.
      Over budget: the plan must split the unit (F394a, F394b), never a bigger agent.
  py -3 packet_check.py diff <brief.md> [--repo <repo>] [--base origin/main]
      The check CLI and the gate's solo pre-check run it on every PR. Every changed file matches a glob on the
      brief's `Allowed:` line, and changed lines (added + removed, tests included) stay under its `Lines:` cap
      (default 300). (The PR's base being main is checked by the gate pre-check and land-keeper.)
  A build brief (build-*.md, agent-tools AT1) instead needs Read, Allowed and Lines lines of `<repo>:<path>` entries,
      its Read line naming harness:notes/briefs/_HEADER.md and harness:RULES.md; `--root <repo>=<dir>` finds them.
  py -3 feasibility.py packet <brief> [--embed] --trace <events.jsonl> [--root <repo>=<dir>]...
      The brief's frozen Packet (files, tests, the exact test command, size caps); --embed writes its block and a
      `Packet: <hash>` line under the title (packet_hash, the one hash the Agent gate recomputes).
Exit 0 pass, 1 fail with one line per breach.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Protocol

HEADER_READS = ("harness:notes/briefs/_HEADER.md", "harness:RULES.md")
BLOCK = ("<!-- packet -->", "<!-- /packet -->")


def field(text, name):
    vals = []
    for m in re.finditer(rf"^{name}:\s*(.+)$", text, re.M | re.I):
        vals += [v.strip().strip("`") for v in re.split(r"[,\s]+", m.group(1)) if v.strip().strip("`")]
    return vals


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, errors="replace").stdout


def brief_mode(path, repo, budget, roots=None):
    text = open(path, encoding="utf-8", errors="replace").read()
    build = os.path.basename(path).startswith("build-")
    total, bad = len(text.encode()), h_problems(bare(text)) if build else []
    for f in field(text, "Read"):
        p = located(f, roots or {}) if build else os.path.join(repo, f)
        if p and os.path.isfile(p):
            total += os.path.getsize(p)
        else:
            bad.append(f"Read file missing: {f}")
    tokens = total // 4
    if tokens > budget:
        bad.append(f"required reading {tokens} tokens > budget {budget}: split the unit in the plan")
    if not build and not field(text, "Allowed"):
        bad.append("no Allowed: line")
    if not build and not re.search(r"^Test:\s*\S+::\S+", text, re.M):
        bad.append("no Test: <file>::<test> line")
    return bad, f"reading {tokens} tokens of {budget}"


def diff_mode(path, repo, base):
    text = open(path, encoding="utf-8", errors="replace").read()
    allowed = field(text, "Allowed")
    cap = int((field(text, "Lines") or ["300"])[0])
    names = [n for n in git(repo, "diff", "--name-only", f"{base}...HEAD").splitlines() if n.strip()]
    bad = [f"outside Allowed: {n}" for n in names if not any(fnmatch.fnmatch(n, g) for g in allowed)]
    changed = 0
    for line in git(repo, "diff", "--numstat", f"{base}...HEAD").splitlines():
        a, d = (line.split("\t") + ["0", "0"])[:2]
        changed += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    if changed > cap:
        bad.append(f"{changed} changed lines > cap {cap}: the plan splits the unit")
    return bad, f"{len(names)} files, {changed} lines of {cap}"


# ---- the packet (agent-tools AT1): one frozen model, one hash, one embed ----------------------------------------------
class PacketRefused(ValueError):
    """A packet that cannot be built whole; the message is the reason."""


@dataclass(frozen=True)
class Edit:
    file: str
    after: str
    what: str


@dataclass(frozen=True)
class Helper:
    ref: str
    signature: str


@dataclass(frozen=True)
class AgentPart:
    """The feasibility agent's work packet (feasibility.norm_packet's cached dict)."""
    edits: tuple[Edit, ...]
    implement: tuple[str, ...]
    helpers: tuple[Helper, ...]
    test: str

    @classmethod
    def of(cls, d: Mapping) -> AgentPart | None:
        if not d:
            return None
        return cls(tuple(Edit(**e) for e in d["edits"]), tuple(d["implement"]),
                   tuple(Helper(**h) for h in d["helpers"]), d["test"])


@dataclass(frozen=True)
class Dep:
    """A dep row, its state (stack.states, the one dep walk) and its stub items (TG1 `repo:path:label` ids)."""
    id: str
    status: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class Cap:
    """A file's size cap and its size today, in lines."""
    path: str
    limit: int
    size: int


@dataclass(frozen=True)
class Packet:
    """What a builder starts from: the deterministic part and, when checked, the agent's."""
    id: str
    files: tuple[str, ...]
    upstream: tuple[Dep, ...]
    tests: tuple[str, ...]
    command: str
    caps: tuple[Cap, ...]
    read: tuple[str, ...] = ()
    lines: int | None = None
    agent: AgentPart | None = None

    def text(self) -> str:
        out = [f"## Packet {self.id}", "Files: " + ", ".join(self.files)]
        out += ["Read: " + ", ".join(self.read)] if self.read else []
        out += [f"Lines: {self.lines}"] if self.lines is not None else []
        out += [f"Dep {d.id} {d.status}: " + (", ".join(d.items) or "no stub items") for d in self.upstream]
        out += ["Tests: " + (", ".join(self.tests) or "none"), f"Test command: `{self.command}`"]
        out += [f"Cap {c.path}: limit {c.limit}, size {c.size}" for c in self.caps]
        return "\n".join(out) + "\n"


class StubSource(Protocol):
    """A row's stub items as TG1 ids. SEAM(PB3): index_api.items_by_row's StubIndex.of(row) fills it."""
    def items(self, row: str) -> tuple[str, ...]: ...


class TestPlan(Protocol):
    """The exact command that runs these tests (AT2's `land.py test --plan`)."""
    def command(self, tests: Sequence[str]) -> str: ...


class CapSource(Protocol):
    """Size caps of paths; the engine defines it, fleet-train fills it (`brevity_check.py caps`), never imported."""
    def caps(self, paths: Sequence[str]) -> tuple[Cap, ...]: ...


def json_out(argv: Sequence[str], what: str) -> object:
    r = subprocess.run(list(argv), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise PacketRefused(f"{what} exit {r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}")
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise PacketRefused(f"{what} printed no JSON: {e}") from e


@dataclass(frozen=True)
class LandPlan:
    """SEAM(AT2): `land.py test --plan --json -- <tests>`, whose `command` is the exact test command."""
    argv: tuple[str, ...]

    def command(self, tests: Sequence[str]) -> str:
        doc = json_out([*self.argv, "--", *tests], "test --plan")
        if not isinstance(doc, dict) or not str(doc.get("command") or "").strip():
            raise PacketRefused("test --plan gave no command")
        return str(doc["command"]).strip()


@dataclass(frozen=True)
class CommandCaps:
    """A CapSource run as a child: `<argv> --paths <p>... --json` printing [{path, limit, size}]."""
    argv: tuple[str, ...]

    def caps(self, paths: Sequence[str]) -> tuple[Cap, ...]:
        doc = json_out([*self.argv, "--paths", *paths, "--json"], "caps")
        if not isinstance(doc, list):
            raise PacketRefused("caps printed no list")
        return tuple(Cap(str(c["path"]), int(c["limit"]), int(c["size"])) for c in doc)


def row_packet(rid: str, deps: Mapping[str, str], files: Sequence[str],
               tests: Sequence[str], src: tuple[StubSource, TestPlan, CapSource], agent: Mapping | None = None) -> Packet:
    """A FUNCTIONS row's packet: files cell plus files_extra, each dep ({dep: stack.DepState}) with its stub items,
    the exact command and caps; whole with the feasibility agent off (agent None)."""
    stubs, plan, caps = src
    fs = tuple(dict.fromkeys(files))
    return Packet(rid, fs, tuple(Dep(d, str(s), tuple(stubs.items(d))) for d, s in deps.items()), tuple(tests),
                  plan.command(tests), tuple(caps.caps(fs)), agent=AgentPart.of(agent or {}))


def repo_path(entry: str) -> tuple[str, str]:
    """SEAM(TG13p): write_guard's RepoPath(repo, path) parse; until it lands, the `<repo>:<path>` split it defines."""
    repo, sep, path = entry.partition(":")
    if not sep or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo) or not path or ":" in path:
        raise PacketRefused(f"`{entry}` is not `<repo>:<path>`")
    return repo, path


def h_problems(text: str) -> list[str]:
    """Why a build brief cannot carry a packet: a missing Read, Allowed or Lines line, an entry that is no
    `<repo>:<path>`, or a Read line without _HEADER.md and RULES.md."""
    bad = [f"no {n}: line" for n in ("Read", "Allowed", "Lines") if not field(text, n)]
    for n in ("Read", "Allowed"):
        for e in field(text, n):
            try:
                repo_path(e)
            except PacketRefused as why:
                bad.append(f"{n}: {why}")
    bad += [f"Read: line lacks {h}" for h in HEADER_READS if field(text, "Read") and h not in field(text, "Read")]
    if field(text, "Lines") and not field(text, "Lines")[0].isdigit():
        bad.append("Lines: is not a number")
    return bad


def located(entry: str, roots: Mapping[str, str]) -> str | None:
    try:
        repo, path = repo_path(entry)
    except PacketRefused:
        return None
    return os.path.join(roots[repo], path) if repo in roots else None


def brief_packet(text: str, bid: str, plan: TestPlan, caps: CapSource) -> Packet:
    """An H brief's packet from its Read, Allowed and Lines lines (no FUNCTIONS row): the files are the Allowed
    entries, the tests the Allowed test files."""
    text = bare(text)
    bad = h_problems(text)
    if bad:
        raise PacketRefused("; ".join(bad))
    files = tuple(dict.fromkeys(field(text, "Allowed")))
    tests = tuple(f for f in files if re.search(r"(^|/)tests/test_[^/]+\.py$", repo_path(f)[1]))
    return Packet(bid, files, (), tests, plan.command(tests) if tests else "none: no test file is Allowed",
                  tuple(caps.caps(files)), tuple(field(text, "Read")), int(field(text, "Lines")[0]))


def packet_hash(p: Packet) -> str:
    """The one packet hash (FT 8a's gate recomputes it): sha256 of the packet's canonical JSON."""
    return hashlib.sha256(json.dumps(asdict(p), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def bare(text: str) -> str:
    """The brief without an embedded packet block and `Packet:` line ."""
    return re.sub(rf"\n\n{re.escape(BLOCK[0])}\n.*?\n{re.escape(BLOCK[1])}\nPacket: [0-9a-f]{{64}}\n", "", text,
                  flags=re.DOTALL)


def under_title(brief: str, packet: str) -> str:
    """The packet right under the brief's title line."""
    if not packet:
        return brief
    title, sep, rest = brief.partition("\n")
    return f"{title}\n\n{packet}{sep}{rest}" if sep else f"{packet}\n{brief}"


def embed_packet(text: str, p: Packet) -> str:
    """The brief with its packet block and `Packet:` line under the title, an older one replaced: byte-identical
    when run twice."""
    return under_title(bare(text), f"{BLOCK[0]}\n{p.text()}{BLOCK[1]}\nPacket: {packet_hash(p)}\n")


def trace_packet(trace: str, p: Packet) -> None:
    """SEAM(T1): tracelog is the one trace writer (`build` step packet, inputs id and hash); it is not on this base."""
    import tracelog
    tracelog.emit(trace, tracelog.typed(tracelog.Kind.BUILD, "packet", step="packet", outcome="ok",
                                        inputs=(p.id, packet_hash(p))))


def roots_of(a: Sequence[str]) -> dict[str, str]:
    pairs = [a[i + 1] for i, x in enumerate(a[:-1]) if x == "--root"]
    return dict(x.split("=", 1) for x in pairs if "=" in x)


def packet_cli(a: Sequence[str], src: tuple[TestPlan, CapSource] | None = None,
               emit: Callable[[str, Packet], None] = trace_packet) -> int:
    """`feasibility.py packet <brief> [--embed] --trace <file> [--root <repo>=<dir>]...`: exit 0, 1 refused, 2 usage."""
    if len(a) < 2 or a[0] != "packet" or "--trace" not in a or a.index("--trace") + 1 >= len(a):
        print(__doc__)
        return 2
    path, roots = a[1], roots_of(a)
    if src is None:
        scripts = os.path.dirname(os.path.abspath(__file__))
        src = (LandPlan((sys.executable, os.path.join(scripts, "land.py"), "test", "--plan", "--json")),
               CommandCaps((sys.executable, os.path.join(roots.get("harness", "."), "brevity_check.py"), "caps")))
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        p = brief_packet(text, os.path.splitext(os.path.basename(path))[0], *src)
    except PacketRefused as why:
        print(f"NO PACKET {why}")
        return 1
    if "--embed" in a:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(embed_packet(text, p))
    emit(a[a.index("--trace") + 1], p)
    print(p.text() + f"Packet: {packet_hash(p)}")
    return 0


def main():
    a = sys.argv[1:]
    if len(a) < 2 or a[0] not in ("brief", "diff"):
        print(__doc__)
        return 2
    repo = a[a.index("--repo") + 1] if "--repo" in a else "."
    if a[0] == "brief":
        budget = int(a[a.index("--budget") + 1]) if "--budget" in a else 60000
        bad, summary = brief_mode(a[1], repo, budget, roots_of(a))
    else:
        bad, summary = diff_mode(a[1], repo, a[a.index("--base") + 1] if "--base" in a else "origin/main")
    for b in bad:
        print("FAIL", b)
    print(("PASS " if not bad else "FAIL ") + summary)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
