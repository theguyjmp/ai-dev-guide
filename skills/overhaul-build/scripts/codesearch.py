"""codesearch.py: the agents' one search tool, a stdio MCP server (JSON-RPC 2.0 by hand, no dependency) with three
tools, each a thin call into index_api, which owns the logic (function-tags plan section 8a, row TG12):

    find(words, repos=None, top=10)   section 7's ranked hits, best first, across the served repos
    show(item_id)                     the item's signature, doc and span (never the rest of its file)
    callers(item_id, repos=None)      items whose body names it: its module, then its repo, then the other repos

Each repo is served as a typed `Repo(key, git_dir, ref, fetch)` and read at its ref through git (`git cat-file`),
never a working tree: an agent searches landed code. `repos` absent means every served repo. The callers map is built
once per tree sha per repo into `<git_dir>/.overhaul/callers.json`. Every call emits one `search` event.

    py -3 codesearch.py --repo <key>=<git_dir>@<ref> [--repo ...]
"""
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable, Protocol

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import index_api  # noqa: E402

PROTOCOL = "2025-06-18"  # the MCP revision answered when the client names none
TOP_MAX = 100
CACHE = os.path.join(".overhaul", "callers.json")


class ArgError(ValueError):
    """A refused argument (a tool's or the command line's): the message names the argument and the rule."""


class ServeError(RuntimeError):
    """A served repo that cannot be read at its ref (git failed, no module map)."""


class Unbuilt(RuntimeError):
    """A seam whose owning step is not on this base yet: the message names the step."""


@dataclass(frozen=True)
class Repo:
    """One served repo: its id key (`[index] repo`), the git directory or checkout to read, and the ref served.

    tags: repo, git, ref, served, source, tree, read, config, key, checkout
    """
    key: str
    git_dir: str
    ref: str
    fetch: bool = False

    def __post_init__(self):
        if not isinstance(self.key, str) or not index_api.REPO_KEY.fullmatch(self.key):
            raise ArgError(f"repo key {self.key!r} is not a key (letters, digits, `_`, `.`, `-`)")
        if not self.git_dir or not self.ref or self.ref.startswith("-"):
            raise ArgError(f"repo {self.key}: a git dir and a ref not starting with `-` are needed")
        if self.fetch:  # SEAM(TG14s): Repo.refresh fetches the ref at most once a minute; until then fetch refuses
            raise ArgError(f"repo {self.key}: fetch is TG14s's Repo.refresh, not built on this base")

    @classmethod
    def parse(cls, text):
        """The repo `<key>=<git_dir>@<ref>` names (the `--repo` argument; mcp_config writes it).

        tags: parse, argument, repo, command line, config, key, ref, validate
        """
        key, eq, rest = text.partition("=")
        git_dir, at, ref = rest.rpartition("@")
        if not eq or not at:
            raise ArgError(f"--repo {text!r} is not `<key>=<git_dir>@<ref>`")
        return cls(key, git_dir, ref)

    def git(self, *args):
        out = subprocess.run(["git", "-C", self.git_dir, *args], capture_output=True, text=True, encoding="utf-8",
                             errors="replace")
        if out.returncode:
            raise ServeError(f"repo {self.key}: git {' '.join(args)} failed: {out.stderr.strip()[:200]}")
        return out.stdout

    def tree(self):
        """The tree sha the ref names now: the cache key of everything read from it.

        tags: tree, sha, ref, git, resolve, revision, cache key, version
        """
        return self.git("rev-parse", "--verify", "--end-of-options", f"{self.ref}^{{tree}}").strip()

    def reader(self, tree):
        """read(path) -> the file's text in tree; KeyError for a path the tree does not hold."""
        def read(path):
            got = index_api.cat_files(self.git_dir, tree, [path])
            if path not in got:
                raise KeyError(path)
            return got[path]
        return read

    def modules(self, tree):
        """{module: [path patterns]} of the tree. SEAM(TG2): `index_api.modules` (ARCHITECTURE.md, else
        overhaul.toml `[index] modules`) replaces this ARCHITECTURE.md-only read."""
        import land  # land.py's ARCHITECTURE parser, the one copy (index_api's CLI imports it the same way)
        try:
            return land.module_paths(self.reader(tree)("spec/ARCHITECTURE.md"))
        except KeyError:
            raise ServeError(f"repo {self.key}: no spec/ARCHITECTURE.md at {self.ref}, so no module map") from None

    def index(self, tree):
        """{module: [items]} of the tree (index_api.build over its files at the ref)."""
        files, read = index_api.tree_reader(self.git_dir, tree)
        return index_api.build(read, files, self.modules(tree))


class Finder(Protocol):
    """One repo's ranked hits for words: section 7's JSON rows ({id, ..., score, matched}), best first."""

    def __call__(self, repo: Repo, words: str, top: int) -> list[dict]: ...


def index_find(repo, words, top):
    """SEAM(TG7): index_api's find over the repo's INDEX lines and tag sidecars at its ref, with synonym expansion
    and `--json` rows (section 7). Swapped for the real call when TG7 lands; the server's merge stays."""
    raise Unbuilt("find is TG7's index_api find (section 7), not built on this base")


Emit = Callable[[str, dict], None]


def stderr_trace(kind, data):
    """SEAM(TG6): tracelog's `Kind.SEARCH` event. Until TG6 lands each event is one JSON line on stderr (stdout
    carries the protocol)."""
    print(json.dumps({"kind": kind, **data}, sort_keys=True), file=sys.stderr, flush=True)


def _schema(props, required):
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


REPOS = {"type": "array", "items": {"type": "string"}, "description": "repo keys; absent: every served repo"}
ITEM = {"type": "string", "description": "an id `repo:path:label` as find returns it"}
TOOLS = (
    {"name": "find", "description": "Search indexed code by purpose words (synonyms included); best hits first.",
     "inputSchema": _schema({"words": {"type": "string"}, "repos": REPOS,
                             "top": {"type": "integer", "minimum": 1, "maximum": TOP_MAX}}, ["words"])},
    {"name": "show", "description": "One item's signature, doc and source span (never the rest of its file).",
     "inputSchema": _schema({"item_id": ITEM}, ["item_id"])},
    {"name": "callers", "description": "Items whose body names the item: its module first, then its repo, then others.",
     "inputSchema": _schema({"item_id": ITEM, "repos": REPOS}, ["item_id"])},
)


class Server:
    """The MCP server over the served repos: `handle` answers one JSON-RPC message, `call` runs one tool.

    tags: server, mcp, json-rpc, search, tools, protocol, stdio, find, show, callers
    """

    def __init__(self, repos, finder: Finder, emit: Emit):
        self.repos = {}
        for r in repos:
            if r.key in self.repos:
                raise ArgError(f"repo key {r.key!r} is served twice")
            self.repos[r.key] = r
        self.finder, self.emit, self._maps = finder, emit, {}

    def handle(self, msg):
        """The response to one JSON-RPC message, None for a notification.

        tags: handle, json-rpc, message, request, response, dispatch, protocol, mcp
        """
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "not a JSON-RPC 2.0 request")
        if "id" not in msg:
            return None
        method, params = msg["method"], msg.get("params") or {}
        if method == "initialize":
            version = params.get("protocolVersion") if isinstance(params, dict) else None
            return _result(msg["id"], {"protocolVersion": version if isinstance(version, str) else PROTOCOL,
                                       "capabilities": {"tools": {}},
                                       "serverInfo": {"name": "codesearch", "version": "1"}})
        if method == "ping":
            return _result(msg["id"], {})
        if method == "tools/list":
            return _result(msg["id"], {"tools": list(TOOLS)})
        if method == "tools/call" and isinstance(params, dict):
            failed, payload = self.call(params.get("name"), params.get("arguments") or {})
            return _result(msg["id"], {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": failed})
        return _error(msg["id"], -32601, f"no method {method!r}")

    def call(self, name, args):
        """(failed, payload) of tool `name` on args; every call, refused ones too, emits one `search` event.

        tags: call, tool, run, search, dispatch, refuse, error, event, trace
        """
        event = {"tool": name, "args": args}
        try:
            run = {"find": self._find, "show": self._show, "callers": self._callers}.get(name)
            if run is None:
                raise ArgError(f"no tool {name!r} (tools: find, show, callers)")
            if not isinstance(args, dict):
                raise ArgError("arguments must be an object")
            payload = run(args)
            event["results"] = len(payload) if isinstance(payload, list) else 1
            return False, payload
        except (ArgError, ServeError, Unbuilt, index_api.IdError, index_api.UnknownItem,
                index_api.Unsupported) as e:
            event["error"] = str(e)
            return True, {"error": str(e)}
        finally:
            self.emit("search", event)

    # ---- the tools ----
    def _find(self, args):
        words, repos, top = _text(args, "words"), self._repos(args), _top(args)
        _only(args, {"words", "repos", "top"})
        hits = [h for r in repos for h in self.finder(r, words, top)]
        return sorted(hits, key=lambda h: -h["score"])[:top]

    def _show(self, args):
        _only(args, {"item_id"})
        item_id = self._id(args)
        repo = self.repos[item_id.repo]
        return index_api.show(repo.key, repo.reader(repo.tree()), item_id)

    def _callers(self, args):
        _only(args, {"item_id", "repos"})
        item_id, repos = self._id(args), self._repos(args)
        own = self.repos[item_id.repo]
        maps = [(own.key, self.caller_map(own))]  # the target's own repo resolves its module
        found = index_api.callers(item_id, maps + [(r.key, self.caller_map(r)) for r in repos if r is not own])
        keys = {r.key for r in repos}
        return [c for c in found if index_api.ItemId.parse(c["id"]).repo in keys]

    def caller_map(self, repo):
        """index_api.caller_map of the repo's tree at its ref, built once per tree sha and kept in
        `<git_dir>/.overhaul/callers.json` (memory first, then the file, else a build).

        tags: callers, cache, map, build, tree, sha, json, file, persist, index
        """
        tree = repo.tree()
        if (repo.key, tree) in self._maps:
            return self._maps[(repo.key, tree)]
        path = os.path.join(repo.git_dir, CACHE)
        saved = _load(path)
        if saved.get("tree") == tree and saved.get("key") == repo.key:
            cmap = {"items": saved["items"], "names": saved["names"]}
        else:
            cmap = index_api.caller_map(repo.key, repo.index(tree))
            _save(path, {"key": repo.key, "tree": tree, **cmap})
        self._maps[(repo.key, tree)] = cmap
        return cmap

    # ---- arguments ----
    def _repos(self, args):
        keys = args.get("repos")
        if keys is None:
            return list(self.repos.values())
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise ArgError("repos must be a non-empty list of repo keys")
        unknown = [k for k in keys if k not in self.repos]
        if unknown:
            raise ArgError(f"repos {unknown} are not served (served: {', '.join(self.repos)})")
        return [self.repos[k] for k in dict.fromkeys(keys)]

    def _id(self, args):
        text = _text(args, "item_id")
        try:
            item_id = index_api.ItemId.parse(text)
        except index_api.IdError as e:
            raise ArgError(f"{e}; {index_api.FIND_HINT}") from None
        if item_id.repo not in self.repos:
            raise ArgError(f"repo {item_id.repo!r} of {text} is not served (served: {', '.join(self.repos)}); "
                           f"{index_api.FIND_HINT}")
        return item_id


def _text(args, name):
    v = args.get(name)
    if not isinstance(v, str) or not v.strip():
        raise ArgError(f"{name} must be a non-empty string")
    return v


def _top(args):
    v = args.get("top", 10)
    if type(v) is not int or not 1 <= v <= TOP_MAX:
        raise ArgError(f"top must be a whole number from 1 to {TOP_MAX}")
    return v


def _only(args, names):
    extra = sorted(set(args) - names)
    if extra:
        raise ArgError(f"unknown arguments {extra} (takes {', '.join(sorted(names))})")


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            saved = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # a torn or foreign file is rebuilt, and said so
        print(f"codesearch: rebuilding {path}: {e}", file=sys.stderr)
        return {}
    return saved if isinstance(saved, dict) else {}


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    repos = []
    try:
        while argv:
            flag = argv.pop(0)
            if flag != "--repo" or not argv:
                raise ArgError(f"unknown argument {flag!r} (usage: --repo <key>=<git_dir>@<ref> ...)")
            repos.append(Repo.parse(argv.pop(0)))
        if not repos:
            raise ArgError("no --repo given: the server serves at least one repo")
        server = Server(repos, index_find, stderr_trace)
    except ArgError as e:
        print(f"codesearch: {e}", file=sys.stderr)
        return 2
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            out = server.handle(json.loads(line))
        except ValueError:
            out = _error(None, -32700, "not JSON")
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
