"""leaks.py, the one leak check of a push (agent-tools plan AT3, part AT3d): generic shapes (e-mail, private IP, user
paths), credential shapes and a private term list, over a range's added lines, new file names and commit messages.
Planted values are built at run time, so this file holds none of the shapes it plants (the door scans it too).

  py -3 tests/test_leaks.py
"""
from __future__ import annotations

import subprocess, sys, tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import leaks  # noqa: E402
from testcheck import check, done  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="test-leaks-"))
IDENT = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false")
TERM = "zor" + "blax"  # an invented private term
IP = "192." + "168.40.7"
KEY = ("-----BEGIN " + "OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n"
       "-----END " + "OPENSSH PRIVATE KEY-----\n")
TOKEN = '{"claudeAiOauth": {"' + "access" + 'Token": "' + "sk-" + "ant-oat01-" + "Q" * 40 + '"}}'


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def repo(name: str) -> tuple[Path, str]:
    r = TMP / name
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    (r / "README.md").write_text("base\n", encoding="utf-8")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    return r, git(r, "rev-parse", "HEAD")


def commit(r: Path, files: dict[str, str], msg: str = "change") -> str:
    for rel, text in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(text, encoding="utf-8", newline="\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", msg)
    return git(r, "rev-parse", "HEAD")


def term_list(body: bytes, name: str = "terms.txt") -> Path:
    p = TMP / name
    p.write_bytes(body)
    return p


def range_verdict(files: dict[str, str], msg: str = "change", terms: Path | None = None) -> leaks.LeakVerdict:
    r, base = repo(f"r{len(list(TMP.iterdir()))}")
    head = commit(r, files, msg)
    return leaks.check_range(r, base, head, leaks.load_terms(terms) if terms else None)


def shapes(v: leaks.LeakVerdict) -> set[str]:
    return {h.shape for h in v.hits}


TERMS = term_list(f"{TERM}\nallow https://example.org/{TERM}-public\n".encode())


def test_plan_cases() -> None:
    v = range_verdict({"docs/a.md": f"built for {TERM.upper()}\n"}, terms=TERMS)
    check("a planted term in an added line is refused, case-folded as grep -i",
          not v.ok and v.hits[0].kind == "term", v)
    check("the hit names the list line, never the term",
          "term:1" in shapes(v) and TERM not in v.line().lower(), v.line())
    v = range_verdict({"docs/b.md": f"ssh to {IP} first\n"})
    check("a private IP is refused", shapes(v) == {"private-ip"}, v)
    v = range_verdict({"docs/c.md": "keys:\n" + KEY})
    check("an OpenSSH private-key block is refused", "private-key" in shapes(v), v)
    v = range_verdict({"docs/d.md": "fine\n"}, msg="copied creds\n\n" + TOKEN)
    check("a .credentials.json token in a commit message is refused", {"token-field", "anthropic-key"} <= shapes(v)
          and {h.source for h in v.hits} == {"message"}, v)
    check("no hit line prints the secret",
          all("Q" * 20 not in str(h) for h in v.hits) and "Q" * 20 not in v.line(), v.line())


def test_no_term_file_in_public_repo() -> None:
    top = Path(git(SCRIPTS, "rev-parse", "--show-toplevel"))
    tracked = git(top, "ls-files").splitlines()
    check("no term list is tracked in the public repo", not [p for p in tracked if "leak" in p.lower()
                                                            and p.lower().endswith(".txt")], tracked[:0])


def test_credentials() -> None:
    for name, text in (("anthropic-key", "sk-" + "ant-api03-" + "a1" * 20), ("github-token", "gh" + "p_" + "A1" * 18),
                       ("github-token", "gh" + "o_" + "b2" * 18), ("github-pat", "github" + "_pat_" + "C3" * 20),
                       ("aws-key", "AK" + "IA" + "Q2ZX" * 4),
                       ("token-field", '"refresh' + 'Token": "' + "r" * 30 + '"')):
        v = range_verdict({"src/k.py": f"k = {text}\n"})
        check(f"a {name} is refused", name in shapes(v), v)
    v = range_verdict({"src/ok.py": 'prefix = "sk-' + 'ant-"\naccessToken = load()\n'})
    check("a bare prefix or an unquoted token variable is no credential", v.ok, v)


def test_generic() -> None:
    for name, text in (("user-path", "C:" + "\\Users\\" + "alex\\x"), ("user-path", "/home/" + "alex/x"),
                       ("user-path", "/Users/" + "alex/x"), ("email", "mail alex@" + "corp.io"),
                       ("private-ip", "10." + "2.3.4"), ("private-ip", "172." + "20.1.9")):
        v = range_verdict({"n.md": text + "\n"})
        check(f"a {name} ({text[:12]}...) is refused", shapes(v) == {name}, v)
    v = range_verdict({"n.md": "Co-Authored-By: a <noreply@" + "anthropic.com>\nby 1+a@" + "users.noreply.github.com\n"
                       "see C:" + "\\Users\\<you>\\x and /home/" + "runner/work, ip 127.0.0.1\n"
                       "or 10.0.0.256.1, v1.10.2.3.4, git@" + "github.com:x/y.git, user@" + "example.com\n"
                       "t@" + "example.invalid, C:/" + "Users/u/x\n"})
    check("noreply and example addresses, placeholder users, loopback and versions pass", v.ok, v)


def test_names_and_messages() -> None:
    v = range_verdict({f"skills/{TERM}/ok.md": "fine\n"}, terms=TERMS)
    check("a new file's name is scanned", [h.source for h in v.hits] == ["file"], v)
    v = range_verdict({"a.md": "fine\n"}, msg=f"fix for the {TERM} site", terms=TERMS)
    check("a commit message is scanned", [h.source for h in v.hits] == ["message"], v)
    r, base = repo("old")
    commit(r, {"keep.md": f"{TERM}\n"})
    mid = git(r, "rev-parse", "HEAD")
    head = commit(r, {"keep.md": f"{TERM}\nmore\n"})
    v = leaks.check_range(r, mid, head, leaks.load_terms(TERMS))
    check("only added lines are judged: a term already on the base is not re-flagged", v.ok, v)
    check("the hit names path and line", range_verdict({"d/e.md": "x\ny " + IP + "\n"}).hits[0].where == "d/e.md:2")
    v = range_verdict({"d/f.md": "++ a nested diff line " + IP + "\nok\n--- b\n" + IP + "\n"})
    check("an added line starting `++ ` or `-- ` is judged, and later lines keep their place",
          [h.where for h in v.hits] == ["d/f.md:1", "d/f.md:4"], v)


def test_term_list() -> None:
    v = range_verdict({"README.md": f"see https://example.org/{TERM}-public\n"}, terms=TERMS)
    check("an allow line's exact string is cut before judging", v.ok, v)
    v = range_verdict({"x.md": "C:" + "\\Users\\x and Q:/y\n"}, terms=term_list(b"\\bQ:[\\/]\r\n\r\n", "ere.txt"))
    check("a CRLF list loads, and an ERE bracket's backslash is literal as in grep -E", "term:1" in shapes(v), v)
    v = range_verdict({"x.md": "at Q:\\work\n"}, terms=term_list(b"\\bQ:[\\/]\n", "ere2.txt"))
    check("[\\/] matches a backslash as grep -E does", "term:1" in shapes(v), v)
    for name, body, want in (("missing", None, "no leak list"), ("blank", b"\r\n \n\n", "no leak list"),
                             ("allow-only", b"allow x\n", "no leak list"), ("bad", b"(\n", "bad leak list")):
        p = TMP / f"list-{name}.txt"
        if body is not None:
            p.write_bytes(body)
        try:
            leaks.load_terms(p)
            got = "loaded"
        except leaks.Refused as e:
            got = str(e)
        check(f"a {name} list refuses ({want}), never passes", got.startswith(want), got)


def test_cli() -> None:
    r, base = repo("cli")
    head = commit(r, {"a.md": f"{TERM} and {IP}\n"})
    run = [sys.executable, str(SCRIPTS / "leaks.py"), "--range", f"{base}..{head}", "--cwd", str(r)]
    out = subprocess.run([*run, "--terms", str(TERMS)], capture_output=True, text=True)
    last = out.stdout.strip().splitlines()[-1]
    check("a hit exits 1 with LEAKS FOUND last", out.returncode == 1 and last.startswith("LEAKS FOUND 2"), out.stdout)
    out = subprocess.run([*run, "--terms", str(TMP / "none.txt")], capture_output=True, text=True)
    check("a named term list that is missing exits 2", out.returncode == 2
          and out.stdout.strip().endswith(f"({TMP / 'none.txt'})")
          and "LEAKS REFUSED no leak list" in out.stdout, out.stdout)
    clean = commit(r, {"b.md": "fine\n"})
    out = subprocess.run([*run[:2], "--range", f"{head}..{clean}", "--cwd", str(r)], capture_output=True, text=True)
    check("with no term list the verdict line says so",
          out.returncode == 0 and "no term list" in out.stdout, out.stdout)
    out = subprocess.run([*run[:2], "--range", "nope..HEAD", "--cwd", str(r)], capture_output=True, text=True)
    check("a range git cannot read refuses (exit 2), never passes",
          out.returncode == 2 and "LEAKS REFUSED" in out.stdout, out)


def test_pre_push() -> None:
    """The pre-push hook's entry: git's `<local ref> <local sha> <remote ref> <remote sha>` lines on stdin."""
    origin = TMP / "pp-origin.git"
    git(TMP, "init", "-q", "--bare", "-b", "main", str(origin))
    r, base = repo("pp")
    git(r, "remote", "add", "origin", str(origin))
    git(r, "push", "-q", "origin", "main")
    git(r, "fetch", "-q", "origin")
    git(r, "checkout", "-q", "-b", "wip")
    head = commit(r, {"a.md": f"for {TERM}\n"})
    zero = "0" * 40
    line = f"refs/heads/wip {head} refs/heads/wip {zero}\n"
    v = leaks.check_push(r, "origin", [line], leaks.load_terms(TERMS))
    check("a new branch is judged from its merge-base with the remote's main", shapes(v) == {"term:1"}, v.hits)
    fixed = commit(r, {"a.md": "for the project\n"}, "fix")
    v = leaks.check_push(r, "origin", [f"refs/heads/wip {fixed} refs/heads/wip {head}\n"], leaks.load_terms(TERMS))
    check("a force push of the fixed branch judges the whole branch, so a term an earlier commit added still hits "
          "until that commit is rewritten", shapes(v) == {"term:1"}, v.hits)
    v = leaks.check_push(r, "origin", [f"(delete) {zero} refs/heads/old {head}\n"], leaks.load_terms(TERMS))
    check("a delete adds nothing to judge", v.ok and v.texts == 0, v)
    run = [sys.executable, str(SCRIPTS / "leaks.py"), "--pre-push", "origin", "--cwd", str(r)]
    out = subprocess.run(run, input=line, capture_output=True, text=True, env={**__import__("os").environ,
                         "VH_LEAK_TERMS": str(TERMS)})
    check("the CLI reads the term list from VH_LEAK_TERMS and exits 1 on a hit",
          out.returncode == 1 and out.stdout.strip().endswith(f"(terms {TERMS})"), out.stdout)
    git(r, "config", "leaks.terms", str(TERMS))
    env = {k: v for k, v in __import__("os").environ.items() if k != "VH_LEAK_TERMS"}
    out = subprocess.run(run, input=line, capture_output=True, text=True, env=env)
    check("with no VH_LEAK_TERMS the git setting leaks.terms names the list", out.returncode == 1, out.stdout)
    git(r, "config", "leaks.terms", str(TMP / "gone.txt"))
    out = subprocess.run(run, input=line, capture_output=True, text=True, env=env)
    check("a named list that is missing refuses the push (exit 2)", out.returncode == 2, out.stdout)
    orphan = git(r, "commit-tree", git(r, "rev-parse", "HEAD^{tree}"), "-m", "root")
    out = subprocess.run([*run[:3], "nowhere", *run[4:]], input=f"refs/heads/x {orphan} refs/heads/x {zero}\n",
                         capture_output=True, text=True, env=env)
    check("a push with no base to judge from refuses, never passes", out.returncode == 2, out.stdout)


if __name__ == "__main__":
    for fn in (test_plan_cases, test_no_term_file_in_public_repo, test_credentials, test_generic,
               test_names_and_messages, test_term_list, test_cli, test_pre_push):
        fn()
    done()
