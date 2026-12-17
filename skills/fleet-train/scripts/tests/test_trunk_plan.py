"""trunk.py's typed push kinds and the `--kind plan` door (PB18p): a plan push needs plan_land.py's PLAN LAND OK line
in its receipt, may change an unproven row's proof test (PLAN_TEST) and never a proven row's (PROVEN_TEST); a red plan
push alone is reverted as a lane push is; an unknown kind is refused at parse.

Usage: py -3 tests/test_trunk_plan.py"""
from __future__ import annotations

import contextlib, io, json, subprocess, sys, tempfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOME))
import trunk as tk  # noqa: E402

sys.path.append(str(Path(__file__).resolve().parents[3] / "overhaul-build" / "scripts"))
import plan_land  # noqa: E402
from testcheck import check, done  # noqa: E402

# J2's PushKind values (harness gatekit/lanes.py, origin/wip/build-J2-2); a plan push there is LANE with LaneKind PLAN
J2_PUSH_KINDS = {"lane", "sync", "revert", "proof", "reformat", "unrecorded", "verifier"}
J2_LANE_KINDS = {"local", "plan", "build", "fix", "area"}
SPEC = ("| id | phase | module | deps | entry | files | acceptance | status |\n|---|---|---|---|---|---|---|---|\n"
        "| P1 | 1 | m | - | - | src/p.rs | tests/acceptance/acc.rs::a_p1 | proven |\n"
        "| U1 | 1 | m | - | - | src/u.rs | tests/acceptance/acc.rs::a_u1 | planned |\n")
ACC = "#[test]\nfn a_p1() {\n    assert!(true);\n}\n\n#[test]\nfn a_u1() {\n    assert!(true);\n}\n"


def git(d, *a) -> str:
    return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(d, files: dict, base: str) -> str:
    if base:
        git(d, "checkout", "-q", "--detach", base)
    for name, text in files.items():
        Path(d, name).parent.mkdir(parents=True, exist_ok=True)
        Path(d, name).write_text(text, encoding="utf-8")
    git(d, "add", "-A")
    git(d, "commit", "-qm", " ".join(files))
    return git(d, "rev-parse", "HEAD")


def log_for(t: tk.Trunk, base: str, sha: str, plan_ok: bool = True) -> str:
    receipt = f"{plan_land.OK}: rows U1\n" if plan_ok else "unit ok\n"
    return f"CHECKED {sha} {t.patch_id(base, sha)}\n{receipt}GATES OK\n"


check("every kind but plan is one of J2's push kinds", {k.value for k in tk.PushKind} - {"plan"} <= J2_PUSH_KINDS)
check("plan is J2's plan lane", tk.PushKind.PLAN.value in J2_LANE_KINDS)
r = tk.Receipt("lane@x", "b", "s", "lane")
check("a receipt's kind is typed and equals its text", r.kind is tk.PushKind.LANE and r.kind == "lane")
try:
    tk.Receipt("x@x", "b", "s", "bogus")
    check("a receipt of an unknown kind raises", False)
except ValueError:
    check("a receipt of an unknown kind raises", True)
with contextlib.redirect_stderr(io.StringIO()):
    try:
        tk.main(["push", "--sha", "s", "--base", "b", "--log", "l", "--name", "n", "--kind", "bogus"])
        check("an unknown --kind is refused at parse", False)
    except SystemExit as e:
        check("an unknown --kind is refused at parse", e.code == 2, e.code)

with tempfile.TemporaryDirectory() as d:
    repo, st = Path(d) / "repo", Path(d) / "state"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    root = commit(repo, {"spec/FUNCTIONS.md": SPEC, "tests/acceptance/acc.rs": ACC}, "")
    git(repo, "branch", "integ")
    git(repo, "branch", "verified")
    t = tk.Trunk(repo, st)

    unproven = commit(repo, {"tests/acceptance/acc.rs": ACC.replace("fn a_u1() {\n    assert!(true)",
                                                                     "fn a_u1() {\n    assert!(false)")}, root)
    code, msg = t.push(unproven, root, log_for(t, root, unproven, plan_ok=False), tk.PushKind.PLAN, "plan-u1", ("U1",))
    check("a plan push without its PLAN LAND OK receipt is REFUSED", code == tk.REFUSED and t.rev("integ") == root, msg)
    code, msg = t.push(unproven, root, log_for(t, root, unproven), "plan", "plan-u1", ("U1",))
    check("with it, an unproven row's proof test edit (PLAN_TEST) is PUSHED", code == tk.PUSHED, msg)
    check("its receipt records kind plan", json.loads((st / "receipts.jsonl").read_text().splitlines()[-1])["kind"]
          == "plan")

    proven = commit(repo, {"tests/acceptance/acc.rs": ACC.replace("fn a_p1() {\n    assert!(true)",
                                                                   "fn a_p1() {\n    assert!(false)")}, unproven)
    code, msg = t.push(proven, unproven, log_for(t, unproven, proven), tk.PushKind.PLAN, "plan-p1", ("P1",))
    check("a proven row's proof test edit (PROVEN_TEST) is REFUSED naming it alone (its a_u1 edit is PLAN_TEST)",
          code == tk.REFUSED and msg.endswith(": tests/acceptance/acc.rs::a_p1") and t.rev("integ") == unproven, msg)
    check("the freeze set of any other kind is every row's changed proof test (PB18 widens the call to it)",
          t.frozen_tests(tk.PushKind.LANE, unproven, proven) == ("tests/acceptance/acc.rs::a_p1",
                                                                  "tests/acceptance/acc.rs::a_u1")
          and t.frozen_tests(tk.PushKind.LANE, root, unproven) == ("tests/acceptance/acc.rs::a_u1",))
    lane = commit(repo, {"tests/acceptance/acc.rs": ACC.replace("assert!(true)", "assert!(1 == 1)")}, unproven)
    code, msg = t.push(lane, unproven, f"CHECKED {lane} {t.patch_id(unproven, lane)}\nGATES OK\n", "lane", "l")
    check("a lane push needs no plan receipt (behaves as today)", code == tk.PUSHED, msg)

    r = t.verify(lambda sha: sha != unproven)
    check("green after the plan push: verified takes it", r.verified == lane, r)
    head = t.rev("integ")
    red = commit(repo, {"src/u.rs": "pub fn u() {}\n"}, head)
    check("push a red plan push", t.push(red, head, log_for(t, head, red), "plan", "plan-red", ("U1",))[0] == tk.PUSHED)
    r = t.verify(lambda sha: sha != red)
    reverted = json.loads((st / "reverted.jsonl").read_text().splitlines()[-1])
    check("a red plan push alone is reverted as a lane push is", r.culprit == red and reverted["reverted"]
          == [f"{head}..{red}"] and "src/u.rs" not in git(repo, "ls-tree", "-r", "--name-only", "integ"), r)

    (st / "hold.txt").write_text("held for a test\n", encoding="utf-8")
    head = t.rev("integ")
    held = commit(repo, {"src/v.rs": "pub fn v() {}\n"}, head)
    check("a hold holds a plan push as it holds a lane push",
          t.push(held, head, log_for(t, head, held), "plan", "plan-held")[0] == tk.HELD)

done()
