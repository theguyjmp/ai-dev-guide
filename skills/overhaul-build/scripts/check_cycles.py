"""check_cycles.py: the module map in spec/ARCHITECTURE.md against the real imports in the code.

ARCHITECTURE.md format: one section per module; any other line in it (public API, notes) is free text.
    ## Module <name>
    Paths: src/shop/core/, src/shop/money.py
    Depends on: base, util
    Public: shop.core, shop.money.cents
Paths: repo-relative, comma-separated; a trailing / is a directory; * ? [ make a glob; a file belongs to the module
whose matching path is the longest. Depends on: the modules it may import, comma-separated; - or none for none.
Public (optional, Python): the dotted modules and names other modules may import; a whole module listed allows every
name in it. Without it, a module's public face is the __init__.py of each Paths directory and each Paths file, and an
__init__.py with a literal __all__ exports only those names. A Public entry deeper than a Paths directory whose
__init__.py has a literal __all__ must name a submodule or name in that __all__, and no entry may be _private.
Fails, printing `file:line: message` per violation, on a malformed module section, a cycle in the declared graph,
a real import between modules that the declared deps do not allow, a cycle in the real module graph, an import
cycle between Python files, and a Python import into another module past its public API (Public, else its face).
Real imports: Python (ast, exact; `if TYPE_CHECKING:` imports are left out of file cycles), Rust
(`use crate::|super::|self::`, `mod x;`, workspace crate paths, Cargo path and workspace deps; paths in code only,
never in a comment or a string, raw string or char literal) and JS/TS
(import, export from, require, import()); Rust and JS are best effort.
    py -3 check_cycles.py [--repo R] [--arch spec/ARCHITECTURE.md] [path ...]
Paths (overhaul.toml runs `check_cycles.py src`) limit the scan to files under them, and a source file there that
no module owns is a violation; without paths every owned file is scanned. Exit 0 clean, 1 violations.
"""
import argparse
import ast
import fnmatch
import json
import os
import posixpath
import re
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import archmap  # noqa: E402  beside this script: the one ARCHITECTURE reader
import rust_src  # noqa: E402  beside this script: the one Rust lexer

JS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")
SRC = (".py", ".rs") + JS
MANIFESTS = ("Cargo.toml", "package.json")
RS_MOD = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;", re.M)
RS_PATH = re.compile(r"\b(crate|super|self)(?=\s*::)((?:\s*::\s*[A-Za-z_]\w*)*)(\s*::\s*\{([^{}]*)\})?")
RS_EXT = re.compile(r"\b([A-Za-z_]\w*)\s*::")
JS_RE = re.compile(r"""(?:\b(?:import|export)\b[\w\s{},*$]*?\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)"""
                   r"""(['"])([^'"\n]+)\1""")


def load_toml(path):
    """The parsed TOML file, or None when it is missing or invalid.

    tags: toml, parse, load, read, file, config, missing, invalid, none, tomllib, safe, settings
    """
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return None


def conf_path(repo, key, default):
    """overhaul.toml [paths].<key>, or the default.

    tags: config, path, overhaul.toml, paths, setting, default, lookup, key, repo, toml, resolve, option
    """
    val = ((load_toml(os.path.join(repo, "overhaul.toml")) or {}).get("paths") or {}).get(key)
    return val if isinstance(val, str) and val.strip() else default


def read(path):
    """Read a text file as UTF-8, dropping a BOM and replacing bad bytes.

    tags: read, file, text, utf-8, bom, decode, replace errors, io, load, contents, source
    """
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def join(*parts):
    """Normalised posix join of repo-relative parts; '' is the repo root.

    tags: join, path, posix, normalize, repo relative, components, root, empty, slash, normpath, combine
    """
    path = posixpath.normpath("/".join(p for p in parts if p)) if any(parts) else ""
    return "" if path == "." else path


def norm_path(text):
    """Normalize a path to posix form with no leading ./ and '' for the root.

    tags: normalize, path, backslash, posix, slash, leading dot, repo relative, clean, convert, windows, root
    """
    path = text.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return "" if path in (".", "/") else path


def first(fset, cands):
    """Return the first candidate that is in the set, or None.

    tags: first, find, candidates, set, membership, lookup, existing file, pick, choose, next, none
    """
    return next((c for c in cands if c in fset), None)


def walk(repo):
    """Repo files as posix relative paths, skipping dot dirs, caches, node_modules, venvs and cargo targets.

    tags: walk, files, repo, list, directory, traverse, posix, relative paths, skip, dot dirs, node_modules, venv, cargo target, cache, scan
    """
    out = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if not (
            d.startswith(".") or d in ("node_modules", "__pycache__", "site-packages")
            or os.path.isfile(os.path.join(root, d, "pyvenv.cfg"))
            or os.path.isfile(os.path.join(root, d, "CACHEDIR.TAG"))))
        rel = os.path.relpath(root, repo).replace(os.sep, "/")
        out += [n if rel == "." else f"{rel}/{n}" for n in sorted(files)]
    return out


def own_paths(mod):
    """A module's declared Paths, normalised; none when it declares no Paths line.

    tags: paths, module, declared, normalize, ownership, architecture, owned files, list, arch map
    """
    return [norm_path(p) for p in mod.paths] if mod.declared else []


def arch_problems(am):
    """[(line, problem)] of the ArchMap's module sections: a twice-defined module, a missing Paths or Depends on
    line, no paths, a path two modules claim, and a dependency on itself or an unknown module.

    tags: architecture, validate, module, problems, duplicate, missing paths, depends on, unknown module, self dependency, claimed path, lint, check, line numbers
    """
    mods, probs = am.modules, [(n, f"module {name} is defined twice") for name, n in am.duplicates]
    claimed = {}
    for name, mod in mods.items():
        for key in ("paths", "depends on"):
            if key not in mod.key_lines:
                probs.append((mod.line, f"module {name} has no '{key.capitalize()}:' line"))
        if "paths" in mod.key_lines and not mod.declared:
            probs.append((mod.line, f"module {name} lists no paths"))
        n = mod.key_lines.get("paths", mod.line)
        for path in own_paths(mod):
            other = claimed.setdefault(path.rstrip("/"), name)
            if other != name:
                probs.append((n, f"path {path} is claimed by modules {other} and {name}"))
        n = mod.key_lines.get("depends on", mod.line)
        for dep in mod.named_deps():
            if dep == name:
                probs.append((n, f"module {name} depends on itself"))
            elif dep not in mods:
                probs.append((n, f"module {name} depends on unknown module {dep}"))
    return sorted(probs)


def owner(mods, rel):
    """The module whose longest Paths entry matches the repo-relative file, or None.

    tags: owner, module, path, longest match, glob, prefix, fnmatch, ownership, architecture, file, lookup, resolve
    """
    best, size = None, -1
    for name, mod in mods.items():
        for path in own_paths(mod):
            pat = path.rstrip("/")
            if any(c in pat for c in "*?["):
                hit = fnmatch.fnmatchcase(rel, pat)
            else:
                hit = pat == "" or rel == pat or rel.startswith(pat + "/")
            if hit and len(pat) > size:
                best, size = name, len(pat)
    return best


def cycles(graph):
    """One cycle [a, b, ..., a] per strongly connected component that has one; graph = {node: successors}.

    tags: cycle, graph, dependency, strongly connected, tarjan, scc, detect, loop, circular, acyclic, nodes, successors, algorithm
    """
    index, low, on, stack, found = {}, {}, set(), [], []
    for root in sorted(graph):
        if root in index:
            continue
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        work = [(root, iter(sorted(graph.get(root, ()))))]
        while work:
            v, succ = work[-1]
            for w in succ:
                if w not in index:
                    index[w] = low[w] = len(index)
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph.get(w, ())))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    comp = set()
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.add(w)
                        if w == v:
                            break
                    if len(comp) > 1 or v in graph.get(v, ()):
                        found.append(path_in(graph, comp))
    return found


def path_in(graph, comp):
    """A shortest cycle through the smallest node of a strongly connected component.

    tags: cycle, shortest path, bfs, breadth first, strongly connected component, graph, smallest node, dependency, path, loop, algorithm
    """
    start = min(comp)
    prev, queue = {start: None}, [start]
    for v in queue:
        for w in sorted(graph.get(v, ())):
            if w == start:
                path = [start]
                while v is not None:
                    path.append(v)
                    v = prev[v]
                return path[::-1]
            if w in comp and w not in prev:
                prev[w] = v
                queue.append(w)
    return [start, start]


def py_index(pyfiles):
    """Dotted module name -> [(root, file)] over the repo root, src/ and every package or script root.

    tags: python, module index, dotted name, import, package roots, src, files, map, resolve, scripts, __init__, lookup
    """
    fset, roots, idx = set(pyfiles), {"", "src"}, {}
    for f in pyfiles:
        d = posixpath.dirname(f)
        while d and f"{d}/__init__.py" in fset:
            d = posixpath.dirname(d)
        roots.add(d)
    for f in pyfiles:
        for r in roots:
            if r and not f.startswith(r + "/"):
                continue
            mod = f[len(r) + 1 if r else 0:-3].replace("/", ".")
            mod = mod[:-9] if mod.endswith(".__init__") else mod
            if mod and mod != "__init__":
                idx.setdefault(mod, []).append((r, f))
    return idx


def py_resolve(idx, dotted, rel):
    """The repo file an absolute import reaches (deepest module first), or None for stdlib and third party.

    tags: python, import, resolve, dotted name, module, file, stdlib, third party, deepest match, root, lookup, path
    """
    parts = dotted.split(".")
    if parts[0] in sys.stdlib_module_names:
        return None
    for k in range(len(parts), 0, -1):
        cands = idx.get(".".join(parts[:k]))
        if cands:
            for want in (posixpath.dirname(rel), "", "src"):
                for r, f in cands:
                    if r == want:
                        return f
            return sorted(cands)[0][1]
    return None


def py_edges(rel, text, fset, idx):
    """([(line, target file, type_only)], parse problem or None) for one Python file.

    tags: python, import, edges, dependency, ast, parse, relative import, type checking, graph, file, from import, syntax error, scan
    """
    try:
        tree = ast.parse(text, rel)
    except (SyntaxError, ValueError) as err:
        return [], (getattr(err, "lineno", None) or 1, f"cannot parse: {getattr(err, 'msg', err)}")
    guarded = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and "TYPE_CHECKING" in (getattr(node.test, "id", ""),
                                                            getattr(node.test, "attr", "")):
            guarded.update(id(sub) for stmt in node.body for sub in ast.walk(stmt))
    edges = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets = [(py_resolve(idx, a.name, rel), None) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level:
            base = posixpath.dirname(rel)
            for _ in range(node.level - 1):
                base = posixpath.dirname(base)
            pkg = join(base, (node.module or "").replace(".", "/"))
            tail = [pkg + ".py", join(pkg, "__init__.py")] if node.module else [join(pkg, "__init__.py")]
            targets = []
            for a in node.names:
                sub = first(fset, [join(pkg, a.name + ".py"), join(pkg, a.name, "__init__.py")])
                targets.append((sub, None) if sub else (first(fset, tail), a.name))
        elif isinstance(node, ast.ImportFrom):
            whole = py_resolve(idx, node.module, rel)
            targets = [(t, a.name if t == whole else None)
                       for a in node.names for t in [py_resolve(idx, f"{node.module}.{a.name}", rel)]]
        else:
            continue
        edges += [(node.lineno, t, id(node) in guarded, name) for t, name in targets if t and t != rel]
    return edges, None


def py_public(idx, entry):
    """(file, name or None) that a dotted Public entry names, or None when it is no module in the tree.

    tags: python, public, entry, dotted name, module, resolve, api, file, name, exported, lookup
    """
    parts = entry.split(".")
    for k in range(len(parts), 0, -1):
        if ".".join(parts[:k]) in idx:
            if k < len(parts) - 1:
                return None
            return py_resolve(idx, ".".join(parts[:k]), ""), (parts[k] if k < len(parts) else None)
    return None


def whole_module_names(repo, entries):
    """{entry: names bound at its top level} for each dotted Public entry that names a whole module in the repo
    (a whole module listed allows every name in it); entries naming one name, or nothing in the tree, are left out.

    tags: python, public, entry, whole module, names, top level, resolve, covers, exported, architecture, reuse
    """
    idx = py_index([f for f in walk(repo) if f.endswith(".py")])
    out = {}
    for entry in entries:
        hit = py_public(idx, entry)
        if hit and hit[0] and hit[1] is None:
            out[entry] = top_names(read(os.path.join(repo, hit[0])))
    return out


def top_names(text):
    """Names bound at module level: defs, classes, assignments and imports.

    tags: python, names, module level, ast, defs, classes, assignments, imports, bound, symbols, parse, top level
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in getattr(node, "targets", [getattr(node, "target", None)]):
                names.update(n.id for n in ast.walk(t) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in node.names)
    return names


def dunder_all(text):
    """The literal names in a module-level __all__, or None when there is none.

    tags: python, __all__, exports, literal, ast, parse, public names, module, list, face, api
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "__all__" for t in node.targets)
                and isinstance(node.value, (ast.List, ast.Tuple))):
            return {e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return None


def face_all(repo, alls, face):
    """The cached literal __all__ of a face __init__.py, or None.

    tags: python, __all__, face, init, exports, cache, memoize, public api, package, read, lookup
    """
    if face not in alls:
        alls[face] = dunder_all(read(os.path.join(repo, face)))
    return alls[face]


def private_entry(repo, mod, hit, entry, alls):
    """Why a Public entry exposes a private name: a _name, or a name past a face __all__; None when it is public.

    tags: public api, private name, underscore, face, __all__, entry, validate, export, package, violation, reason, architecture
    """
    if any(part.startswith("_") and not part.startswith("__") for part in entry.split(".")):
        return "is private (a _name); export a public name instead"
    tgt, name = hit
    for p in own_paths(mod):
        face = p + "__init__.py"
        if not p.endswith("/") or not tgt.startswith(p) or tgt == face:
            continue
        exported = face_all(repo, alls, face)
        sub = tgt[len(p):].split("/")[0].removesuffix(".py")
        if exported is not None and sub not in exported and (name is None or name not in exported):
            return (f"reaches past its face {face}: its __all__ has neither {sub} nor {name or sub}; "
                    f"export it there and import it from the face")
    return None


def public_problems(repo, mods, idx, arch, py_edges_out):
    """Python imports into another module that miss its Public entries (or, without them, its face files).

    tags: public api, imports, boundary, module, violation, architecture, face, entry, python, check, encapsulation, dependency, lint, listed, exports
    """
    out, listed, alls = [], {}, {}
    for name, mod in mods.items():
        if mod.public:
            listed[name] = set()
        n = mod.key_lines.get("public", mod.line)
        for entry in mod.public or ():
            hit = py_public(idx, entry)
            if hit and owner(mods, hit[0]) == name and (
                    hit[1] is None or hit[1] in top_names(read(os.path.join(repo, hit[0])))):
                why = private_entry(repo, mod, hit, entry, alls)
                if why:
                    out.append(f"{arch}:{n}: Public entry {entry} of module {name} {why}")
                    continue
                listed[name].add(hit)
            elif any(owner(mods, f) == name for cands in idx.values() for _, f in cands):
                out.append(f"{arch}:{n}: Public entry {entry} of module {name} is no module or name it owns")
    for src, line, tgt, b, name in py_edges_out:
        if b in listed:
            ok = (tgt, None) in listed[b] or (tgt, name) in listed[b] or (
                name in (None, "*") and any(f == tgt for f, _ in listed[b]))
        else:
            face = any(p.rstrip("/") == tgt or (p.endswith("/") and tgt == p + "__init__.py")
                       for p in own_paths(mods[b]))
            if face and name not in (None, "*") and tgt.endswith("__init__.py"):
                exported = face_all(repo, alls, tgt)
                face = exported is None or name in exported
            ok = face
        if not ok:
            what = f"{name} from {tgt}" if name else tgt
            out.append(f"{src}:{line}: imports {what}, past the public API of module {b}; "
                       f"use a name module {b} exports, or add it to its Public: line in {arch}")
    return out


def strip_comments(text, quotes):
    """Blank // and /* */ comments, keeping strings and line numbers (JS and TS: their import paths are strings).

    tags: comments, strip, blank, source, line numbers, strings, quotes, c style, block comment, line comment, lexer, javascript, typescript, preprocess
    """
    out, i, n, q = [], 0, len(text), None
    while i < n:
        c = text[i]
        if q:
            out.append(text[i:i + 2] if c == "\\" else c)
            i += 2 if c == "\\" else 1
            q = None if c == q else q
        elif c in quotes:
            q = c
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, j))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def rs_file(fset, src, segs):
    """The deepest .rs file a module path reaches from the crate's src dir (the crate root when empty).

    tags: rust, module, file, resolve, crate, src, lib.rs, mod.rs, path, segments, lookup, deepest
    """
    found, d = first(fset, [f"{src}/lib.rs", f"{src}/main.rs"]), src
    for seg in segs:
        hit = first(fset, [f"{d}/{seg}.rs", f"{d}/{seg}/mod.rs"])
        if not hit:
            break
        found, d = hit, f"{d}/{seg}"
    return found


def rs_edges(rel, text, fset, crates):
    """Find the files a Rust source file depends on through mod, use and crate paths.

    tags: rust, imports, edges, dependency, use, mod, crate, super, self, external crate, graph, scan, parse, workspace
    """
    code, edges = rust_src.code_only(text), []
    cdir = posixpath.dirname(rel)
    while cdir and join(cdir, "Cargo.toml") not in fset:
        cdir = posixpath.dirname(cdir)
    src = join(cdir, "src") if join(cdir, "Cargo.toml") in fset else None

    def add(pos, target):
        if target and target != rel:
            edges.append((code.count("\n", 0, pos) + 1, target, False))

    if src and rel.startswith(src + "/"):
        here = rel[len(src) + 1:-3].split("/")
        here = here[:-1] if here[-1] == "mod" or here in (["lib"], ["main"]) else here
        for m in RS_MOD.finditer(code):
            add(m.start(1), rs_file(fset, src, here + [m.group(1)]))
        for m in RS_PATH.finditer(code):
            segs = [] if m.group(1) == "crate" else here[:-1] if m.group(1) == "super" else list(here)
            rest = [s.strip() for s in m.group(2).split("::") if s.strip()]
            while rest and rest[0] in ("super", "self"):
                segs = segs[:-1] if rest.pop(0) == "super" else segs
            for item in (m.group(4).split(",") if m.group(4) else [""]):
                tail = []
                for tok in (t.strip() for t in item.split("::")):
                    if not re.fullmatch(r"[A-Za-z_]\w*", tok) or tok == "self":
                        break
                    tail.append(tok)
                add(m.start(1), rs_file(fset, src, segs + rest + tail))
    for m in RS_EXT.finditer(code):
        tgt = crates.get(m.group(1))
        if tgt and not (src and tgt.startswith(src + "/")):
            add(m.start(1), tgt)
    return edges


def js_edges(rel, text, fset, pkgs):
    """Find the files a JS or TS source file imports, by relative path or package name.

    tags: javascript, typescript, imports, edges, dependency, require, relative, package, index, extension, graph, scan, resolve, workspace
    """
    code, edges = strip_comments(text, "'\"`"), []
    for m in JS_RE.finditer(code):
        spec = m.group(2)
        if spec.startswith("."):
            base = join(posixpath.dirname(rel), spec)
            stem, ext = posixpath.splitext(base)
            cands = [base] + [base + e for e in JS] + [f"{base}/index{e}" for e in JS]
            tgt = first(fset, cands + ([stem + e for e in JS] if ext in JS else []))
        else:
            parts = spec.split("/")
            tgt = pkgs.get("/".join(parts[:2]) if spec.startswith("@") else parts[0])
        if tgt and tgt != rel:
            edges.append((code.count("\n", 0, m.start(2)) + 1, tgt, False))
    return edges


def manifests(repo, files, fset):
    """Workspace crates by name and by dir (-> lib.rs, or Cargo.toml) and JS packages by name (-> package.json).

    tags: manifest, cargo, package.json, workspace, crates, packages, names, dirs, lib.rs, toml, json, map, discover
    """
    crates, crate_dirs, pkgs = {}, {}, {}
    for f in files:
        base, d = posixpath.basename(f), posixpath.dirname(f)
        if base == "Cargo.toml":
            data = load_toml(os.path.join(repo, f)) or {}
            tgt = first(fset, [join(d, "src", "lib.rs"), join(d, "src", "main.rs")]) or f
            crate_dirs[d] = tgt
            for name in ((data.get("package") or {}).get("name"), (data.get("lib") or {}).get("name")):
                if isinstance(name, str):
                    crates[name.replace("-", "_")] = tgt
        elif base == "package.json":
            try:
                name = json.loads(read(os.path.join(repo, f))).get("name")
            except (ValueError, AttributeError):
                name = None
            if isinstance(name, str):
                pkgs[name] = f
    return crates, crate_dirs, pkgs


def cargo_edges(rel, text, crates, crate_dirs):
    """Find the crates a Cargo.toml depends on by path or workspace entry.

    tags: cargo, toml, dependencies, path dependency, workspace dependency, crate, edges, build dependencies, line number, graph, manifest, parse
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    d, lines, edges = posixpath.dirname(rel), text.splitlines(), []
    for table in ("dependencies", "build-dependencies"):
        for name, spec in (data.get(table) or {}).items():
            spec = spec if isinstance(spec, dict) else {}
            if isinstance(spec.get("path"), str):
                pdir = join(d, spec["path"])
                tgt = crate_dirs.get(pdir, join(pdir, "Cargo.toml"))
            elif spec.get("workspace"):
                tgt = crates.get(str(spec.get("package", name)).replace("-", "_"))
            else:
                continue
            line = next((i for i, text_line in enumerate(lines, 1)
                         if re.match(rf'\s*"?{re.escape(name)}"?\s*[.=]', text_line)), 1)
            if tgt:
                edges.append((line, tgt, False))
    return edges


def check(repo, arch=None, roots=None):
    """(violations as 'file:line: message', modules, files scanned).

    tags: check, architecture, cycles, dependency, modules, violations, validate, lint, imports, ownership, public api, files, repo, report, scan, import graph
    """
    arch = arch or conf_path(repo, "architecture", "spec/ARCHITECTURE.md")
    apath = os.path.join(repo, arch)
    if not os.path.isfile(apath):
        return [f"{arch}:1: missing; it declares each module's Paths and Depends on"], 0, 0
    am = archmap.read(read(apath))
    mods = am.modules
    out = [f"{arch}:{n}: {msg}" for n, msg in arch_problems(am)]
    if not mods:
        return out + [f"{arch}:1: no '## Module <name>' sections"], 0, 0
    allowed = {m: {d for d in v.dep_modules() if d in mods} for m, v in mods.items()}
    for cyc in cycles(allowed):
        out.append(f"{arch}:{mods[cyc[0]].line}: declared dependency cycle: {' -> '.join(cyc)}")
    files = walk(repo)
    fset = set(files)
    scan = [f for f in files if f.endswith(SRC) or posixpath.basename(f) in MANIFESTS]
    if roots:
        tops = [norm_path(r).rstrip("/") for r in roots]
        scan = [f for f in scan if any(t == "" or f == t or f.startswith(t + "/") for t in tops)]
        out += [f"{f}:1: owned by no module in {arch}" for f in scan if f.endswith(SRC) and not owner(mods, f)]
    scan = [f for f in scan if owner(mods, f)]
    idx = py_index([f for f in files if f.endswith(".py")])
    crates, crate_dirs, pkgs = manifests(repo, files, fset)
    edges = []
    for f in scan:
        text = read(os.path.join(repo, f))
        if f.endswith(".py"):
            found, err = py_edges(f, text, fset, idx)
            if err:
                out.append(f"{f}:{err[0]}: {err[1]}")
        elif f.endswith(".rs"):
            found = rs_edges(f, text, fset, crates)
        elif f.endswith(JS):
            found = js_edges(f, text, fset, pkgs)
        elif f.endswith("Cargo.toml"):
            found = cargo_edges(f, text, crates, crate_dirs)
        else:
            found = []
        edges += [(f, line, tgt, tonly, rest[0] if rest else None) for line, tgt, tonly, *rest in found]
    scanned, mgraph, fgraph, cross_py = set(scan), {}, {}, []
    for src, line, tgt, tonly, name in edges:
        a, b = owner(mods, src), owner(mods, tgt)
        if b and a != b and src.endswith(".py") and tgt.endswith(".py"):
            cross_py.append((src, line, tgt, b, name))
        if b and a != b:
            mgraph.setdefault(a, {}).setdefault(b, f"{src}:{line}")
            if b not in allowed[a]:
                out.append(f"{src}:{line}: module {a} imports {b} ({tgt}); {a} may depend on: "
                           f"{', '.join(sorted(allowed[a])) or '-'}")
        if src.endswith(".py") and tgt.endswith(".py") and tgt in scanned and not tonly:
            fgraph.setdefault(src, {}).setdefault(tgt, line)
    for cyc in cycles(mgraph):
        out.append(f"{mgraph[cyc[0]][cyc[1]]}: import cycle between modules: {' -> '.join(cyc)}")
    for cyc in cycles(fgraph):
        out.append(f"{cyc[0]}:{fgraph[cyc[0]][cyc[1]]}: import cycle: {' -> '.join(cyc)}")
    out += public_problems(repo, mods, idx, arch, cross_py)
    return list(dict.fromkeys(out)), len(mods), len(scan)


def main(argv=None):
    """Run the dependency cycle check from the command line and print its result.

    tags: command line, entry point, cycles, check, argparse, cli, exit code, report, architecture, repo, print, scan, paths
    """
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", help="scan only under these repo-relative paths; unowned source fails")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--arch", help="default: overhaul.toml [paths].architecture, else spec/ARCHITECTURE.md")
    args = ap.parse_args(argv)
    out, nmods, nfiles = check(args.repo, args.arch, args.paths)
    sys.stdout.reconfigure(errors="replace")
    last = f"CYCLES FAIL {len(out)} problems" if out else f"CYCLES OK {nmods} modules, {nfiles} files"
    print("\n".join(out + [last]))
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
