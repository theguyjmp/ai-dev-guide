"""index_api.py: the capability INDEX, the semantic duplicate gate and the ranked INDEX lines in the briefs (pass E)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import archmap  # noqa: E402
import drive  # noqa: E402
import index_api  # noqa: E402
import land  # noqa: E402
import tags  # noqa: E402
import tracelog  # noqa: E402
import vocab  # noqa: E402
from test_drive import Toy, put  # noqa: E402

ARCH = """# Architecture

## Module core
Paths: crates/core/
Depends on: -

## Module store
Paths: crates/store/
Depends on: core

## Module doc
Paths: crates/doc/
Depends on: core

## Module samples
Paths: crates/samples/
Depends on: core

## Module tools
Paths: tools/
Depends on: -
"""

# Copies of the the pilot project helpers the 2026-11-10 manager review found duplicated (bae1ce5), plus distinct neighbours.
CORE = '''//! The shared refusal type.

/// Why a verb refused.
#[derive(Debug, Clone, PartialEq)]
pub struct Refusal {
    pub code: ErrorCode,
    pub message: String,
    pub field: Option<String>,
}

/// The refusal classes.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ErrorCode {
    InvalidArgs,
    Corrupt,
}

impl Refusal {
    /// A refusal with `code` and `message`.
    pub fn new(code: ErrorCode, message: &str) -> Self {
        Self { code, message: message.to_owned(), field: None }
    }

    /// The same refusal naming `field`.
    #[must_use]
    pub fn with_field(mut self, field: &str) -> Self {
        self.field = Some(field.to_owned());
        self
    }
}

/// An `invalid-args` refusal naming `field`.
pub fn invalid(message: &str, field: &str) -> Refusal {
    Refusal::new(ErrorCode::InvalidArgs, message).with_field(field)
}

/// The corrupt-data refusal with `message`.
pub fn corrupt(message: String) -> Refusal {
    Refusal::new(ErrorCode::Corrupt, &message)
}

/// True when the relative path `p` stays inside the data directory.
pub fn stays_inside(p: &str) -> bool {
    !p.split('/').any(|c| c == "..")
}

/// The angle `deg` folded into 0..360 degrees.
pub fn fold_angle(deg: f64) -> f64 {
    deg.rem_euclid(360.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn helper_in_tests() -> u32 {
        1
    }

    #[test]
    fn invalid_names_field() {
        assert_eq!(invalid("m", "f").field.as_deref(), Some("f"));
    }
}
'''

MEMORY = '''use serde_json::Value;
use app_core::{invalid, Refusal};

/// Why `text` is not a valid note, or `None`.
fn text_problem(text: &str) -> Option<String> {
    if text.trim().is_empty() { Some("`text` must not be blank".to_owned()) } else { None }
}

/// The `text` param, validated.
fn text_param(params: &Value) -> Result<String, Refusal> {
    let text = params["text"]
        .as_str()
        .ok_or_else(|| invalid("`text` must be a string", "text"))?;
    match text_problem(text) {
        Some(why) => Err(invalid(&why, "text")),
        None => Ok(text.to_owned()),
    }
}

/// The optional `tags` param (absent means none), validated.
fn tags_param(params: &Value) -> Result<Vec<String>, Refusal> {
    match params.get("tags") {
        None => Ok(Vec::new()),
        Some(v) => v
            .as_array()
            .map(|a| a.iter().filter_map(|t| t.as_str().map(str::to_owned)).collect())
            .ok_or_else(|| invalid("`tags` must be a list", "tags")),
    }
}
'''

READ = '''use serde_json::Value;
use app_core::{invalid, Refusal};

/// A parsed read query.
struct Query {
    ids: Vec<u64>,
    exhaustive: bool,
}

/// Reads and checks `ids` and `exhaustive`.
fn parse_query(params: &Value) -> Result<Query, Refusal> {
    let ids = params["ids"].as_array().ok_or_else(|| invalid("`ids` must be a list", "ids"))?;
    let ids = ids.iter().filter_map(Value::as_u64).collect();
    let exhaustive = params["exhaustive"].as_bool().unwrap_or(false);
    Ok(Query { ids, exhaustive })
}
'''

GENERATE = '''use serde_json::Value;
use app_core::{invalid, stays_inside, Refusal};

/// Param `field` as a whole number from 0.
fn whole(params: &Value, field: &str, message: &str) -> Result<u64, Refusal> {
    params[field]
        .as_u64()
        .ok_or_else(|| invalid(message, field))
}

/// The `path` param: a non-blank relative path that stays inside the data directory.
fn path_param(params: &Value) -> Result<String, Refusal> {
    match params["path"].as_str() {
        Some(p) if !p.trim().is_empty() && stays_inside(p) => Ok(p.to_owned()),
        _ => Err(invalid("`path` must be a relative path", "path")),
    }
}

/// The triangle count of a box mesh with `n` cells per side.
fn box_triangles(n: u32) -> u64 {
    12 * u64::from(n) * u64::from(n)
}
'''

TOOLS = '''"""Build helpers."""


def load_rows(path: str) -> list[dict]:
    """The CSV rows of path as dicts."""
    return []


def _slug(text: str) -> str:
    """text lower-cased with dashes for spaces."""
    return text.lower().replace(" ", "-")


class Report:
    """One build report."""

    def add(self, line: str) -> None:
        """Append a line."""
        self.lines.append(line)
'''

BASE = {"crates/core/src/lib.rs": CORE, "crates/store/src/memory.rs": MEMORY,
        "crates/store/src/paged/read.rs": READ, "crates/samples/src/generate.rs": GENERATE, "tools/build.py": TOOLS}

# The 4 review pairs, each a branch adding the private copy (new path, its text, the helper to reuse)
COPY_READ = READ + '''
/// An `invalid-args` refusal naming `field`.
pub fn invalid(field: &str, message: &str) -> Refusal {
    Refusal::new(ErrorCode::InvalidArgs, message).with_field(field)
}
'''
BAD_PARAM = '''/// The `invalid-args` refusal on param `field` with `message`.
fn bad_param(field: &str, message: &str) -> app_core::Refusal {
    app_core::Refusal::new(app_core::ErrorCode::InvalidArgs, message).with_field(field)
}
'''
WHOLE = '''use serde_json::Value;
use app_core::{invalid, Refusal};

/// The optional whole-number param `field`, `default` when absent; `message` when it is not a u64.
pub fn whole(params: &Value, field: &str, default: u64, message: &str) -> Result<u64, Refusal> {
    match params.get(field) {
        None => Ok(default),
        Some(v) => v.as_u64().ok_or_else(|| invalid(message, field)),
    }
}
'''
TEXT_PARAM = '''/// The string param `field` when it passes `ok`.
///
/// # Errors
/// `invalid-args` with field `field` and `message` when the param is missing, not a string or
/// fails `ok`.
pub fn text_param<'p>(
    params: &'p serde_json::Value,
    field: &str,
    ok: fn(&str) -> bool,
    message: &str,
) -> Result<&'p str, app_core::Refusal> {
    params[field]
        .as_str()
        .filter(|s| ok(s))
        .ok_or_else(|| app_core::invalid(message, field))
}
'''
PAIRS = [("crates/store/src/paged/read.rs", COPY_READ, "crates/core/src/lib.rs::invalid"),
         ("crates/doc/src/lib.rs", BAD_PARAM, "crates/core/src/lib.rs::invalid"),
         ("crates/store/src/paged/children.rs", WHOLE, "crates/samples/src/generate.rs::whole"),
         ("crates/doc/src/lib.rs", TEXT_PARAM, "crates/store/src/memory.rs::text_param")]

DISTINCT = '''use serde_json::Value;
use app_core::{invalid, Refusal};

/// A parsed children query.
struct Query {
    id: u64,
    offset: u64,
}

/// Reads and checks `id` and `offset`.
fn parse_query(params: &Value) -> Result<Query, Refusal> {
    let id = params["id"].as_u64().ok_or_else(|| invalid("`id` must be a whole number", "id"))?;
    let offset = params["offset"].as_u64().unwrap_or(0);
    Ok(Query { id, offset })
}

/// The area of the triangle `a`, `b`, `c`.
fn triangle_area(a: [f64; 3], b: [f64; 3], c: [f64; 3]) -> f64 {
    let u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    let v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    let x = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    0.5 * (x[0] * x[0] + x[1] * x[1] + x[2] * x[2]).sqrt()
}

/// The page of `ids` from `offset`, at most `limit` long.
fn page(ids: &[u64], offset: usize, limit: usize) -> Vec<u64> {
    ids.iter().skip(offset).take(limit).copied().collect()
}

/// Runs `store.children` for row R0102.
pub fn run(params: &Value) -> Result<Value, Refusal> {
    todo!("R0102")
}
'''


# An edited move: base has two alike `apply`s; the change moves the first and edits a path inside its body
POST = ("crates/store/src/post.rs", "crates/store/src/invoice/post.rs")
POST_RS = '''use app_core::Refusal;

/// Posts `amount` to the invoice `id` in the ledger and returns its new total.
pub fn apply(ledger: &mut Ledger, id: u64, amount: u64) -> Result<u64, Refusal> {
    let entry = ledger.entry(id).ok_or_else(|| app_core::invalid("unknown invoice", "id"))?;
    entry.total += amount;
    crate::journal::record(ledger, id)?;
    Ok(entry.total)
}
'''
REVISE_RS = POST_RS.replace("Posts `amount` to the invoice", "Adds `amount` to the revision").replace(
    "unknown invoice", "unknown revision")
CREDIT_RS = '''use app_core::Refusal;

/// Credits `amount` to the account `id` in the ledger and returns its new balance.
pub fn apply(ledger: &mut Ledger, id: u64, amount: u64) -> Result<u64, Refusal> {
    let account = ledger.account(id).ok_or_else(|| app_core::invalid("unknown account", "id"))?;
    account.balance -= amount;
    crate::audit::note(ledger, id)?;
    Ok(account.balance)
}
'''


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        put(self.repo / "spec" / "ARCHITECTURE.md", ARCH)
        for p, text in BASE.items():
            put(self.repo / p, text)
        git(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                     ("core.autocrlf", "false")):
            git(self.repo, "config", k, v)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "base")
        self.mods = archmap.read(ARCH).declared_paths()
        index_api._AT.clear()

    def branch(self, name, files):
        git(self.repo, "checkout", "-q", "-b", name, "main")
        for p, text in files.items():
            put(self.repo / p, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", name)
        git(self.repo, "checkout", "-q", "main")
        return list(files)

    def problem(self, name, files):
        changed = self.branch(name, files)
        return index_api.semantic_problem(self.repo, "main", name, changed, self.mods)

    def moved(self, name, moves, renames=True, files=None):
        """A branch that `git mv`s each (old, new) of moves, then writes files; the changed list as the gate's callers
        read it: a plain `git diff --name-only` names only a rename's new path (renames=False: both paths)."""
        git(self.repo, "checkout", "-q", "-b", name, "main")
        for old, new in moves:
            (self.repo / new).parent.mkdir(parents=True, exist_ok=True)
            git(self.repo, "mv", old, new)
        for p, text in (files or {}).items():
            put(self.repo / p, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", name)
        git(self.repo, "checkout", "-q", "main")
        return git(self.repo, "diff", "--name-only", "-M" if renames else "--no-renames", "main", name).split()


class TestIndex(Repo):
    def test_index_lists_pub_and_private_items_of_rust_and_python(self):
        written = index_api.write(self.repo, self.mods)
        self.assertEqual(written, ["spec/INDEX.md", "spec/index/core.md", "spec/index/doc.md",
                                   "spec/index/samples.md", "spec/index/store.md", "spec/index/tools.md"])
        core = (self.repo / "spec/index/core.md").read_text(encoding="utf-8")
        self.assertIn("crates/core/src/lib.rs:33  pub fn invalid(message: &str, field: &str) -> Refusal  "
                      "// An `invalid-args` refusal naming `field`.\n", core)
        self.assertNotIn("[purpose: ", core)  # tokens are computed from the items, never stored (2026-11-15)
        self.assertIn("pub struct Refusal  // Why a verb refused.", core)
        self.assertIn("pub method Refusal::with_field(mut self, field: &str) -> Self", core)
        self.assertNotIn("helper_in_tests", core)  # cfg(test) items are not capabilities
        self.assertNotIn("invalid_names_field", core)
        gen = (self.repo / "spec/index/samples.md").read_text(encoding="utf-8")
        self.assertIn("crates/samples/src/generate.rs:5  fn whole(params: &Value, field: &str, message: &str) -> "
                      "Result<u64, Refusal>  // Param `field` as a whole number from 0.", gen)  # private helper
        tools = (self.repo / "spec/index/tools.md").read_text(encoding="utf-8")
        self.assertIn("tools/build.py:4  pub fn load_rows(path: str) -> list[dict]  // The CSV rows of path as dicts.",
                      tools)
        self.assertIn("tools/build.py:9  fn _slug(text: str) -> str", tools)
        self.assertIn("pub method Report::add(self, line: str) -> None", tools)
        summary = (self.repo / "spec/INDEX.md").read_text(encoding="utf-8")
        self.assertIn("| core | 8 |", summary)
        self.assertIn(index_api.HEADER, summary)
        lines = index_api.find(str(self.repo), "build an invalid args refusal naming the field", top=3)
        self.assertIn("pub fn invalid(message: &str, field: &str)", lines[0])
        self.assertEqual(index_api.find(str(self.repo), "zebra"), [])

    def test_output_is_deterministic_and_check_sees_staleness(self):
        index_api.write(self.repo, self.mods)
        first = {p: (self.repo / p).read_text(encoding="utf-8") for p in ("spec/INDEX.md", "spec/index/core.md")}
        index_api.write(self.repo, self.mods)
        self.assertEqual(first, {p: (self.repo / p).read_text(encoding="utf-8") for p in first})
        self.assertEqual(index_api.main([str(self.repo), "--check"]), 0)
        put(self.repo / "crates/core/src/extra.rs", "/// More.\npub fn more() -> u8 {\n    1\n}\n")
        self.assertEqual(index_api.main([str(self.repo), "--check"]), 1)

    def test_land_stages_the_regenerated_index(self):
        put(self.repo / "crates/core/src/extra.rs", "/// More.\npub fn more() -> u8 {\n    1\n}\n")
        self.assertTrue(land.stage_index(str(self.repo), "spec/ARCHITECTURE.md"))
        staged = git(self.repo, "diff", "--cached", "--name-only").split()
        self.assertIn("spec/index/core.md", staged)
        self.assertIn("spec/INDEX.md", staged)
        self.assertIn("crates/core/src/extra.rs:2  pub fn more() -> u8  // More.",
                      (self.repo / "spec/index/core.md").read_text(encoding="utf-8"))


class TestFindTraced(Repo):
    """--find is the search door the briefs name: with a run's lane env it records one SEARCH event (ALL-AT-ONCE
    `searched`), without one it searches as before, and a half-set lane is refused before searching."""

    def find_cli(self, env):
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            code = index_api.main([str(self.repo), "--find", "build an invalid args refusal", "--top", "2"])
        return code, out.getvalue()

    def test_a_lane_search_records_one_search_event_with_its_hit_count(self):
        index_api.main([str(self.repo)])
        trace = Path(self.tmp.name) / "trace"
        code, out = self.find_cli({"OVERHAUL_TRACE": str(trace), "OVERHAUL_ROW": "R0101", "OVERHAUL_RUN": "r1"})
        got = tracelog.read(trace).events
        self.assertEqual((code, len(got), got[0].kind, got[0].row, got[0].run, got[0].step), (0, 1, tracelog.Kind.SEARCH,
                         "R0101", "r1", "find"))
        self.assertEqual(tracelog.payload(got[0]), tracelog.Search("build an invalid args refusal", 2))
        self.assertEqual(len(out.splitlines()), 2)

    def test_no_lane_writes_nothing_and_a_half_lane_is_refused_before_searching(self):
        index_api.main([str(self.repo)])
        trace = Path(self.tmp.name) / "trace"
        clear = {k: "" for k in tracelog.SEARCH_ENV.values()}
        self.assertEqual(self.find_cli(clear)[0], 0)
        code, out = self.find_cli({**clear, "OVERHAUL_TRACE": str(trace)})
        self.assertEqual(code, 2)
        self.assertIn("SEARCH NOT TRACED", out)
        self.assertNotIn("invalid(", out)
        self.assertFalse(trace.exists())


class TestTestKit(unittest.TestCase):
    FILES = ["tests/kit/lib.rs", "tests/kit/util.py", "tests/foo.rs", "crates/core/tests/bar.rs", "crates/core/src/lib.rs"]

    def test_a_module_naming_the_tests_folder_is_indexed_and_other_test_files_stay_out(self):
        got = index_api.source_files(self.FILES, {"kit": ["tests/kit"], "core": ["crates/core/"]})
        self.assertEqual(got, {"kit": ["tests/kit/lib.rs", "tests/kit/util.py"], "core": ["crates/core/src/lib.rs"]})
        self.assertEqual(index_api.source_files(self.FILES, {"core": ["crates/core/"]}),
                         {"core": ["crates/core/src/lib.rs"]})

    def test_the_kits_public_items_are_indexed_but_test_functions_are_not(self):
        texts = {"tests/kit/util.py": "def make_entry(x):\n    \"\"\"A ready entry.\"\"\"\n    return x\n\n\ndef test_it():\n    pass\n",
                 "tests/kit/lib.rs": "/// A helper.\npub fn build_world() -> u8 {\n    1\n}\n"}
        built = index_api.build(texts.__getitem__, sorted(texts), {"kit": ["tests/kit"]})
        self.assertEqual([(i["name"], i["vis"]) for i in built["kit"]], [("build_world", "pub"), ("make_entry", "pub")])


class TestSemanticGate(Repo):
    def test_catches_the_four_pilot_pairs(self):
        for k, (path, text, owner) in enumerate(PAIRS):
            with self.subTest(owner=owner, path=path):
                msg = self.problem(f"pair{k}", {path: text})
                self.assertIn(f"reuse {owner}", msg)
                self.assertIn("semantic duplicate (dup_semantic_min 0.7)", msg)

    def test_passes_distinct_helpers_a_move_and_plan_stubs(self):
        self.assertEqual(self.problem("distinct", {"crates/store/src/paged/children.rs": DISTINCT}), "")
        head, rest = MEMORY.split("/// Why `text`", 1)
        text_part, tags_part = rest.split("/// The optional `tags`", 1)
        moved = {"crates/store/src/memory.rs": head + "/// The optional `tags`" + tags_part,
                 "crates/store/src/notes.rs": head + "/// Why `text`" + text_part}
        self.assertEqual(self.problem("move", moved), "")

    def test_threshold_zero_is_off_and_gate_names_the_owner_line(self):
        changed = self.branch("copy", {PAIRS[0][0]: PAIRS[0][1]})
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "copy", changed, self.mods, 2.0), "")
        msg = index_api.semantic_problem(self.repo, "main", "copy", changed, self.mods)
        self.assertIn("new `invalid` (crates/store/src/paged/read.rs:", msg)
        self.assertIn("(line 33)", msg)

    def test_a_renamed_file_is_no_duplicate_of_its_old_path(self):
        """The rename's old path reaches the gate in no changed list (git's rename detection names the new path
        only), yet its functions are gone at head: never a reuse target."""
        moves = [("crates/samples/src/generate.rs", "crates/samples/src/gen/whole.rs")]
        changed = self.moved("rename", moves)
        self.assertEqual(changed, ["crates/samples/src/gen/whole.rs"])
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "rename", changed, self.mods), "")

    def test_a_changed_list_naming_a_path_deleted_at_head_is_read(self):
        moves = [("crates/samples/src/generate.rs", "crates/samples/src/gen/whole.rs")]
        changed = self.moved("rename-both", moves, renames=False)
        self.assertEqual(sorted(changed), ["crates/samples/src/gen/whole.rs", "crates/samples/src/generate.rs"])
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "rename-both", changed, self.mods), "")

    def test_a_moved_function_is_not_new_code(self):
        """A function the change only moves (its content that of one it removes) is not judged again: a near copy base
        already had elsewhere is no new duplicate. An edited move is judged, but a comment edit adds no likeness."""
        put(self.repo / PAIRS[2][0], PAIRS[2][1])
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "a near copy base already has")
        index_api._AT.clear()
        moves = [("crates/samples/src/generate.rs", "crates/samples/src/gen/whole.rs")]
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "moved", self.moved("moved", moves), self.mods),
                         "")
        head = "fn whole(params: &Value, field: &str, message: &str) -> Result<u64, Refusal> {"
        edited = self.moved("moved-edited", moves, files={moves[0][1]: GENERATE.replace(head, head + "\n    // edited")})
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "moved-edited", edited, self.mods), "")

    def test_an_edited_move_is_charged_only_for_the_duplication_it_adds(self):
        """An edited move is scored against its base self (its rename source, else the one function of its label the
        change removes): likeness to a neighbour the function already had at base is not the change's. One the edit
        makes more alike, and a new near copy beside the move, are still duplicates."""
        put(self.repo / POST[0], POST_RS)
        put(self.repo / "crates/doc/src/revise.rs", REVISE_RS)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "two alike functions at base")
        index_api._AT.clear()
        moves = [POST]
        path_edit = {POST[1]: POST_RS.replace("crate::journal::record", "crate::books::record")}
        self.assertEqual(self.gate("path-edit", self.moved("path-edit", moves, files=path_edit)), "")
        closer = {POST[1]: REVISE_RS.replace("unknown revision", "unknown invoice")}
        self.assertIn("reuse crates/doc/src/revise.rs::apply",
                      self.gate("closer", self.moved("closer", moves, files=closer)))
        copy = dict(path_edit, **{"crates/store/src/credit.rs": POST_RS.replace("unknown invoice", "unknown credit")})
        msg = self.gate("copy-beside", self.moved("copy-beside", moves, files=copy))
        self.assertIn("new `apply` (crates/store/src/credit.rs:", msg)
        self.assertNotIn(POST[1], msg)
        self.assertIn("new `apply` (crates/store/src/credit.rs:", self.problem("copy", copy))

    def test_an_old_likeness_does_not_hide_a_new_one(self):
        """The edit takes the moved function away from its old twin (still its best match, now less alike) and toward a
        neighbour it was unlike at base: the likeness the edit adds is still a duplicate."""
        put(self.repo / POST[0], POST_RS)
        put(self.repo / "crates/doc/src/bill.rs", POST_RS.replace("invoice", "bill"))
        put(self.repo / "crates/samples/src/credit.rs", CREDIT_RS)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "a twin and an unlike neighbour at base")
        index_api._AT.clear()
        toward = POST_RS.replace("crate::journal::record(ledger, id)?;", "crate::audit::note(ledger, id)?;\n"
                                 "    let account = ledger.account(id);\n    account.balance -= amount;")
        msg = self.gate("toward", self.moved("toward", [POST], files={POST[1]: toward}))
        self.assertIn("reuse crates/samples/src/credit.rs::apply", msg)

    def test_a_compound_name_shared_three_ways_stays_judged_as_at_base(self):
        """Three crates share a compound name; the change moves one with a path edit. Its old twin is no reuse target
        (an old likeness), and setting the twin aside never makes the third a name only these two share."""
        third = '''use app_core::Refusal;

/// Posts the running total of the report `id` and returns it in cents.
pub fn post_total(ledger: &mut Ledger, id: u64, amount: u64) -> Result<u64, Refusal> {
    let cents = amount * 100;
    ledger.report(id).push(cents);
    Ok(cents)
}
'''
        moved = POST_RS.replace("fn apply", "fn post_total")
        put(self.repo / POST[0], moved)
        put(self.repo / "crates/doc/src/total.rs", moved.replace("invoice", "bill"))
        put(self.repo / "crates/samples/src/total.rs", third)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "one compound name in three crates")
        index_api._AT.clear()
        path_edit = {POST[1]: moved.replace("crate::journal::record", "crate::books::record")}
        self.assertEqual(self.gate("compound", self.moved("compound", [POST], files=path_edit)), "")
        copy = {"crates/store/src/credit.rs": moved.replace("unknown invoice", "unknown credit")}
        self.assertIn("new `post_total` (crates/store/src/credit.rs:", self.problem("compound-copy", copy))

    def test_a_function_moved_into_another_file_is_paired_by_its_label(self):
        """No rename names the source when the function joins a file that stays; the one function of its label the
        change removes is its base self."""
        put(self.repo / POST[0], POST_RS)
        put(self.repo / "crates/doc/src/revise.rs", REVISE_RS)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "two alike functions at base")
        index_api._AT.clear()
        git(self.repo, "checkout", "-q", "-b", "joined", "main")
        git(self.repo, "rm", "-q", POST[0])
        body = POST_RS.split("\n", 2)[2].replace("crate::journal::record", "crate::books::record")
        put(self.repo / "crates/store/src/memory.rs", MEMORY + "\n" + body)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "joined")
        git(self.repo, "checkout", "-q", "main")
        changed = git(self.repo, "diff", "--name-only", "-M", "main", "joined").split()
        self.assertEqual(self.gate("joined", changed), "")

    def gate(self, name, changed):
        return index_api.semantic_problem(self.repo, "main", name, changed, self.mods)

    def test_a_copy_that_keeps_the_old_file_is_a_duplicate(self):
        msg = self.problem("copy-kept", {"crates/samples/src/gen/whole.rs": GENERATE})
        self.assertIn("reuse crates/samples/src/generate.rs::whole", msg)


GRID = '''/// Cells in a `rows` by `cols` grid.
pub fn cell_count(rows: u32, cols: u32) -> u32 {
    rows * cols
}

#[cfg(test)]
mod tests;
'''
SHEET = GRID.replace("cell_count", "sheet_cells")
# a test-only helper: the file module the parent declares under #[cfg(test)]
MM_HELPER = '''
/// The millimetres of a length literal such as `12mm`.
fn millimetres(text: &str) -> f64 {
    text.trim().trim_end_matches("mm").trim().parse::<f64>().unwrap_or(0.0) * 1.0
}
'''
GRID_TESTS = "use super::*;\n" + MM_HELPER + '''
#[test]
fn counts_cells() {
    assert_eq!(cell_count(2, 3), millimetres("6mm") as u32);
}
'''
SHEET_TESTS = '''use super::*;

#[test]
fn counts_sheet_cells() {
    assert_eq!(sheet_cells(2, 3), 6);
}
'''


class TestTestOnlyModules(Repo):
    """A file module its parent declares `#[cfg(test)] mod tests;` compiles only in tests: production code never
    reuses it, so its items are never a production function's reuse target; test code against test code is judged
    as before."""

    def setUp(self):
        super().setUp()
        for p, text in {"crates/samples/src/grid.rs": GRID, "crates/samples/src/grid/tests.rs": GRID_TESTS,
                        "crates/doc/src/sheet.rs": SHEET, "crates/doc/src/sheet/tests.rs": SHEET_TESTS}.items():
            put(self.repo / p, text)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "test modules")
        index_api._AT.clear()

    def test_production_code_is_no_duplicate_of_a_test_module_helper(self):
        prod = "/// Reads a length.\npub fn read_length(text: &str) -> f64 {\n    millimetres(text)\n}\n" + MM_HELPER
        self.assertEqual(self.problem("prod", {"crates/store/src/units.rs": prod}), "")

    def test_a_test_helper_copying_a_test_helper_is_still_named(self):
        msg = self.problem("test-copy", {"crates/doc/src/sheet/tests.rs": SHEET_TESTS + MM_HELPER})
        self.assertIn("reuse crates/samples/src/grid/tests.rs::millimetres", msg)

    def test_a_new_test_module_copying_a_test_helper_is_still_named(self):
        msg = self.problem("test-new", {"crates/doc/src/page.rs": GRID.replace("cell_count", "page_cells"),
                                        "crates/doc/src/page/tests.rs": SHEET_TESTS + MM_HELPER})
        self.assertIn("reuse crates/samples/src/grid/tests.rs::millimetres", msg)


class TestRanking(unittest.TestCase):
    def test_ranked_puts_purpose_matches_first(self):
        files = dict(BASE)
        items = [it for p, t in sorted(files.items()) for it in index_api.items_of(p, t)]
        lines = index_api.ranked(items, "Reads the `path` param: a relative path inside the data directory", top=3)
        self.assertEqual(len(lines), 3)
        self.assertIn("path_param", lines[0])
        self.assertFalse(any("[purpose: " in ln for ln in lines))


class TestScoring(unittest.TestCase):
    """How rank weighs an entry: each query word once, by its best evidence, and an entry matching more of the query
    above one matching a part of it often."""
    FILLER = tuple(("open", "read") if k % 3 == 0 else ("read", "file") for k in range(60))

    def entry(self, line, text="", name="", tag=(), path="", file="", private=False):
        w = index_api.words
        return index_api.Entry(line, frozenset(w(text)), frozenset(w(name)), tuple(tag), frozenset(w(path)), file,
                               private)

    def rank(self, text, *entries, vocabulary=True):
        filler = [self.entry(f"filler {k}", " ".join(ws)) for k, ws in enumerate(self.FILLER)]
        return index_api.rank([*filler, *entries], text, 5, vocab.load() if vocabulary else None)

    def test_an_untagged_item_matching_every_word_beats_tags_reaching_one(self):
        got = self.rank("wall opening", self.entry("sheet", tag=("open", "read", "load", "document", "io.file.load")),
                        self.entry("cut", text="cut an opening in the wall"))
        self.assertEqual(got[0], "cut")  # "opening" reaches open, read and load: one query word, counted once

    def test_a_rare_word_outweighs_a_common_one(self):
        self.assertEqual(self.rank("read gusset", self.entry("rare", text="gusset"))[0], "rare")

    def test_both_words_once_beat_one_word_in_name_and_doc(self):
        got = self.rank("flow temperature", self.entry("one", text="flow", name="flow"),
                        self.entry("both", text="flow temperature"), self.entry("other", text="temperature"))
        self.assertEqual(got[0], "both")

    def test_a_synonym_among_free_tags_is_a_guess(self):
        tagged = self.entry("sheet", tag=("wall function", "read", "flow"))  # "opening" reaches "read"
        got = self.rank("wall opening", tagged, self.entry("cut", name="wall_with_opening"))
        self.assertEqual(got[0], "cut")

    def test_a_tag_of_several_words_is_reached_by_each_of_them(self):
        for text in ("opening", "wall"):
            self.assertIn("hole", self.rank(text, self.entry("hole", tag=("wall opening",))))

    def test_a_synonym_in_a_name_or_doc_is_found_below_the_typed_word(self):
        got = self.rank("rotate", self.entry("spun", text="spin the wheel"), self.entry("typed", text="rotate it"))
        self.assertEqual(got, ["typed", "spun"])

    def test_a_word_of_the_file_name_counts(self):
        self.assertEqual(self.rank("gusset plate", self.entry("apply", text="plate", path="gusset.py"),
                                   self.entry("plate", text="plate"))[0], "apply")

    def test_a_long_query_still_ranks_the_item_it_describes_first(self):
        text = "Cuts an opening of a given width and height in the wall and returns the area of what is left " \
               "wall, opening, void, area, cut, building, door, window, host, hole"
        got = self.rank(text, self.entry("area", text="area left of the wall with its opening cut", name="net_area"),
                        self.entry("host", text="host", name="host"))
        self.assertEqual(got[0], "area")

    def test_a_tag_saying_the_phrase_beats_its_words_in_two_tags(self):
        self.assertEqual(self.rank("wall gusset", self.entry("apart", tag=("wall panel", "gusset plate")),
                                   self.entry("phrase", tag=("wall gusset", "steel plate")))[:2], ["phrase", "apart"])

    def test_a_name_agreeing_with_the_tags_beats_the_tags_alone(self):
        self.assertEqual(self.rank("gusset", self.entry("tag", tag=("gusset",)),
                                   self.entry("both", name="gusset", tag=("gusset",)))[:2], ["both", "tag"])

    def test_another_form_of_the_word_ranks_below_the_typed_one_and_above_a_guess(self):
        got = self.rank("revolve", self.entry("guess", text="spin"), self.entry("form", text="revolving"),
                        self.entry("typed", text="revolve"))
        self.assertEqual(got, ["typed", "form", "guess"])

    def test_what_the_rest_of_the_file_is_about_counts(self):
        about = [self.entry(f"gusset {k}", tag=("gusset",), file="b.rs", private=True) for k in range(3)]
        got = self.rank("gusset plate", self.entry("stray", text="plate", file="a.rs"), *about,
                        self.entry("owner", text="plate", file="b.rs"))
        self.assertIn("owner", got)
        self.assertNotIn("stray", got[:got.index("owner")])

    def test_a_file_of_one_item_is_no_evidence_for_it(self):
        alone, bare = (self.entry("x", text="gusset", file=f) for f in ("a.rs", ""))
        self.assertEqual(*index_api.scores([alone, bare], "gusset", vocab.load()))

    def test_a_public_owner_ranks_above_its_private_helper(self):
        got = self.rank("gusset", self.entry("helper", tag=("gusset",), file="a.rs", private=True),
                        self.entry("owner", tag=("gusset",), file="a.rs"))
        self.assertEqual(got[:2], ["owner", "helper"])

    def test_a_private_item_with_no_matching_owner_keeps_its_score(self):
        pair = [self.entry("other", text="plate", file="a.rs"), self.entry("x", tag=("gusset",), file="a.rs")]
        hidden = [pair[0], pair[1]._replace(private=True)]
        self.assertEqual(*(index_api.scores(es, "gusset", vocab.load()) for es in (pair, hidden)))

    def test_equal_scores_put_the_public_entry_first_then_entry_order(self):
        es = [self.entry(n, text="gusset", file=f"{n}.rs", private=n == "hidden") for n in ("hidden", "b", "a")]
        self.assertEqual(index_api.rank(es, "gusset", 5, vocab.load()), ["b", "a", "hidden"])

    def test_without_a_vocabulary_only_typed_words_count(self):
        self.assertEqual(self.rank("rotate", self.entry("spun", text="spin"), self.entry("typed", text="rotate"),
                                   vocabulary=False), ["typed"])


# TG1: stable item ids, spans and content hashes (function-tags plan section 1).
SER_RS = """//! Key bindings.

pub struct Bindings {
    keys: Vec<u8>,
}

pub struct Other {
    keys: Vec<u8>,
}

#[cfg(unix)]
impl Serialize for Bindings {
    /// Write the bindings out.
    fn serialize(&self, out: &mut Vec<u8>) {
        out.extend(&self.keys);
    }
}

#[cfg(windows)]
impl Serialize for Bindings {
    /// Write the bindings out.
    fn serialize(&self, out: &mut Vec<u8>) {
        out.extend(&self.keys);
    }
}

impl Serialize for Other {
    /// Write the bindings out.
    fn serialize(&self, out: &mut Vec<u8>) {
        out.extend(&self.keys);
    }
}

impl From<(u8, u8)> for Other {
    fn from(pair: (u8, u8)) -> Self {
        Other { keys: vec![pair.0, pair.1] }
    }
}

/// Encodes a value.
pub trait Encode {
    /// The encoded size.
    fn size(&self) -> usize;

    /// Encode with the default layout.
    fn encode(&self) -> Vec<u8> {
        secret_default_body(self)
    }
}
"""
REPORT_PY = '''"""Reports."""


class Report:
    """Lines of a report."""

    title = "report"

    @staticmethod
    def add(line: str) -> None:
        """Append one line."""
        secret_member_body(line)


def helper(x):
    """Doubles x by calling helper's twin."""
    return helper_twin(x) * 2
'''
BOX_JS = """/** A box. */
export class Box {
  open(lid) {
    secretJsBody(lid);
  }
}

/** Sum two numbers. */
export function $sum(a, b) {
  return a + b;
}
"""
TG1_FILES = {"crates/core/src/bindings.rs": SER_RS, "tools/report.py": REPORT_PY, "web/box.js": BOX_JS}


def by_label(path, text):
    return {index_api.label(it): it for it in index_api.items_of(path, text)}


def hash_of(path, text, lab):
    return index_api.content_hash(by_label(path, text)[lab], text)


class TestItemIds(unittest.TestCase):
    RS = "crates/core/src/bindings.rs"

    def test_two_serialize_in_one_file_get_distinct_ids_in_their_index_lines(self):
        mods = {"core": ["crates/core/"], "tools": ["tools/"], "web": ["web/"]}
        built = index_api.build(TG1_FILES.__getitem__, sorted(TG1_FILES), mods)
        items = [it for v in built.values() for it in v]
        files = index_api.render(built, mods)
        lines = [m for t in files.values() for ln in t.splitlines() if (m := index_api.INDEX_LINE.match(ln))]
        from_lines = [index_api.ItemId.parse(f"skill:{m['path']}:{m['label']}") for m in lines]
        self.assertEqual(sorted(map(str, from_lines)), sorted(str(index_api.ItemId.of("skill", it)) for it in items))
        self.assertEqual(len(set(from_lines)), len(items))  # every line carries a distinct id
        core = files["spec/index/core.md"]
        self.assertIn(":14  pub method Bindings<Serialize>::serialize(&self, out: &mut Vec<u8>)", core)
        self.assertIn(":22  pub method Bindings<Serialize>::serialize#2(&self, out: &mut Vec<u8>)", core)
        self.assertIn("pub method Other<From>::from(pair: (u8, u8)) -> Self", core)
        self.assertIn("pub trait fn Encode::size(&self) -> usize", core)  # a trait's own items keep `Trait::name`

    def test_two_owners_serialize_differ_in_id_and_hash(self):
        got = by_label(self.RS, SER_RS)
        a, b = got["Bindings<Serialize>::serialize"], got["Other<Serialize>::serialize"]
        self.assertNotEqual(index_api.ItemId.of("skill", a), index_api.ItemId.of("skill", b))
        self.assertNotEqual(index_api.content_hash(a, SER_RS), index_api.content_hash(b, SER_RS))
        twin = got["Bindings<Serialize>::serialize#2"]  # one owner, the same body: the same tags (plan section 1)
        self.assertEqual(index_api.content_hash(a, SER_RS), index_api.content_hash(twin, SER_RS))
        inherent = SER_RS.replace("impl Serialize for Other {", "impl Other {", 1)  # a move within the owner
        moved = by_label(self.RS, inherent)["Other::serialize"]
        self.assertNotEqual(index_api.ItemId.of("skill", moved), index_api.ItemId.of("skill", b))
        self.assertEqual(index_api.content_hash(moved, inherent), index_api.content_hash(b, SER_RS))  # not the label

    def test_ids_render_with_the_repo_key_and_parse_round_trips(self):
        it = by_label(self.RS, SER_RS)["Bindings<Serialize>::serialize#2"]
        iid = index_api.ItemId.of("skill", it)
        self.assertEqual(str(iid), "skill:crates/core/src/bindings.rs:Bindings<Serialize>::serialize#2")
        self.assertEqual(iid, index_api.ItemId("skill", self.RS, "Bindings<Serialize>::serialize", 2))
        for text in (str(iid), "skill:crates/core/src/bindings.rs:Encode::size", "harness:web/box.js:$sum"):
            self.assertEqual(str(index_api.ItemId.parse(text)), text)
        self.assertEqual(index_api.ItemId.parse("skill:a.py:f"), index_api.ItemId("skill", "a.py", "f", 1))

    def test_a_path_holding_a_colon_and_a_malformed_id_are_refused(self):
        for args in (("skill", "C:/x.rs", "f"), ("", "a.rs", "f"), ("sk:ill", "a.rs", "f"), ("skill", "", "f"),
                     ("skill", "a.rs", "f#2"), ("skill", "a.rs", "a b"), ("skill", "a.rs", "f", 0),
                     ("skill", "a.rs", "f", True)):
            with self.subTest(args=args), self.assertRaises(index_api.IdError):
                index_api.ItemId(*args)
        for text in ("skill:C:/x.rs:f", "skill:a.rs", "skill:a.rs:f#1", "skill:a.rs:f#0", "skill:a.rs:f#x", "a.rs:f"):
            with self.subTest(text=text), self.assertRaises(index_api.IdError):
                index_api.ItemId.parse(text)
        with self.assertRaises(index_api.IdError):
            index_api.ItemId.of("skill", dict(by_label("tools/report.py", REPORT_PY)["helper"], path="C:/r.py"))

    def test_moving_an_item_40_lines_keeps_id_and_hash(self):
        moved = SER_RS.replace("pub struct Other", "\n" * 40 + "pub struct Other", 1)
        before, after = by_label(self.RS, SER_RS), by_label(self.RS, moved)
        self.assertEqual(sorted(before), sorted(after))
        for lab in ("Other<Serialize>::serialize", "Bindings<Serialize>::serialize#2", "Encode", "Encode::encode"):
            with self.subTest(lab=lab):
                self.assertEqual(after[lab]["line"], before[lab]["line"] + 40)
                self.assertEqual(index_api.ItemId.of("skill", after[lab]), index_api.ItemId.of("skill", before[lab]))
                self.assertEqual(index_api.content_hash(after[lab], moved),
                                 index_api.content_hash(before[lab], SER_RS))

    def test_editing_a_body_changes_the_hash_only_and_a_rename_keeps_it(self):
        lab, head = "Other<Serialize>::serialize", "impl Serialize for Other {\n    /// Write the bindings out.\n"
        edited = SER_RS.replace(head + "    fn serialize(&self, out: &mut Vec<u8>) {\n        out.extend(&self.keys);",
                                head + "    fn serialize(&self, out: &mut Vec<u8>) {\n        out.push(0);", 1)
        self.assertNotEqual(edited, SER_RS)
        before, after = by_label(self.RS, SER_RS), by_label(self.RS, edited)
        self.assertEqual(index_api.ItemId.of("skill", after[lab]), index_api.ItemId.of("skill", before[lab]))
        self.assertNotEqual(index_api.content_hash(after[lab], edited), index_api.content_hash(before[lab], SER_RS))
        for other in ("Bindings<Serialize>::serialize", "Encode::size", "Encode"):  # nothing else re-tags
            self.assertEqual(hash_of(self.RS, edited, other), hash_of(self.RS, SER_RS, other))
        spaced = SER_RS.replace("        out.extend(&self.keys);", "\t\t  out.extend(&self.keys);   ")
        self.assertEqual(hash_of(self.RS, spaced, lab), hash_of(self.RS, SER_RS, lab))  # whitespace runs collapse
        renamed = REPORT_PY.replace("def helper(", "def aide(").replace("calling helper's", "calling aide's")
        old, new = by_label("tools/report.py", REPORT_PY)["helper"], by_label("tools/report.py", renamed)["aide"]
        self.assertNotEqual(index_api.ItemId.of("skill", old), index_api.ItemId.of("skill", new))
        self.assertEqual(index_api.content_hash(new, renamed), index_api.content_hash(old, REPORT_PY))
        twin = REPORT_PY.replace("helper_twin", "other_twin")  # `helper_twin` is no mention of the name
        self.assertNotEqual(hash_of("tools/report.py", twin, "helper"), index_api.content_hash(old, REPORT_PY))

    def test_a_container_span_holds_no_member_body(self):
        rep = by_label("tools/report.py", REPORT_PY)
        span = index_api.span(rep["Report"], REPORT_PY)
        self.assertIn('class Report:\n    """Lines of a report."""', span)
        self.assertIn('title = "report"', span)
        self.assertIn("    @staticmethod\n    def add(line: str) -> None:", span)
        self.assertNotIn("secret_member_body", span)
        self.assertNotIn("Append one line", span)
        self.assertIn("secret_member_body", index_api.span(rep["Report::add"], REPORT_PY))
        self.assertEqual(index_api.span(rep["helper"], REPORT_PY).splitlines()[-1], "    return helper_twin(x) * 2")
        rs = by_label(self.RS, SER_RS)
        trait = index_api.span(rs["Encode"], SER_RS)
        self.assertTrue(trait.startswith("/// Encodes a value.\npub trait Encode {"), trait)
        self.assertIn("    fn encode(&self) -> Vec<u8> {", trait)
        self.assertNotIn("secret_default_body", trait)
        self.assertTrue(trait.endswith("\n}"), trait)
        self.assertIn("secret_default_body", index_api.span(rs["Encode::encode"], SER_RS))
        self.assertEqual(index_api.span(rs["Bindings"], SER_RS), "pub struct Bindings {\n    keys: Vec<u8>,\n}")
        self.assertTrue(index_api.span(rs["Bindings<Serialize>::serialize"], SER_RS).startswith(
            "    /// Write the bindings out.\n    fn serialize("))
        js = by_label("web/box.js", BOX_JS)
        box = index_api.span(js["Box"], BOX_JS)
        self.assertTrue(box.startswith("/** A box. */\nexport class Box {\n  open(lid) {"), box)
        self.assertNotIn("secretJsBody", box)
        self.assertTrue(box.endswith("\n}"), box)
        self.assertEqual(index_api.span(js["$sum"], BOX_JS).splitlines()[-1], "}")


SHAPES_RS = """pub struct Named<T> where T: Copy {
    /// The key.
    #[serde(rename = "k")]
    pub key: HashMap<T, Vec<u8>>, // trailing note
    pub(crate) count: u32,
    secret: fn(u8) -> u8,
}
pub struct Pair(pub u32, String);
pub struct Unit;
pub enum Kind {
    #[default]
    Plain,
    Tuple(u8, Option<String>),
    Fields { x: f64, y: f64 },
    Code = 3,
}
"""


FNS_RS = """pub(crate) const unsafe extern "C" fn raw<T: Copy>(x: T) -> T where T: Default {
    x
}
pub async fn go(mut ctx: &Ctx, (a, b): (u8, u8), Pt { x: a, y }: Pt) {}
pub struct S;
impl S {
    pub fn by(mut self, other: &S) -> u8 {
        0
    }
    pub fn boxed(self: Box<Self>) {}
}
"""


class TestFnContractParts(unittest.TestCase):
    """A fn's caller-visible parts beside its `sig`: `quals` (visibility and qualifiers as written), `generics` (with
    their bounds) and `where`; `params` holds each type apart from its pattern (contracts_frozen hashes these)."""

    def item(self, text, lab):
        return by_label("crates/core/src/fns.rs", text)[lab]

    def test_quals_generics_and_where_read_as_written(self):
        raw = self.item(FNS_RS, "raw")
        self.assertEqual((raw["quals"], raw["generics"], raw["where"]),
                         ("pub(crate)const unsafe extern C", "<T: Copy>", "where T: Default"))  # join's spacing
        self.assertEqual(raw["sig"], "(x: T)")  # the INDEX line keeps its form
        go = self.item(FNS_RS, "go")
        self.assertEqual((go["quals"], go["generics"], go["where"]), ("pub async", "", ""))
        self.assertEqual(self.item(FNS_RS, "S")["quals"], "pub")

    def test_each_parameter_type_stands_apart_from_its_pattern(self):
        self.assertEqual([t for _, t in self.item(FNS_RS, "go")["params"]], ["&Ctx", "(u8, u8)", "Pt"])
        self.assertEqual(self.item(FNS_RS, "S::by")["params"], [("self", "mut self"), ("other", "&S")])
        self.assertEqual(self.item(FNS_RS, "S::boxed")["params"], [("self", "Box<Self>")])

    def test_each_caller_visible_edit_moves_its_part(self):
        for old, new, key in (("pub(crate) const", "pub const", "quals"), ("const unsafe", "const", "quals"),
                              ("pub async fn go", "pub fn go", "quals"), ("<T: Copy>", "<T: Clone>", "generics"),
                              ("where T: Default", "where T: Default + Send", "where")):
            lab = "go" if "go" in old else "raw"
            self.assertNotEqual(self.item(FNS_RS.replace(old, new), lab)[key], self.item(FNS_RS, lab)[key], new)
        for lab in ("raw", "S::by"):
            self.assertEqual(self.item(FNS_RS.replace("    0\n", "    1\n").replace("    x\n", "    x.clone()\n"),
                                       lab)["quals"], self.item(FNS_RS, lab)["quals"])


class TestShapes(unittest.TestCase):
    """A struct's fields and an enum's variants as the item's `shape` (contracts_frozen hashes it); docs, comments,
    attributes and a trailing comma stay out."""

    def shape(self, text, lab):
        return by_label("crates/core/src/shapes.rs", text)[lab]["shape"]

    def test_fields_and_variants_read_with_their_types_visibility_and_payloads(self):
        self.assertEqual(self.shape(SHAPES_RS, "Named"), "where T: Copy {pub key: HashMap<T, Vec<u8>>, "
                         "pub(crate)count: u32, secret: fn(u8) -> u8}")  # `pub(crate)count`: join's spacing
        self.assertEqual(self.shape(SHAPES_RS, "Pair"), "(pub u32, String)")
        self.assertEqual(self.shape(SHAPES_RS, "Unit"), "")
        self.assertEqual(self.shape(SHAPES_RS, "Kind"),
                         "{Plain, Tuple(u8, Option<String>), Fields{x: f64, y: f64}, Code = 3}")

    def test_a_field_or_variant_change_changes_the_shape_and_docs_do_not(self):
        for old, new, lab in (("pub(crate) count: u32", "pub count: u32", "Named"),
                              ("count: u32", "count: u64", "Named"),
                              ("secret: fn", "hidden: fn", "Named"), ("Tuple(u8,", "Tuple(u16,", "Kind"),
                              ("Code = 3,", "Code = 4,", "Kind"), ("    Plain,\n", "    Plain,\n    Extra,\n", "Kind")):
            self.assertNotEqual(self.shape(SHAPES_RS.replace(old, new), lab), self.shape(SHAPES_RS, lab), new)
        quiet = SHAPES_RS.replace("/// The key.", "/// The lookup key.").replace("Code = 3,\n", "Code = 3\n")
        for lab in ("Named", "Pair", "Unit", "Kind"):
            self.assertEqual(self.shape(quiet, lab), self.shape(SHAPES_RS, lab), lab)

    def visible(self, text, lab):
        return index_api.visible_shape(by_label("crates/core/src/shapes.rs", text)[lab])

    def test_a_private_field_is_the_owners_choice_and_a_visible_one_is_not(self):
        named, pair = self.visible(SHAPES_RS, "Named"), self.visible(SHAPES_RS, "Pair")
        self.assertEqual(named, ("where T: Copy {pub key: HashMap<T, Vec<u8>>, pub(crate)count: u32}", True))
        self.assertEqual(pair, ("(pub u32, _)", True))
        for old, new, lab in (("    secret: fn(u8) -> u8,\n", "    hidden: Option<Map<u8, u8>>,\n    more: u8,\n", "Named"),
                              ("u32, String)", "u32, u8)", "Pair")):
            self.assertIn(old, SHAPES_RS)
            self.assertEqual(self.visible(SHAPES_RS.replace(old, new), lab), self.visible(SHAPES_RS, lab), new)
        for old, new, lab in (("count: u32", "count: u64", "Named"), ("    pub(crate) count: u32,\n", "", "Named"),
                              ("pub(crate) count: u32", "count: u32", "Named"), ("where T: Copy", "where T: Clone", "Named"),
                              ("    secret: fn", "    pub(super) secret: fn", "Named"),
                              ("u32, String)", "u32, String, u8)", "Pair")):
            self.assertIn(old, SHAPES_RS)
            self.assertNotEqual(self.visible(SHAPES_RS.replace(old, new), lab), self.visible(SHAPES_RS, lab), new)
        bare = SHAPES_RS.replace("    secret: fn(u8) -> u8,\n", "")
        self.assertEqual(self.visible(bare, "Named"), (named[0], False))
        for lab in ("Unit", "Kind"):
            shape = by_label("crates/core/src/shapes.rs", SHAPES_RS)[lab]["shape"]
            self.assertEqual(self.visible(SHAPES_RS, lab), (shape, False), lab)

    def test_every_rust_item_has_a_shape_and_the_index_line_keeps_its_form(self):
        items = index_api.items_of("crates/core/src/bindings.rs", SER_RS)
        self.assertTrue(items and all(isinstance(it["shape"], str) for it in items))
        self.assertTrue(all(it["shape"] == "" for it in items if it["kind"] not in ("struct", "enum", "union")))
        line = index_api.line_of(by_label("crates/core/src/shapes.rs", SHAPES_RS)["Named"])
        self.assertIn("pub struct Named<T>", line)
        self.assertNotIn("count", line)


class TestRepoKey(Repo):
    def check(self, key, *args):
        if key is not None:
            put(self.repo / "overhaul.toml", f'[index]\nrepo = "{key}"\n')
        index_api.write(self.repo, self.mods)
        return index_api.main([str(self.repo), "--check", *args])

    def commit_key(self, key):
        put(self.repo / "overhaul.toml", f'[index]\nrepo = "{key}"\n')
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "key")

    def test_a_first_key_passes_and_a_changed_key_is_refused_against_the_base(self):
        self.assertEqual(self.check(None, "--base", "main"), 0)  # no key at base or head: nothing to compare
        self.assertEqual(self.check("skill", "--base", "main"), 0)  # the first key
        self.commit_key("skill")
        self.assertEqual(self.check("skill", "--base", "main"), 0)
        self.assertEqual(self.check("harness", "--base", "main"), 1)
        self.assertEqual(self.check("harness"), 0)  # no base: only the INDEX is judged
        self.assertIn("harness", index_api.key_change("skill", "harness"))
        self.assertEqual(index_api.key_change(None, "skill"), "")
        self.assertEqual(index_api.key_change("skill", "skill"), "")
        self.assertIn("removed", index_api.key_change("skill", None))
        self.assertIn("C:", index_api.key_change(None, "C:"))  # a key that cannot prefix an id
# Tagged items (a `tags:` line in the doc comment holds concept ids of vocabulary.toml, or a free word) beside untagged
# decoys whose name or doc holds the query word itself. No tagged item's name, doc, signature or tag text holds the
# synonym the tests search for.
TAGGED = {
    "tools/shapes.py": '"""Shape fitting."""\n\n\ndef fit_round(points):\n    """Best fit through the sample points.\n\n'
                       '    tags: geometry.arc\n    """\n    return points\n\n\n'
                       'def clamp_radius(r):\n    """Clamp the radius to the radius limit."""\n    return r\n\n\n'
                       'def _hidden(points):\n    """A private helper.\n\n    tags: widget\n    """\n    return points\n\n\n'
                       'def label_part(part):\n    """Name the part.\n\n    tags: widget\n    """\n    return part\n',
    "crates/core/src/twist.rs": "/// Apply the angle to the part.\n///\n/// tags: math.transform.rotate\n"
                                "pub fn twist_part(angle: f64) -> f64 {\n    angle\n}\n\n"
                                "/// Spin the wheel of the toy.\npub fn spin_wheel() -> u8 {\n    1\n}\n",
    "tools/snap.ts": "/**\n * Snap the node to the grid.\n * tags: geometry.distance\n */\n"
                     "export function snapNode(node: number): number {\n  return node;\n}\n",
}


class TestFileReuse(Repo):
    """Trees that share a file share its parse: a second tree parses only the files it changed, and every index and
    gate verdict is byte-identical to one built with nothing reused."""

    def fresh(self, rev):
        index_api._AT.clear(), getattr(index_api, "_ITEMS", {}).clear()
        return index_api.index_at(self.repo, rev, self.mods)

    def test_a_second_tree_parses_only_its_changed_files_and_reads_the_same(self):
        changed = self.branch("next", {PAIRS[0][0]: PAIRS[0][1], "crates/core/src/lib.rs": CORE + "\n// more\n"})
        cold = {rev: index_api.render(self.fresh(rev), self.mods) for rev in ("main", "next")}
        verdict = index_api.semantic_problem(self.repo, "main", "next", changed, self.mods)
        self.fresh("main")
        with mock.patch.object(index_api, "items_of", wraps=index_api.items_of) as parse:
            warm = index_api.render(index_api.index_at(self.repo, "next", self.mods), self.mods)
        self.assertEqual(sorted(c.args[0] for c in parse.call_args_list), sorted(changed))
        self.assertEqual(warm, cold["next"])
        self.assertEqual(index_api.render(index_api.index_at(self.repo, "main", self.mods), self.mods), cold["main"])
        self.assertEqual(index_api.semantic_problem(self.repo, "main", "next", changed, self.mods), verdict)
        self.assertTrue(verdict)


class TestTagsFind(Repo):
    """`--find` reads each public item's `tags:` doc line and reaches it through vocabulary synonyms; a tag weighs
    above a word of the item's name or doc."""

    def setUp(self):
        super().setUp()
        for p, text in TAGGED.items():
            put(self.repo / p, text)
        index_api.write(self.repo, self.mods)

    def find(self, text):
        return index_api.find(str(self.repo), text, top=3)

    def test_a_synonym_only_query_finds_the_tagged_item_in_the_top_three(self):
        for query, name in (("radius", "fit_round"), ("spin", "twist_part"), ("nearest", "snapNode")):
            with self.subTest(query=query):
                got = self.find(query)
                self.assertTrue(any(f" {name}(" in ln for ln in got), got)

    def test_a_tag_outranks_the_query_word_in_a_name_or_doc(self):
        self.assertIn(" fit_round(", self.find("radius")[0])  # clamp_radius holds the word twice, untagged
        self.assertIn(" twist_part(", self.find("spin")[0])  # spin_wheel holds it in name and doc

    def test_the_tags_ride_the_index_line_and_stay_out_of_the_doc(self):
        tools = (self.repo / "spec/index/tools.md").read_text(encoding="utf-8")
        self.assertIn("tools/shapes.py:4  pub fn fit_round(points)  // Best fit through the sample points.  "
                      "[tags: geometry.arc]\n", tools)
        self.assertIn("tools/snap.ts:5  pub fn snapNode(node: number) -> number  // Snap the node to the grid.  "
                      "[tags: geometry.distance]\n", tools)
        self.assertIn("fn _hidden(points)  // A private helper.\n", tools)  # a private item's tags are not read
        core = (self.repo / "spec/index/core.md").read_text(encoding="utf-8")
        self.assertIn("pub fn twist_part(angle: f64) -> f64  // Apply the angle to the part.  "
                      "[tags: math.transform.rotate]\n", core)
        rows = {m["label"]: m for _, m in index_api.index_lines(str(self.repo))}
        self.assertEqual(rows["fit_round"]["tags"], "geometry.arc")
        self.assertEqual(rows["fit_round"]["rest"], "(points)  // Best fit through the sample points.")
        self.assertIsNone(rows["clamp_radius"]["tags"])

    def test_a_free_word_tag_matches_its_typed_word(self):
        self.assertIn(" label_part(", self.find("widget")[0])
        self.assertFalse(any(" _hidden(" in ln for ln in self.find("widget")))


class Tagged(Repo):
    """The TAGGED tree with its INDEX and an `[index] repo` key, and one record: a private item's tags."""
    RECORD = ("gadget", "helper", "points", "samples", "hidden", "internal", "wall opening", "geometry.distance")

    def setUp(self):
        super().setUp()
        for p, text in TAGGED.items():
            put(self.repo / p, text)
        put(self.repo / "overhaul.toml", '[index]\nrepo = "toy"\n')
        index_api.write(self.repo, self.mods)
        self.record("tools/shapes.py:_hidden", self.RECORD)

    def record(self, place, words):
        tags.write_records(self.repo, "tools", [tags.TagRecord(f"toy:{place}", "h", words, "tagger", "m", "1")])

    def cli(self, *args):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {k: "" for k in tracelog.SEARCH_ENV.values()}), \
                contextlib.redirect_stdout(out):
            code = index_api.main([str(self.repo), *args])
        return code, out.getvalue()

    def names(self, *args):
        code, out = self.cli("--json", *args)
        self.assertEqual(code, 0, out)
        return [r["id"].split(":", 2)[2] for r in json.loads(out)]


class TestSearch(Tagged):
    """`--find`'s filters, order, JSON and its reading of tag records."""

    def test_json_gives_each_item_its_id_place_signature_doc_tags_and_score(self):
        code, out = self.cli("--find", "best fit through sample", "--json", "--top", "1")
        row = json.loads(out)[0]
        self.assertEqual(code, 0)
        self.assertGreater(row.pop("score"), 0)
        self.assertEqual(row, {"id": "toy:tools/shapes.py:fit_round", "path": "tools/shapes.py", "line": 4, "kind": "fn",
                               "signature": "fit_round(points)", "doc": "Best fit through the sample points.",
                               "tags": ["geometry.arc"]})

    def test_redirected_output_is_utf8_whatever_the_system_code_page(self):
        put(self.repo / "tools/area.py", 'def plate_area(w):\n    """Gusset area in m\u00b2 \u2264 the plate."""\n')
        index_api.write(self.repo, self.mods)
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252", **dict.fromkeys(
            tracelog.SEARCH_ENV.values(), "")}
        for flags in ((), ("--json",)):
            with self.subTest(flags=flags):
                run = subprocess.run([sys.executable, index_api.__file__, str(self.repo), "--find", "gusset", *flags],
                                     capture_output=True, env=env)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("m\u00b2 \u2264 the plate", run.stdout.decode("utf-8"))

    def tags_of(self, name):
        return next(f.tags for f in index_api.candidates(str(self.repo)) if f.name == name)

    def test_a_record_tags_an_item_with_no_line_of_its_own(self):
        self.assertEqual(self.tags_of("_hidden"), self.RECORD)  # private: only a record can tag it
        self.assertEqual(self.names("--find", "gadget")[0], "_hidden")

    def test_a_short_line_of_its_own_is_joined_with_the_record_own_first(self):
        self.record("tools/shapes.py:label_part", ("Widgets", *self.RECORD))
        self.assertEqual(self.tags_of("label_part"), ("widget", *self.RECORD))
        self.assertEqual(self.names("--find", "gadget")[0], "label_part")

    def test_a_full_line_of_its_own_wins_over_the_record(self):
        own = ("widget", "name", "caption", "mark", "stamp", "title", "badge", "sticker")
        self.assertEqual(len(own), tags.MIN_TAGS)
        path = self.repo / "tools/shapes.py"
        path.write_text(path.read_text(encoding="utf-8").replace(
            'Name the part.\n\n    tags: widget', f'Name the part.\n\n    tags: {", ".join(own)}'), encoding="utf-8")
        index_api.write(self.repo, self.mods)
        self.record("tools/shapes.py:label_part", self.RECORD)
        self.assertEqual(self.tags_of("label_part"), own)

    def test_a_repo_with_no_key_still_reads_its_records_and_gives_null_ids(self):
        os.remove(self.repo / "overhaul.toml")
        got = index_api.search(str(self.repo), "gadget")
        self.assertEqual([(f.id, f.name) for f in got], [(None, "_hidden")])

    def test_each_filter_keeps_exactly_its_items_and_they_combine(self):
        pool = index_api.load_pool(str(self.repo))
        for kw, want in (({"module": "core"}, lambda f: f.path.startswith("crates/core/")),
                         ({"path": "tools/*.ts"}, lambda f: f.name == "snapNode"),
                         ({"path": "tools"}, lambda f: f.path.startswith("tools/")),
                         ({"visibility": "private"}, lambda f: not f.public),
                         ({"path": "tools", "visibility": "public", "kind": "fn"},
                          lambda f: f.path.startswith("tools/") and f.public and f.kind == "fn"),
                         ({"tag": ("radius",)}, lambda f: f.name == "fit_round"),  # a synonym of geometry.arc
                         ({"tag": ("geometry.arc",)}, lambda f: f.name == "fit_round"),
                         ({"tag": ("geometry",)}, lambda f: f.name in ("fit_round", "snapNode", "_hidden")),  # narrower
                         ({"tag": ("opening wall",)}, lambda f: f.name == "_hidden"),
                         ({"tag": ("nearest", "gadget")}, lambda f: f.name == "_hidden")):
            with self.subTest(kw=kw):
                tests = index_api.Filters(**kw).tests(pool)
                got = [f.id for f in pool.items if all(t(f) for t in tests)]
                self.assertTrue(got)
                self.assertEqual(got, [f.id for f in pool.items if want(f)])

    def test_the_command_line_takes_every_filter(self):
        self.assertEqual(self.names("--find", "gadget points", "--path", "tools", "--module", "tools", "--kind", "fn",
                                    "--private", "--tag", "nearest", "--tag", "gadget"), ["_hidden"])
        self.assertNotIn("_hidden", self.names("--find", "gadget points", "--public"))

    def test_a_filter_leaves_the_scores_alone(self):
        def scores(**kw):
            got = index_api.search(str(self.repo), "part sample", 50, index_api.Filters(**kw))
            return {f.id: f.score for f in got}
        self.assertLessEqual(scores(module="tools").items(), scores().items())

    def test_an_unknown_filter_value_is_refused_with_the_valid_ones(self):
        for args, valid in ((("--module", "tool"), "core, samples, store, tools"), (("--kind", "func"), "fn"),
                            (("--path", "nope/*"), "tools"), (("--tag", "zebra"), "geometry.arc")):
            with self.subTest(args=args):
                code, out = self.cli("--find", "part", *args)
                self.assertEqual(code, 2)
                self.assertIn(f"{args[0]} {args[1]!r} matches no item", out)
                self.assertIn(valid, out)

    def test_sort_orders_the_top_results(self):
        rows = index_api.search(str(self.repo), "part sample points", 4)
        for order, key in (("path", lambda f: (f.path, f.line)), ("name", lambda f: f.name.lower()),
                           ("module", lambda f: f.module)):
            got = index_api.search(str(self.repo), "part sample points", 4, sort=order)
            self.assertEqual({f.id for f in got}, {f.id for f in rows})
            self.assertEqual([key(f) for f in got], sorted(key(f) for f in rows))
        with self.assertRaises(index_api.SearchError):
            index_api.search(str(self.repo), "part", sort="size")


class TestRecall(Tagged):
    """`--recall`: recall@10 of a query file, each miss named."""

    def recall(self, text):
        put(self.repo / "recall.toml", text)
        return self.cli("--recall", str(self.repo / "recall.toml"))

    def test_it_prints_each_miss_and_the_rates(self):
        code, out = self.recall('[[query]]\ntext = "best fit"\nexpect = ["toy:tools/shapes.py:fit_round"]\n'
                                'synonym_only = false\n\n[[query]]\ntext = "zebra"\nsynonym_only = true\n'
                                'expect = ["toy:tools/shapes.py:label_part"]\n')
        self.assertEqual((code, out.splitlines()), (0, [
            'MISS "zebra" (synonym only): toy:tools/shapes.py:label_part',
            "recall@10: 1/2 = 50.0%; synonym only: 0/1 = 0.0% (2 queries)"]))

    def test_an_id_the_index_lacks_or_a_broken_file_is_refused_not_counted(self):
        for text, why in (('[[query]]\ntext = "fit"\nexpect = ["toy:tools/shapes.py:gone"]\n', "shapes.py:gone"),
                          ('[[query]]\ntext = "fit"\nexpect = ["other:tools/shapes.py:fit_round"]\n', "other:"),
                          ('[[query]]\ntext = "fit"\n', "expect"), ("", "[[query]]")):
            with self.subTest(text=text):
                code, out = self.recall(text)
                self.assertEqual(code, 2)
                self.assertIn(why, out)


class TestBriefs(Toy):
    def test_build_and_review_briefs_list_ranked_index_lines(self):
        repo = self.make_repo()
        put(repo / "src" / "alpha" / "helpers.py", '"""Number helpers."""\n\n\n'
            'def add_numbers(a: int, b: int) -> int:\n    """The sum of two numbers a and b."""\n    return a + b\n\n\n'
            'def shout(text: str) -> str:\n    """text upper-cased."""\n    return text.upper()\n')
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "helpers")
        drv = drive.Driver(repo, drive.load_config(repo))
        drv.load()
        helpers = drv.helpers_text(drv.fns["F1"])  # F1 is `toy add 1 2`: add_numbers ranks first
        line = "src/alpha/helpers.py:4  pub fn add_numbers(a: int, b: int) -> int  // The sum of two numbers a and b."
        self.assertTrue(helpers.startswith("```\n" + line), helpers)
        build = drive.render("build-brief.md", {"helpers": helpers, "index_dir": index_api.INDEX_DIR})
        review = drive.render("review-brief.md", {"helpers": helpers, "index_dir": index_api.INDEX_DIR})
        for brief in (build, review):
            self.assertIn("## Existing helpers", brief)
            self.assertIn(line, brief)
        self.assertIn('git grep -n -i -E "<word>|<synonym>" -- spec/index/', build)
        self.assertIn("is a review FAIL (C05)", build)
        self.assertIn("cite the INDEX line you checked", review)
        self.assertLess(build.index("add_numbers"), build.index("## Duplication check"))



class Words(unittest.TestCase):
    """index_api.words, the one tokenizer: a plural `s` is cut, a singular that ends in s is kept (manager ruling,
    TG3: no mangled search words)."""

    def test_plurals_still_cut(self):
        for w, want in {"refusals": "refusal", "classes": "class", "menus": "menu", "apis": "api", "items": "item",
                        "aliases": "alias", "statuses": "status", "buses": "bus", "rules": "rule", "cases": "case",
                        "axes": "axis", "vertices": "vertex", "analyses": "analysis"}.items():
            self.assertEqual(index_api.words(w), [want], w)

    def test_ies_plural_meets_its_y(self):
        for w, want in {"dependencies": "dependency", "queries": "query", "entries": "entry", "cookies": "cookie",
                        "ties": "tie", "series": "series"}.items():
            self.assertEqual(index_api.words(w), [want], w)

    def test_singulars_ending_in_s_kept(self):
        for w in ("calculus", "analysis", "axis", "status", "canvas", "alias", "radius", "torus", "basis", "focus",
                  "process", "series", "bias", "atlas"):
            self.assertEqual(index_api.words(w), [w], w)

    def test_plural_never_cut_to_a_stop_word(self):
        self.assertEqual(index_api.words("refs uses"), ["refs", "uses"])

    def test_words_is_stable(self):
        for w in index_api.words("refs calculus analyses aliases menus vertices StatusCodes parsedItems"):
            self.assertEqual(index_api.words(w), [w], w)


if __name__ == "__main__":
    unittest.main()
