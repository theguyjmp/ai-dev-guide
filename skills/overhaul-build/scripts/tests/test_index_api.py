"""index_api.py: the capability INDEX, the semantic duplicate gate and the ranked INDEX lines in the briefs (pass E)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive  # noqa: E402
import index_api  # noqa: E402
import land  # noqa: E402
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
        self.mods = land.module_paths(ARCH)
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


class TestRanking(unittest.TestCase):
    def test_ranked_puts_purpose_matches_first(self):
        files = dict(BASE)
        items = [it for p, t in sorted(files.items()) for it in index_api.items_of(p, t)]
        lines = index_api.ranked(items, "Reads the `path` param: a relative path inside the data directory", top=3)
        self.assertEqual(len(lines), 3)
        self.assertIn("path_param", lines[0])
        self.assertFalse(any("[purpose: " in ln for ln in lines))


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


# TG7: search over names, purpose words and tags, with synonym expansion and JSON (function-tags plan section 7).
SPIN_PY = '''"""Bodies."""


def spin_body(body, angle):
    """Applies an angle to the body."""
    return body


def play_wav(path):
    """Plays a file."""
    return path
'''
LOGS_PY = '''"""Logs."""


def rotate_logs(folder):
    """Rotates the log files of a folder."""
    return folder


def zorblax_count(folder):
    """Counts the folder's entries."""
    return folder
'''


@dataclass(frozen=True)
class FakeRecord:
    """What search reads of a tags.TagRecord (SEAM(TG4)): the id and the three tag lists."""
    id: index_api.ItemId
    categories: tuple = ()
    concepts: tuple = ()
    words: tuple = ()


def keyed_repo(root, key, path, text):
    put(root / "overhaul.toml", f'[index]\nrepo = "{key}"\n')
    put(root / path, text)
    git(root, "init", "-q", "-b", "main")
    index_api.write(root, {"main": [path.split("/")[0] + "/"]})
    return str(root)


class TestFind(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.skill = keyed_repo(Path(tmp.name) / "s", "skill", "geo/body.py", SPIN_PY)
        self.harness = keyed_repo(Path(tmp.name) / "h", "harness", "ops/logs.py", LOGS_PY)
        self.served = index_api.sources([self.skill, self.harness])
        self.events = []
        self.records = {}
        for name, fake in (("trace", lambda kind, **f: self.events.append((kind, f))),
                           ("tag_records", lambda root, key: self.records if key == "skill" else {})):
            orig = getattr(index_api, name)
            setattr(index_api, name, fake)
            self.addCleanup(setattr, index_api, name, orig)

    def found(self, text, **kw):
        return {str(f.entry.id): f for f in index_api.search(self.served, text, **kw).found}

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = index_api.main([self.skill, self.harness, "--find", *args])
        return code, out.getvalue()

    def test_spin_body_with_no_tags_is_found_by_rotate_only_after_expansion(self):
        spin = "skill:geo/body.py:spin_body"
        got = self.found("rotate")
        self.assertIn(spin, got)
        self.assertEqual(got[spin].matched, (index_api.Match("spin", vocab.Via.SYNONYM, index_api.On.NAME),))
        lines = index_api.index_lines(self.skill)
        entries = index_api.entries(lines, {}, vocab.load(self.skill), "skill")
        typed_only = vocab.expand(["rotate"], vocab.build({}))
        self.assertEqual(index_api.rank([(typed_only, entries)]), [])  # no word of spin_body is "rotate"

    def test_a_word_only_its_tags_hold_finds_a_tagged_item(self):
        play = index_api.ItemId("skill", "geo/body.py", "play_wav")
        self.assertNotIn(str(play), self.found("klaxon earcon"))
        self.records[play] = FakeRecord(play, ("audio",), ("audio.chime", "no.such.concept"), ("klaxon",))
        got = self.found("klaxon")
        self.assertEqual(got[str(play)].matched, (index_api.Match("klaxon", vocab.Via.TYPED, index_api.On.TAG),))
        got = self.found("earcon")  # a synonym of the record's concept audio.chime, whose label is "chime"
        self.assertEqual(got[str(play)].matched, (index_api.Match("chime", vocab.Via.SYNONYM, index_api.On.TAG),
                                                  index_api.Match("audio", vocab.Via.BROADER, index_api.On.TAG)))

    def test_json_shape(self):
        code, out = self.cli("rotate", "--json")
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(list(row), ["id", "path", "line", "kind", "signature", "doc", "score", "matched"])
            self.assertEqual(str(index_api.ItemId.parse(row["id"])), row["id"])
            self.assertIsInstance(row["line"], int)
            self.assertIsInstance(row["score"], float)
            for m in row["matched"]:
                self.assertEqual(list(m), ["word", "via", "on"])
                self.assertIn(m["via"], [v.value for v in vocab.Via])
                self.assertIn(m["on"], [o.value for o in index_api.On])
        spin = next(r for r in rows if r["id"] == "skill:geo/body.py:spin_body")
        self.assertEqual((spin["path"], spin["line"], spin["kind"], spin["signature"], spin["doc"]),
                         ("geo/body.py", 4, "fn", "(body, angle)", "Applies an angle to the body."))
        self.assertEqual(spin["matched"], [{"word": "spin", "via": "synonym", "on": "name"}])
        self.assertEqual(rows, sorted(rows, key=lambda r: -r["score"]))

    def test_ranked_sees_tags(self):
        items = index_api.items_of("geo/body.py", SPIN_PY)
        play = index_api.ItemId("skill", "geo/body.py", "play_wav")
        v = vocab.load(self.skill)
        self.assertEqual(index_api.ranked(items, "klaxon", vocabulary=v, key="skill"), [])
        lines = index_api.ranked(items, "klaxon", records={play: FakeRecord(play, words=("klaxon",))}, vocabulary=v,
                                 key="skill")
        self.assertEqual(lines, ["geo/body.py:9  pub fn play_wav(path)  // Plays a file."])
        with self.assertRaises(ValueError):  # a concept id means nothing without the vocabulary that labels it
            index_api.ranked(items, "klaxon", records={play: FakeRecord(play)}, key="skill")

    def test_a_word_outside_the_vocabulary_is_searched_as_typed_and_reported_as_a_gap(self):
        result = index_api.search(self.served, "rotate zorblax")
        self.assertEqual(result.gaps, ("zorblax",))
        got = {str(f.entry.id): f for f in result.found}
        self.assertEqual(got["harness:ops/logs.py:zorblax_count"].matched,
                         (index_api.Match("zorblax", vocab.Via.TYPED, index_api.On.NAME),))
        self.assertEqual([k for k, _ in self.events], ["search", "vocab_gap"])
        self.assertEqual(self.events[1][1], {"word": "zorblax", "query": "rotate zorblax"})
        self.assertEqual(self.events[0][1]["repos"], ("skill", "harness"))

    def test_repo_harness_returns_only_harness_ids_and_no_repo_both(self):
        code, out = self.cli("rotate", "--repo", "harness", "--json")
        self.assertEqual(code, 0)
        self.assertEqual({r["id"].split(":")[0] for r in json.loads(out)}, {"harness"})
        code, out = self.cli("rotate", "--json")
        self.assertEqual({r["id"].split(":")[0] for r in json.loads(out)}, {"skill", "harness"})
        code, out = self.cli("rotate", "--repo", "project")
        self.assertEqual(code, 1)
        self.assertIn("project", out)
        self.assertIn("skill, harness", out)

    def test_two_repos_with_one_key_and_a_keyless_repo_in_json_are_refused(self):
        with self.assertRaises(index_api.SearchError):
            index_api.search(index_api.sources([self.skill, self.skill]), "rotate")
        (Path(self.harness) / "overhaul.toml").unlink()
        code, out = self.cli("rotate", "--json")
        self.assertEqual(code, 1)
        self.assertIn("[index] repo", out)
        code, out = self.cli("rotate")  # text lines need no id: a keyless repo is still searched
        self.assertEqual(code, 0)
        self.assertIn("rotate_logs", out)


if __name__ == "__main__":
    unittest.main()
