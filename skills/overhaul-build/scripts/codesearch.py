"""The one MCP server of the fence (function-tags.md 8, ruling N75): search tools and every verb of verbs.VERBS.

This file holds the verb half (agent-tools.md AT5): `tool_entries` lists each verb as a tools/list entry, `call` runs
one, and the `grep` verb's child. A call is judged by `verbs.check` (the hook's judge too), built by its owner's argv
builder loaded from the server's own install (never a builder's clone), run as a list with shell=False, in the
environment this server builds (PATH and the verb's own variables, never the caller's), in `Policy.checkout(repo)`,
killed at the verb's budget_secs, its output cut at OUT_BYTES with the cut named. A refused call runs nothing and is
traced once (tracelog.emit_why, rule `verbs:<verb>`); each run verb's owner emits its own trace step.

SEAM(TG12): the MCP stdio loop, tools/list, tools/call and find, show and callers are TG12's; its server lists
`tool_entries()` beside its search tools and routes a verb's tools/call to `call(name, arguments)`.

  py -3 codesearch.py grep --json -e <regex> -- <file>...   (the grep verb's child: JSON matches, exit 0, 2 refused)
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import tracelog  # beside this script: the one trace writer
import verbs  # beside this script: the verb registry and its one judge
from verbs import Command, Kind, Param, PolicyView, Refusal, Verb

INSTALL = Path(__file__).resolve().parent  # owners load from here: the server's own install, PROTECTED (8h)
OUT_BYTES = 64 * 1024  # SEAM(TG13p): the pinned `[tools] out_bytes`; this default until the pin carries it
BASE_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE")  # what a child needs to start
GREP_MATCHES = 500  # matches a grep returns before it says it stopped
GREP_LINE = 300  # characters of a matching line returned


@dataclass(frozen=True)
class Result:
    """One call: the owner's exit code (None when nothing ran), its output (cut, the cut named), the refusal when
    refused, and whether the budget killed it."""
    verb: str
    code: int | None
    out: str
    refusal: Refusal | None = None
    timed_out: bool = False


class PolicyUnavailable(Exception):
    """The policy named by the hook could not be loaded: the call is refused, never run unfenced."""


def load_policy(path: str) -> PolicyView:
    """SEAM(TG13p): write_guard.load, the one policy loader; refused until TG13p installs it."""
    import write_guard  # noqa: PLC0415 - beside this script; loaded only when a verb runs
    load = getattr(write_guard, "load", None)
    if load is None:
        raise PolicyUnavailable("write_guard.load is not installed (TG13p)")
    return load(path)


def _schema(p: Param) -> dict:
    one: dict = {Kind.FLAG: {"type": "boolean"}, Kind.INT_AT_MOST: {"type": "integer", "minimum": 0,
                                                                     "maximum": p.limit},
                 Kind.CHOICE: {"type": "string", "enum": list(p.values)}}.get(p.kind, {"type": "string"})
    if not p.many:
        return one | {"description": p.kind.value}
    return {"type": "array", "items": one} | ({"minItems": 1} if p.required else {})


def tool_entries(table: Mapping[str, Verb] = verbs.BY_NAME) -> list[dict]:
    """Every verb as an MCP tools/list entry. `policy` is listed so the hook's updatedInput fits the schema; a caller
    who types it is refused by verbs.check."""
    out = []
    for v in table.values():
        props = {p.name: _schema(p) for p in v.params}
        props["policy"] = {"type": "string", "description": "filled by the hook; never typed"}
        out.append({"name": v.name, "description": f"{v.doc} ({v.owner})".strip(),
                    "inputSchema": {"type": "object", "properties": props, "additionalProperties": False,
                                    "required": [p.name for p in v.params if p.required]}})
    return out


def owner_builder(ref: str, install: Path = INSTALL) -> Callable[..., Command | Refusal] | Refusal:
    """The argv builder `module:function` of a verb, from `install` only: a module of that name already loaded from
    anywhere else (a clone on sys.path) is refused, never run."""
    module, _, fn = ref.partition(":")
    path = install / f"{module}.py"
    mod = sys.modules.get(module)
    if mod is None:
        if not path.is_file():
            return Refusal(ref, f"owner {module} is not installed in {install}")
        spec = importlib.util.spec_from_file_location(module, path)
        if spec is None or spec.loader is None:
            return Refusal(ref, f"owner {module} cannot be loaded from {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[module] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001 - an owner that fails to import refuses the call, typed and named
            sys.modules.pop(module, None)
            return Refusal(ref, f"owner {module} failed to load: {type(e).__name__}: {e}")
    where = Path(getattr(mod, "__file__", "") or "").resolve()
    if where != path.resolve():
        return Refusal(ref, f"owner {module} is loaded from {where}, not the install {install}")
    builder = getattr(mod, fn, None)
    return builder if callable(builder) else Refusal(ref, f"owner {module} has no {fn}")


def child_env(own: Mapping[str, str]) -> dict[str, str]:
    """The environment a verb's child gets: BASE_ENV from this server's, then the verb's own; no caller variable."""
    return {k: os.environ[k] for k in BASE_ENV if k in os.environ} | dict(own)


def _cut(data: bytes, limit: int) -> str:
    if len(data) <= limit:
        return data.decode("utf-8", "replace")
    return data[:limit].decode("utf-8", "ignore") + f"\n[cut at {limit} of {len(data)} bytes]"


def _refuse(policy: PolicyView | None, v: Verb | None, r: Refusal) -> Result:
    """Traces a refusal once, when there is a policy to trace to (with none, the hook refused it first)."""
    if policy is not None:
        tracelog.emit_why(policy.trace, tracelog.Kind.REFUSE, f"verbs:{r.verb}", (r.verb, r.param or "-", r.reason),
                          step=v.step if v else "verb", outcome="refused")
    return Result(r.verb, None, str(r), r)


def call(name: str, arguments: Mapping[str, object], *, load_policy: Callable[[str], PolicyView] = load_policy,
         install: Path = INSTALL, table: Mapping[str, Verb] = verbs.BY_NAME, out_bytes: int = OUT_BYTES) -> Result:
    """Runs one verb call (8h): the hook-filled `policy` loaded, the rest judged by verbs.check, argv from the owner
    in `install`, run in the policy's checkout with the server's environment, killed at the verb's budget."""
    args = dict(arguments)
    where = args.pop("policy", None)
    v = table.get(name)
    if not isinstance(where, str) or not where:
        return _refuse(None, v, Refusal(name, "no policy (unfenced: run the CLI)"))
    try:
        policy = load_policy(where)
    except (PolicyUnavailable, OSError, ValueError) as e:
        return _refuse(None, v, Refusal(name, f"policy {where}: {e}"))
    judged = verbs.check(v if v is not None else name, args, policy)
    if isinstance(judged, Refusal) or v is None:  # check refuses an unknown name, so v is set past here
        return _refuse(policy, v, judged if isinstance(judged, Refusal) else Refusal(name, "no verb of that name"))
    builder = owner_builder(v.argv, install)
    if isinstance(builder, Refusal):
        return _refuse(policy, v, Refusal(v.name, builder.reason))
    cmd = builder(v.name, judged, policy)
    if isinstance(cmd, Refusal):
        return _refuse(policy, v, cmd)
    repo = next((judged[p.name] for p in v.params if p.kind is Kind.REPO_KEY and not p.many and p.name in judged),
                policy.home)
    try:
        done = subprocess.run(list(cmd.argv), shell=False, cwd=policy.checkout(str(repo)), env=child_env(cmd.env),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=v.budget_secs)
    except subprocess.TimeoutExpired as e:  # run() has killed the child
        got = (e.stdout or b"") + (e.stderr or b"")
        return Result(v.name, None, _cut(got, out_bytes) + f"\nTIMEOUT {v.name} after {v.budget_secs} s", None, True)
    return Result(v.name, done.returncode, _cut(done.stdout + done.stderr, out_bytes))


def argv(verb: str, args: Mapping[str, object], policy: PolicyView) -> Command | Refusal:
    """The argv builder of this file's verbs: `grep` as a child of the installed codesearch.py (an in-process regex
    cannot be stopped on catastrophic backtracking); the pattern after the fixed `-e`, every file after `--`."""
    if verb == "grep":
        files = args["files"]
        if not isinstance(files, tuple):
            return Refusal(verb, "files are judged by verbs.check as a tuple of ReadPaths")
        return Command((sys.executable, "-S", str(INSTALL / "codesearch.py"), "grep", "--json",
                        "-e", str(args["pattern"]), "--", *files))
    return Refusal(verb, "SEAM(TG12): find, show and callers are TG12's tools, not installed on this base")


def grep(pattern: str, files: list[str]) -> tuple[int, dict]:
    """The grep child's work: each matching line of each file, up to GREP_MATCHES; a bad regex or a missing file
    refuses (exit 2), never matches nothing."""
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return 2, {"refused": f"bad regex: {e}"}
    matches: list[dict] = []
    for f in files:
        try:
            text = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 2, {"refused": f"no file {f}"}
        for n, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                matches.append({"path": f, "line": n, "text": line[:GREP_LINE]})
                if len(matches) >= GREP_MATCHES:
                    return 0, {"matches": matches, "stopped": f"at {GREP_MATCHES} matches"}
    return 0, {"matches": matches}


def main(argv_: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(description="the fence's MCP server; this half: the grep verb's child")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("grep")
    g.add_argument("--json", action="store_true", required=True)
    g.add_argument("-e", dest="pattern", required=True)
    g.add_argument("files", nargs="+")
    a = ap.parse_args(argv_)
    code, out = grep(a.pattern, a.files)
    print(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
