"""The verb registry (agent-tools.md AT5, function-tags.md 8h): `verbs.check` judges every verb call the same for the
hook and the server; `VERBS` has a row for each verb of the section 1 action map. The policy is a fake of the
`PolicyView` seam (TG13p's write_guard.Policy fills it). Run from the scripts dir:
  py -3 -m unittest tests.test_verbs
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import verbs  # noqa: E402
from verbs import Args, Kind, Param, Refusal, Verb  # noqa: E402

FIX = SCRIPTS / "tests" / "fixtures" / "verbs"
# Section 1's action map, every verb but TG15a's `claim` and `kit` (added with their owner).
ACTION_MAP = ("find", "show", "callers", "grep", "files", "test", "check", "precheck", "land", "rebase", "log", "diff",
              "status", "add", "commit", "wip", "restore", "start", "remove", "move", "fetch", "packet", "note")


class FakePolicy:
    """The PolicyView seam: Allowed is `src/`, readable is `src/` and `docs/`; canon refuses `..` (TG13p's rule)."""

    def __init__(self, scratch: Path, role: str = verbs.H_BUILDER):
        self.role, self.home, self.scratch = role, "skill", scratch
        self.repos = {"skill": object(), "harness": object()}
        self.trace = scratch / "trace.jsonl"

    def canon(self, raw: str) -> str:
        if ".." in raw.replace("\\", "/").split("/"):
            raise ValueError(f"{raw}: a path with ..")
        return raw.replace("\\", "/")

    def judge(self, path: str) -> bool:
        return path.startswith("src/")

    def may_read(self, path: str) -> bool:
        return path.startswith(("src/", "docs/"))

    def checkout(self, repo: str) -> Path:
        return self.scratch / repo


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.policy = FakePolicy(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, verb: str, /, **args) -> Args | Refusal:
        return verbs.check(verb, args, self.policy)

    def refused(self, verb: str, /, **args) -> Refusal:
        got = self.check(verb, **args)
        self.assertIsInstance(got, Refusal, got)
        return got

    def test_every_action_map_verb_has_a_row(self):
        self.assertEqual(sorted(set(ACTION_MAP) - {v.name for v in verbs.VERBS}), [])

    def test_names_are_unique_and_every_row_is_well_formed(self):
        names = [v.name for v in verbs.VERBS]
        self.assertEqual(len(names), len(set(names)))
        for v in verbs.VERBS:
            self.assertRegex(v.argv, r"^[a-z_]+:[a-z_]+$", v.name)  # an owner's builder, never argv written here
            self.assertTrue(v.roles and v.budget_secs > 0 and v.step, v.name)

    def test_a_verb_with_no_policy_refuses(self):
        got = verbs.check("status", {}, None)
        self.assertIsInstance(got, Refusal)
        self.assertIn("unfenced: run the CLI", str(got))

    def test_an_unknown_verb_or_param_refuses(self):
        self.assertIn("no verb", str(self.refused("bash")))
        self.assertIn("no parameter", str(self.refused("status", porcelain=True)))

    def test_a_caller_typed_policy_or_session_refuses(self):  # the hook fills them; a caller never types them
        self.assertIn("filled by the hook", str(self.refused("status", policy="/x")))
        self.assertIn("filled by the hook", str(self.refused("status", session="s")))

    def test_a_role_outside_the_verb_refuses(self):
        self.policy.role = verbs.CLOUD_SETUP
        self.assertIn("role", str(self.refused("commit", message="m")))
        self.assertIsInstance(self.check("fetch"), Args)
        self.policy.role = verbs.H_BUILDER
        self.assertIn("role", str(self.refused("land", repo="skill")))  # cloud roles only

    def test_required_and_types(self):
        self.assertIn("required", str(self.refused("commit")))
        self.assertIn("a string", str(self.refused("commit", message=7)))
        self.assertIn("true or false", str(self.refused("log", trunk="yes")))

    def test_text_is_printable_and_capped(self):
        self.assertEqual(self.check("commit", message="--policy /x")["message"], "--policy /x")  # data, one value
        self.assertIn("printable", str(self.refused("commit", message="a\x1b[2Jb")))
        self.assertIn("4096", str(self.refused("commit", message="x" * 4097)))

    def test_name_never_starts_with_a_dash_or_holds_dotdot(self):
        self.assertEqual(self.check("start", repo="skill", name="at5-lane")["name"], "at5-lane")
        for bad in ("-x", "a..b", "a/b", ""):
            self.assertIsInstance(self.check("start", repo="skill", name=bad), Refusal, bad)

    def test_repo_key_is_a_key_of_the_policy(self):
        self.assertIsInstance(self.check("rebase", repo="skill", action="start"), Args)
        self.assertIn("repos", str(self.refused("rebase", repo="other", action="start")))

    def test_choice_is_closed(self):
        self.assertIn("one of", str(self.refused("rebase", repo="skill", action="skip")))

    def test_allowed_path_goes_through_canon_and_judge(self):
        self.assertEqual(self.check("add", paths=["src\\a.py"])["paths"], ("src/a.py",))
        self.assertIn("outside Allowed", str(self.refused("add", paths=["docs/a.md"])))
        self.assertIn("..", str(self.refused("restore", paths=["src/../x"])))
        self.assertIn("outside Allowed", str(self.refused("move", src="src/a.py", dst="tests/a.py")))

    def test_read_path_goes_through_may_read(self):
        self.assertEqual(self.check("grep", pattern="x", files=["docs/a.md"])["files"], ("docs/a.md",))
        self.assertIn("not readable", str(self.refused("grep", pattern="x", files=["secret/id"])))
        self.assertIn("at least one", str(self.refused("grep", pattern="x", files=[])))

    def test_run_id_is_a_run_record_under_scratch(self):
        runs = self.policy.scratch / verbs.RUNS_DIR
        runs.mkdir()
        (runs / "0123456789ab.json").write_text("{}", encoding="utf-8")
        self.assertIsInstance(self.check("test", resume="0123456789ab"), Args)
        self.assertIn("no run record", str(self.refused("test", resume="ffffffffffff")))
        self.assertIn("12 hex", str(self.refused("test", resume="../../etc")))

    def test_int_at_most(self):
        v = Verb("t", "m", (Param("n", Kind.INT_AT_MOST, limit=5),), "m:argv", frozenset({verbs.H_BUILDER}), "s", 1)
        self.assertEqual(verbs.check(v, {"n": 5}, self.policy)["n"], 5)
        for bad in (6, -1, True, "3"):
            self.assertIsInstance(verbs.check(v, {"n": bad}, self.policy), Refusal, bad)

    def test_a_param_is_typed_at_construction(self):
        for bad in (lambda: Param("c", Kind.CHOICE), lambda: Param("n", Kind.INT_AT_MOST),
                    lambda: Param("f", Kind.FLAG, values=("a",)), lambda: Param("-x", Kind.TEXT)):
            self.assertRaises(ValueError, bad)

    def test_args_are_read_only(self):
        got = self.check("commit", message="m")
        with self.assertRaises(TypeError):
            got["message"] = "n"  # type: ignore[index]


class Faces(unittest.TestCase):
    def test_a_cli_line_finds_its_verb(self):
        for line, verb in ((["py", "-3", "C:/s/land.py", "test", "--json"], "test"),
                           (["python3", "land.py", "gate", "lint"], "check"),
                           (["py", "-3", "lanegit.py", "rebase", "--continue"], "rebase"),
                           (["py", "-3", "harness.py", "note", "x"], "note"),
                           (["py", "-3", "feasibility.py", "packet", "b.md", "--embed"], "packet")):
            self.assertEqual(verbs.verb_for(line), verb, line)
        for line in (["py", "-3", "-"], ["py", "-3", "scratch.py"], ["py", "-c", "print(1)"], ["py"]):
            self.assertIsNone(verbs.verb_for(line), line)

    def test_the_fixture_transcripts_py_segments_each_map_or_count_as_hand_back(self):
        segments = json.loads((FIX / "py_segments.json").read_text(encoding="utf-8"))
        routes = verbs.py_routes(segments)
        self.assertEqual(sum(routes.mapped.values()) + len(routes.hand_back), len(segments))
        self.assertEqual(dict(routes.mapped), {"test": 2, "check": 1, "note": 1, "packet": 1, "find": 1})
        self.assertEqual(len(routes.hand_back), 3)


if __name__ == "__main__":
    unittest.main()
