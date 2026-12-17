"""PB18v on trunk.py: the no-test refusal of a lane push, the `verifier` push (status cells only, no rows), and the
bookkeeping push after `move_verified` (none when the round has nothing to write).

Usage: py -3 tests/test_trunk_verifier.py"""
from __future__ import annotations

import subprocess, sys, tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import trunk as tk  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
from testcheck import check, done  # noqa: E402

SPEC = """# Functions

| id | phase | module | deps | entry | files | status | acceptance |
|---|---|---|---|---|---|---|---|
| F01 | 1 | a | - | cli:x | a.rs | {s1} | tests/acceptance/a.rs::test_a |
| F02 | 1 | a | - | cli:y | a.rs | planned | - |
"""


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(d, files: dict, base: str) -> str:
    git(d, "checkout", "-q", "--detach", base)
    for name, text in files.items():
        Path(d, name).parent.mkdir(parents=True, exist_ok=True)
        Path(d, name).write_text(text, encoding="utf-8")
    git(d, "add", "-A")
    git(d, "commit", "-qm", "c")
    return git(d, "rev-parse", "HEAD")


def log_for(t: tk.Trunk, base: str, sha: str) -> str:
    return f"CHECKED {sha} {t.patch_id(base, sha)}\nGATES OK\n"


with tempfile.TemporaryDirectory() as d:
    repo, st = Path(d) / "repo", Path(d) / "state"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    Path(repo, "spec").mkdir()
    Path(repo, "spec/FUNCTIONS.md").write_text(SPEC.format(s1="planned"), encoding="utf-8")
    Path(repo, "tests/acceptance").mkdir(parents=True)
    Path(repo, "tests/acceptance/a.rs").write_text("#[test]\nfn test_a() {\n    assert!(true);\n}\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "root")
    root = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "integ")
    git(repo, "branch", "verified")
    t = tk.Trunk(repo, st)

    a = commit(repo, {"a.rs": "a\n"}, root)
    code, why = t.push(a, root, log_for(t, root, a), rows=("F02",))
    check("a push naming a row with no own test is REFUSED", code == tk.REFUSED and "F02" in why, why)
    check("nothing moved", t.rev("integ") == root)
    code, rid = t.push(a, root, log_for(t, root, a), rows=("F01",))
    check("a row with an own test pushes", code == tk.PUSHED, rid)

    edit = commit(repo, {"tests/acceptance/a.rs": "#[test]\nfn test_a() {\n    assert!(false);\n}\n"}, a)
    code, why = t.push(edit, a, log_for(t, a, edit))
    check("a lane push editing an existing acceptance fn is REFUSED naming it", code == tk.REFUSED
          and "tests/acceptance/a.rs::test_a" in why and t.rev("integ") == a, why)
    added = commit(repo, {"tests/acceptance/n.rs": "#[test]\nfn test_n() {}\n"}, a)
    code, why = t.push(added, a, log_for(t, a, added))
    check("one adding a test file is PUSHED", code == tk.PUSHED, why)
    a = added
    sneaky = commit(repo, {"a.rs": "b\n"}, a)
    check("a verifier push of a non-cell change is REFUSED", t.push(sneaky, a, "", kind=tk.VERIFIER)[0] == tk.REFUSED)
    rowed = commit(repo, {"spec/FUNCTIONS.md": SPEC.format(s1="proven")}, a)
    check("a verifier push carries no rows", t.push(rowed, a, "", kind=tk.VERIFIER, rows=("F01",))[0] == tk.REFUSED)

    calls = []

    def nothing(sha: str, head: str) -> str:
        calls.append((sha, head))
        return ""

    out = t.verify(lambda sha: True, bookkeep=nothing)
    check("a round with nothing to write makes no bookkeeping push", out.verified == a and not out.bookkept
          and t.rev("integ") == a and calls == [(a, a)], out)

    b = commit(repo, {"b.rs": "b\n"}, a)
    check("b pushes", t.push(b, a, log_for(t, a, b), rows=("F01",))[0] == tk.PUSHED)
    cells = commit(repo, {"spec/FUNCTIONS.md": SPEC.format(s1="proven")}, b)
    out = t.verify(lambda sha: True, bookkeep=lambda sha, head: cells)
    check("a GREEN round's cells ride one verifier push after move_verified", out.verified == b
          and out.bookkept == cells and t.rev("integ") == cells and t.rev("verified") == b, out)
    r = t.receipts()[cells]
    check("its receipt is kind verifier, no rows, subject verifier: proven", (r.kind, r.rows, r.name) ==
          (tk.VERIFIER, (), tk.BOOKKEEPING))
    check("the next round reads the verifier push as an ordinary prefix", t.pushes()[0][0][0] == cells)
    out = t.verify(lambda sha: False, bookkeep=lambda sha, head: "x")
    check("a red round writes no cell", not out.bookkept and t.rev("integ") == cells)

done()
