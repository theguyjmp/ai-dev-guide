"""The one test lister (anchors.test_fns) and the scanner parts it reads (rust_src.item_attrs, mod_items, depth;
rust_tests.derived_include, strip_derived_include). Run from the scripts dir:  py -3 -m unittest tests.test_lister

The lister has a closed grammar: each allowed shape is listed with the name cargo gives it, every other shape raises
ListerError with its class (R1-R5). The allowed rows, and the refused shapes that compile, are pinned to a fixture
binary's `--list` (rustc --test, no crates; skipped when rustc is not on PATH): a group root defines a toy `proptest!`
and loads each fixture as `#[path = <abs>] mod <stem>;`, as a derived group root's generated module list does.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import anchors  # noqa: E402
import remote  # noqa: E402
import rust_src  # noqa: E402
import rust_tests  # noqa: E402
from anchors import Cfg, CfgOp, Ignore, IgnoreWhen, ListerError, TestFn  # noqa: E402

HAVE_RUSTC = shutil.which("rustc") is not None
MEMBER, ROOT, PROP_ROOT = "tests/acceptance/r_x.rs", "tests/acceptance/group_x.rs", "tests/property/group_x.rs"
INCLUDE = 'include!(concat!(env!("OUT_DIR"), "/test_groups/{d}/x.rs"));'
ROOT_TEXT = '#![expect(clippy::unwrap_used, reason = "test code")]\n' + INCLUDE.format(d="acceptance") + "\nmod entry;\n"
PROP_ROOT_TEXT = ('#![expect(clippy::unwrap_used, reason = "test code")]\n' + INCLUDE.format(d="property")
                  + '\n#[path = "../acceptance/entry/mod.rs"]\nmod entry;\n')

ALLOWED = """use std::fmt;

#[derive(Debug, PartialEq)]
struct S {
    v: u8,
}

#[expect(dead_code, reason = "fixture")]
fn helper() -> &'static str {
    let raw = r#"} { fn fake() {} }"#;
    raw
}

const X: &str = concat!("a", "b");
const A: u8 = 1;
const B: bool = A != 2;

#[test]
fn plain() {
    if B { let _ = (X, S { v: 1 }, fmt::Error); }
}

#[test]
#[ignore = "slow ] still one string"]
fn always() {}

#[test]
#[cfg_attr(
    not(windows),
    ignore = "needs a windows host"
)]
fn off_host() {}

proptest! {
    #![proptest_config(Config { cases: 4 })]
    #[test]
    fn prop_a(x in 0..3u8) {
        if x > 9 { panic!("{}", "}"); }
    }

    #[test]
    fn prop_b(y in 0..2u8) {}
}

proptest! {
    #[test]
    fn prop_c(z in 0..2u8) {}
}

/* #[test] fn in_comment() {} /* nested */ #[test] fn still_comment() {} */
"""
N1_UNCOMPILED = '#[derive(Debug, Deserialize, PartialEq)]\n#[serde(deny_unknown_fields)]\nstruct C {\n    v: u8,\n}\n'

# refused shapes that compile: (stem, text, a name --list shows that a silent lister would miss)
COMPILED_REFUSALS = [
    ("r_inline", "mod m {\n    #[test]\n    fn t() {}\n}\n", "m::t"),
    ("r_vis", "#[test]\npub(crate) fn t() {}\n", "t"),
    ("r_paren", "proptest!(\n    #[test]\n    fn t(x in 0..1u8) {}\n);\n", "t"),
    ("r_raw", "#[test]\nfn r#type() {}\n", "r#type"),
]
# C7-1: a member's `mod r1_b;` gives the top-level r1_b.rs's tests a second name
R1_A, R1_B = "#[test]\nfn a() {}\nmod r1_b;\n", "#[test]\nfn t() {}\n"
TOY_PROPTEST = """macro_rules! proptest {
    (#![proptest_config($c:expr)] $($rest:tt)*) => { proptest! { $($rest)* } };
    ($($(#[$m:meta])* fn $name:ident($($arg:ident in $s:expr),* $(,)?) $body:block)*) => {
        $($(#[$m])* fn $name() { $(let $arg = $s.start;)* $body })*
    };
}
"""

REFUSALS = [  # (class, rel, text, line of the reported shape)
    ("R1", MEMBER, "fn h() {\n    #[test]\n    fn t() {}\n}\n", 2),
    ("R1", MEMBER, "struct S;\nimpl S {\n    #[test]\n    fn t() {}\n}\n", 3),
    ("R1", MEMBER, "trait T {\n    #[test]\n    fn t() {}\n}\n", 2),
    ("R1", MEMBER, "mod m {\n    #[test]\n    fn t() {}\n}\n", 2),
    ("R1", MEMBER, "#[cfg(test)]\nmod tests {\n    #[test]\n    fn t() {}\n}\n", 1),
    ("R1", MEMBER, "fn h() {\n    m! {\n        #[test]\n        fn t() {}\n    }\n}\n", 3),
    ("R1", MEMBER, "fn h() {\n    macro_rules! m {\n        ($n:ident) => {\n            #[test]\n"
                   "            fn $n() {}\n        };\n    }\n}\n", 4),
    ("R1", MEMBER, "proptest!(\n    #[test]\n    fn t(x in 0..1u8) {}\n);\n", 2),
    ("R1", MEMBER, "mod m {\n    proptest! {\n        #[test]\n        fn t(x in 0..1u8) {}\n    }\n}\n", 3),
    ("R1", MEMBER, "#[test]\npub(crate) fn t() {}\n", 1),
    ("R1", MEMBER, "#[test]\npub fn t() {}\n", 1),
    ("R1", MEMBER, '#[test]\nextern "C" fn t() {}\n', 1),
    ("R1", MEMBER, "#[cfg_attr(unix, test)]\nfn t() {}\n", 1),
    ("R1", MEMBER, '#[tokio::test(flavor = "current_thread")]\nasync fn t() {}\n', 1),
    ("R1", ROOT, ROOT_TEXT + "#[test]\nfn t() {}\n", 4),
    ("R2", MEMBER, "#[cfg(not(windows))]\n#[test]\nfn t() {}\n", 1),  # P1 (ruling 12): a platform, never not(..)
    ("R2", MEMBER, '#[cfg(feature = "x")]\n#[test]\nfn t() {}\n', 1),
    ("R2", MEMBER, "#[cfg(all(unix))]\n#[test]\nfn t() {}\n", 1),
    ("R2", MEMBER, '#[cfg(target_os = "linux", unix)]\n#[test]\nfn t() {}\n', 1),
    ("R2", MEMBER, "#[test]\n#[cfg(windows)]\nfn t() {}\n", 2),
    ("R2", MEMBER, "#[cfg(windows)]\n#[cfg(unix)]\n#[test]\nfn t() {}\n", 2),
    ("R1", MEMBER, "#[cfg(test)]\n#[test]\nfn t() {}\n", 1),
    ("R2", MEMBER, "#![cfg(unix)]\n#[test]\nfn t() {}\n", 1),
    ("R2", MEMBER, "#[cfg(unix)]\nmod x;\n", 1),
    ("R2", MEMBER, "#[test]\n#[cfg_attr(miri, ignore)]\nfn t() {}\n", 2),
    ("R2", MEMBER, '#[test]\n#[cfg_attr(unix, ignore = "x")]\nfn t() {}\n', 2),
    ("R2", MEMBER, "#[test]\n#[ignore]\nfn t() {}\n", 2),
    ("R2", MEMBER, '#[ignore = "x"]\n#[test]\nfn t() {}\n', 1),
    ("R2", MEMBER, "#[test]\n#[should_panic]\nfn t() {}\n", 2),
    ("R2", MEMBER, "#[rstest]\nfn t() {}\n", 1),
    ("R2", MEMBER, "#[derive(Arbitrary)]\nstruct S;\n", 1),
    ("R2", MEMBER, "#[allow(dead_code)]\nfn h() {}\n", 1),
    ("R2", MEMBER, '#[path = "a.rs"]\nmod p;\n', 1),
    ("R2", ROOT, ROOT_TEXT.replace("mod entry;", '#[path = "../acceptance/r1_x.rs"]\nmod entry;'), 3),
    ("R2", PROP_ROOT, PROP_ROOT_TEXT.replace("../acceptance/entry", "../../src/entry"), 3),
    ("R2", PROP_ROOT, PROP_ROOT_TEXT.replace("../acceptance/entry/mod.rs", "/abs/entry/mod.rs"), 3),
    ("R3", "tests/acceptance/r1_a.rs", R1_A, 3),
    ("R3", MEMBER, "mod m {\n    fn h() {}\n}\n", 1),
    ("R3", ROOT, ROOT_TEXT + "mod other;\n", 4),
    ("R3", ROOT, ROOT_TEXT.replace("mod entry;", "mod helpers;"), 3),
    ("R3", ROOT, ROOT_TEXT.replace("mod entry;", ""), 1),
    ("R4", MEMBER, 'include!("x.rs");\n', 1),
    ("R4", MEMBER, INCLUDE.format(d="acceptance") + "\n", 1),
    ("R4", ROOT, ROOT_TEXT + INCLUDE.format(d="acceptance") + "\n", 4),
    ("R4", MEMBER, "macro_rules! m {\n    () => {};\n}\n", 1),
    ("R4", MEMBER, "::m! {\n    fn h() {}\n}\n", 1),
    ("R4", MEMBER, "::proptest::proptest! {\n    fn h() {}\n}\n", 1),
    ("R4", MEMBER, "proptest! {\n    #[test]\n    fn t(x in 0..1u8) {}\n    fn h() {}\n}\n", 4),
    ("R5", MEMBER, "#[test]\nfn r#type() {}\n", 2),
    ("R5", MEMBER, "#[test]\nfn t() {}\n#[test]\nfn t() {}\n", 4),
]

# Row M1 (proof-integrity-core ruling 11): a member's `mod <name>;` whose module file holds helpers only
HELPER = """#![allow(dead_code)]
use std::process::Output;

const BIN: &str = concat!("sh", "op");

#[derive(Clone, Copy, Debug)]
pub struct Opts {
    pub quiet: bool,
}

pub fn run(_args: &[&str]) -> Option<Output> {
    let _ = vec![BIN];
    None
}

#[cfg(windows)]
mod win {
    pub fn desktop() {}
}
"""
USES_HELPER = "mod entry;\n\n#[test]\nfn t() {\n    let _ = entry::run(&[]);\n}\n"
PROP_HELPER = '#[path = "../acceptance/entry/mod.rs"]\nmod entry;\n\n#[test]\nfn p() {\n    let _ = entry::run(&[]);\n}\n'
HELPER_MOD, HELPER_RS = "tests/acceptance/entry/mod.rs", "tests/acceptance/entry.rs"
HELPER_REFUSALS = [  # (class, helper text, the helper's line of the shape)
    ("R1", HELPER + "#[test]\nfn hidden() {}\n", 20),
    ("R1", HELPER.replace("    pub fn desktop", "    #[test]\n    pub fn desktop"), 18),
    ("R1", HELPER + "#[cfg(test)]\nmod tests {}\n", 20),
    ("R2", HELPER + "#[rstest]\nfn r() {}\n", 20),
    ("R2", HELPER + '#[path = "x.rs"]\nfn r() {}\n', 20),
    ("R3", HELPER + "mod more;\n", 20),
    ("R3", HELPER.replace("mod win {", "mod win {\n    mod deeper;"), 18),
    ("R4", HELPER + "macro_rules! m {\n    () => {};\n}\n", 20),
    ("R4", HELPER + 'include!("x.rs");\n', 20),
    ("R4", HELPER.replace("    pub fn desktop() {}", "    gen! {}"), 18),
    ("R4", HELPER + "::other::make! {}\n", 20),
]

# P1 (ruling 12): a test fn under a platform cfg lists with its platform, `#[ignore]` after `#[test]` as in A2-A3
PLATFORM = """#[cfg(windows)]
#[test]
fn win() {}

#[cfg(unix)]
#[test]
fn nix() {}

#[cfg(target_os = "linux")]
#[test]
#[ignore = "slow"]
fn lin() {}

#[cfg(target_os = "windows")]
#[test]
fn tw() {}

#[test]
fn every() {}

proptest! {
    #[cfg(windows)]
    #[test]
    fn prop_w(x in 0..2u8) {}
}
"""
WIN, NIX = Cfg(CfgOp.NAME, "windows"), Cfg(CfgOp.NAME, "unix")
LINUX, TW = Cfg(CfgOp.KEY, "target_os", value="linux"), Cfg(CfgOp.KEY, "target_os", value="windows")

# Ruling 13: a helper's own `mod x;` children, file or under an inline `mod`, at any depth, as rustc resolves them
DEEP_HELPER = HELPER + "mod more;\n\nmod inner {\n    mod deeper;\n}\n"
MORE, DEEP, DEEPER = "pub fn more() {}\nmod deep;\n", "pub fn deep() {}\n", "pub fn deeper() {}\n"


def deep_files(helper):
    """The module files of DEEP_HELPER at `helper` (entry.rs or entry/mod.rs: its children live under entry/)."""
    d = "tests/acceptance/entry"
    return {helper: DEEP_HELPER, f"{d}/more.rs": MORE, f"{d}/more/deep.rs": DEEP, f"{d}/inner/deeper.rs": DEEPER}


# M1 in a binary: each member reaches its helper module beside it (rustc resolves a `#[path]` module's child there)
H_MEMBER, HX_MEMBER = USES_HELPER.replace("entry", "h_help"), USES_HELPER.replace("entry", "hx_help")
H_HELPERS = {"h_help": HELPER, "hx_help": HELPER + "#[test]\nfn hidden() {}\n"}
# ruling 13 in a binary: d_help.rs's children live under d_help/ (rustc's rule for a non-mod.rs module file)
D_MEMBER, DX_MEMBER = USES_HELPER.replace("entry", "d_help"), USES_HELPER.replace("entry", "dx_help")
D_FILES = {**{f"{h}.rs": DEEP_HELPER for h in ("d_help", "dx_help")}, "d_help/more.rs": MORE,
           "d_help/more/deep.rs": DEEP, "d_help/inner/deeper.rs": DEEPER, "dx_help/more.rs": MORE,
           "dx_help/more/deep.rs": "#[test]\nfn hidden() {}\n", "dx_help/inner/deeper.rs": DEEPER}


def reader(files):
    return lambda rel: files.get(rel)


def listing(rel, text, files=None):
    return [(f.id, f.ignore.when, f.proptest) for f in anchors.test_fns(rel, text, None if files is None else reader(files))]


class TestFnsGrammarTest(unittest.TestCase):
    def test_allowed_rows_types_and_spans(self):
        got = {f.path: f for f in anchors.test_fns(MEMBER, ALLOWED)}
        self.assertEqual(list(got), ["plain", "always", "off_host", "prop_a", "prop_b", "prop_c"])
        self.assertEqual(got["plain"], TestFn("plain", MEMBER + "::plain", Ignore(IgnoreWhen.NEVER), (19, 21), False))
        self.assertEqual(got["always"].ignore, Ignore(IgnoreWhen.ALWAYS))
        off = got["off_host"].ignore
        self.assertEqual((off.when, off.cfg, off.cfg.text), (IgnoreWhen.OFF_HOST, Cfg(CfgOp.NOT, args=(Cfg(CfgOp.NAME, "windows"),)), "not(windows)"))
        self.assertEqual((off.runs_on("windows"), off.runs_on("linux")), (True, False))
        self.assertEqual((Ignore(IgnoreWhen.NEVER).runs_on("linux"), Ignore(IgnoreWhen.ALWAYS).runs_on("windows")), (True, False))
        self.assertEqual([got[n].proptest for n in got], [False] * 3 + [True] * 3)
        self.assertEqual(got["prop_a"].span, (37, 39))
        self.assertEqual(listing(MEMBER, N1_UNCOMPILED), [])

    def test_group_roots_list_nothing(self):
        self.assertEqual(listing(ROOT, ROOT_TEXT), [])
        self.assertEqual(listing(PROP_ROOT, PROP_ROOT_TEXT), [])
        quoted = 'const T: &str = "include!(concat!(env!(\\"OUT_DIR\\")))";\n// include!("y.rs");\n#[test]\nfn t() {}\n'
        self.assertEqual(listing(MEMBER, quoted), [(MEMBER + "::t", IgnoreWhen.NEVER, False)])

    def test_each_refused_shape_names_its_class_and_line(self):
        for cls, rel, text, line in REFUSALS:
            with self.subTest(cls=cls, text=text):
                with self.assertRaises(ListerError) as e:
                    anchors.test_fns(rel, text)
                self.assertEqual(e.exception.rel, rel)
                self.assertRegex(str(e.exception), rf"^test lister: {re.escape(rel)}: .+ at line {line}: "
                                                   rf"not in the test lister's grammar \({cls}\)$")
                self.assertIsInstance(e.exception, ValueError)

    def test_a_member_lists_through_its_helper_module(self):  # M1: bare, at its `#[path]`, as entry.rs or mod.rs
        prop = "tests/property/test_f01.rs"
        for helper in (HELPER_MOD, HELPER_RS):
            with self.subTest(helper=helper):
                self.assertEqual(listing(MEMBER, USES_HELPER, {helper: HELPER}), [(MEMBER + "::t", IgnoreWhen.NEVER, False)])
        self.assertEqual(listing(prop, PROP_HELPER, {HELPER_MOD: HELPER}), [(prop + "::p", IgnoreWhen.NEVER, False)])
        root = Path(tempfile.mkdtemp(prefix="lister_dir_"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "tests/acceptance/entry").mkdir(parents=True)
        (root / HELPER_MOD).write_text(HELPER, encoding="utf-8")
        self.assertEqual([f.id for f in anchors.test_fns(MEMBER, USES_HELPER, anchors.dir_reader(root))], [MEMBER + "::t"])
        self.assertIsNone(anchors.dir_reader(root)(HELPER_RS))

    def test_a_helper_module_holding_more_than_helpers_is_refused(self):
        for cls, text, line in HELPER_REFUSALS:
            with self.subTest(cls=cls, text=text[-40:]):
                with self.assertRaises(ListerError) as e:
                    listing(MEMBER, USES_HELPER, {HELPER_RS: text})
                self.assertRegex(e.exception.reason, rf"^the decl `mod entry` \(its module {re.escape(HELPER_RS)}, line "
                                                     rf"{line}: .+\) at line 1: not in the test lister's grammar \({cls}\)$")

    def test_a_helper_lists_through_its_child_modules_at_any_depth(self):  # ruling 13
        for helper in (HELPER_MOD, HELPER_RS):
            with self.subTest(helper=helper):
                self.assertEqual(listing(MEMBER, USES_HELPER, deep_files(helper)), [(MEMBER + "::t", IgnoreWhen.NEVER, False)])

    def test_a_test_fn_reachable_through_a_helper_is_refused_at_any_depth(self):  # ruling 13
        d = "tests/acceptance/entry"
        cases = [  # (class, files changed from deep_files(HELPER_RS), the reason's tail)
            ("R1", {f"{d}/more.rs": MORE + "#[test]\nfn hidden() {}\n"}, f"its module {d}/more.rs, line 3: a test attribute"),
            ("R1", {f"{d}/more/deep.rs": DEEP + "#[test]\nfn hidden() {}\n"}, f"its module {d}/more/deep.rs, line 2: a test attribute"),
            ("R1", {f"{d}/inner/deeper.rs": "mod m {\n    #[test]\n    fn hidden() {}\n}\n"},
             f"its module {d}/inner/deeper.rs, line 2: a test attribute"),
            ("R3", {f"{d}/more/deep.rs": None}, "the decl `mod deep` with 0 module files"),
            ("R3", {f"{d}/more/deep/mod.rs": DEEP}, "the decl `mod deep` with 2 module files"),
            ("R2", {f"{d}/more.rs": '#[path = "deep.rs"]\nmod deep;\n'}, f"its module {d}/more.rs, line 1: the attribute `#[path..]`"),
            ("R3", {f"{d}/more.rs": "fn f() {\n    mod deep;\n}\n"}, f"its module {d}/more.rs, line 2: the decl `mod deep`"),
            ("R4", {f"{d}/more/deep.rs": "gen! {}\n"}, "the macro invocation `gen!`"),
        ]
        for cls, change, tail in cases:
            with self.subTest(change=list(change)):
                files = {k: v for k, v in {**deep_files(HELPER_RS), **change}.items() if v is not None}
                with self.assertRaises(ListerError) as e:
                    listing(MEMBER, USES_HELPER, files)
                self.assertIn(tail, e.exception.reason)
                self.assertTrue(e.exception.reason.endswith(f"not in the test lister's grammar ({cls})"), e.exception.reason)

    def test_a_helper_decl_the_lister_cannot_judge_is_refused(self):
        cases = [  # (text, files, reason before " at line N")
            (USES_HELPER, None, "the decl `mod entry`"),
            (USES_HELPER, {}, "the decl `mod entry` with 0 module files"),
            (USES_HELPER, {HELPER_MOD: HELPER, HELPER_RS: HELPER}, "the decl `mod entry` with 2 module files"),
            ("pub " + USES_HELPER, {HELPER_RS: HELPER}, "the decl `mod entry`"),
            ("fn f() {\n    mod entry;\n}\n", {"tests/acceptance/entry.rs": HELPER}, "the decl `mod entry`"),
            (PROP_HELPER.replace("acceptance/entry", "acceptance/other"), {HELPER_MOD: HELPER}, "the attribute `#[path..]`"),
        ]
        for text, files, reason in cases:
            with self.subTest(text=text[:30], files=files and list(files)):
                with self.assertRaises(ListerError) as e:
                    listing(MEMBER, text, files)
                self.assertRegex(e.exception.reason, rf"^{re.escape(reason)} at line \d+: not in the test lister's grammar "
                                                     r"\(R[23]\)$")

    def test_parse_cfg_only_the_grammar(self):
        toks = rust_src.tokens("not(windows) unix not(unix) all(windows)")
        self.assertEqual(anchors.parse_cfg(toks, 0, 4), Cfg(CfgOp.NOT, args=(Cfg(CfgOp.NAME, "windows"),)))
        self.assertIsNone(anchors.parse_cfg(toks, 4, 5))
        self.assertIsNone(anchors.parse_cfg(toks, 5, 9))
        self.assertIsNone(anchors.parse_cfg(toks, 9, 13))
        self.assertEqual((Cfg(CfgOp.NAME, "windows").on("windows"), Cfg(CfgOp.NAME, "windows").on("linux")), (True, False))

    def test_a_platform_gated_test_lists_with_its_platform(self):  # P1, ruling 12
        got = {f.path: f for f in anchors.test_fns(MEMBER, PLATFORM)}
        self.assertEqual({n: f.platform for n, f in got.items()},
                         {"win": WIN, "nix": NIX, "lin": LINUX, "tw": TW, "every": None, "prop_w": WIN})
        self.assertEqual((got["lin"].ignore, got["prop_w"].proptest, got["lin"].platform.text),
                         (Ignore(IgnoreWhen.ALWAYS), True, 'target_os = "linux"'))
        on = {os_: sorted(n for n, f in got.items() if f.compiled_on(os_)) for os_ in ("windows", "linux", "macos")}
        self.assertEqual(on, {"windows": ["every", "prop_w", "tw", "win"], "linux": ["every", "lin", "nix"],
                              "macos": ["every", "nix"]})

    def test_host_os_names_each_known_host_and_refuses_others(self):
        self.assertEqual([anchors.host_os(p) for p in ("win32", "linux", "darwin", "freebsd14")],
                         ["windows", "linux", "macos", "freebsd"])
        self.assertRaises(ValueError, anchors.host_os, "emscripten")
        self.assertIn(anchors.host_os(), ("windows", "linux", "macos", "freebsd"))

    def test_compiled_out_is_each_listed_test_a_host_does_not_compile(self):  # its proof: no verdict
        files = {MEMBER: PLATFORM, "tests/acceptance/r_y.rs": "#[test]\nfn y() {}\n"}
        items = [MEMBER + "::win", MEMBER + "::nix", MEMBER + "::every", "tests/acceptance/r_y.rs::y",
                 "tests/acceptance/x.py::test_x", "tests/acceptance/gone.rs::t"]
        self.assertEqual(anchors.compiled_out(reader(files), items, "linux"), {MEMBER + "::win": WIN})
        self.assertEqual(anchors.compiled_out(reader(files), items, "windows"), {MEMBER + "::nix": NIX})
        self.assertEqual(anchors.compiled_out(reader(files), [MEMBER], "macos"),  # a file: each of its tests
                         {MEMBER + "::win": WIN, MEMBER + "::lin": LINUX, MEMBER + "::tw": TW, MEMBER + "::prop_w": WIN})
        with self.assertRaises(ListerError):
            anchors.compiled_out(reader({MEMBER: "#[cfg(not(unix))]\n#[test]\nfn t() {}\n"}), [MEMBER + "::t"], "linux")

    def test_parse_cfg_by_position(self):  # the ignore position does not widen with P1's platforms
        toks = rust_src.tokens('unix target_os = "linux" not(windows)')
        self.assertIsNone(anchors.parse_cfg(toks, 0, 1))
        self.assertEqual(anchors.parse_cfg(toks, 0, 1, anchors.PLATFORM_CFG), NIX)
        self.assertIsNone(anchors.parse_cfg(toks, 1, 4))
        self.assertEqual(anchors.parse_cfg(toks, 1, 4, anchors.PLATFORM_CFG), LINUX)
        self.assertIsNone(anchors.parse_cfg(toks, 4, 8, anchors.PLATFORM_CFG))
        self.assertEqual(anchors.parse_cfg(toks, 4, 8), Cfg(CfgOp.NOT, args=(WIN,)))

    def test_split_item(self):
        self.assertEqual(anchors.split_item("tests/a/r.rs::t"), ("tests/a/r.rs", "t"))
        self.assertEqual(anchors.split_item("tests/a/r.rs::m::t"), ("tests/a/r.rs", "m::t"))
        self.assertEqual(anchors.split_item("tests/test_a.py::Case::t"), ("tests/test_a.py", "Case::t"))
        self.assertEqual(anchors.test_file("tests/a/r.rs::m::t"), "tests/a/r.rs")


class ListerModulesTest(unittest.TestCase):
    def test_lister_modules_are_anchors_transitive_skill_imports(self):
        seen, todo = set(), ["anchors"]
        while todo:
            name = todo.pop()
            seen.add(name)
            tree = ast.parse((SCRIPTS / f"{name}.py").read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
                todo += [n for n in names if (SCRIPTS / f"{n}.py").exists() and n not in seen]
        self.assertEqual(anchors.LISTER_MODULES[0], "anchors")
        self.assertEqual(set(anchors.LISTER_MODULES), seen)

    def test_anchors_imports_beside_older_scanner_modules(self):
        d = Path(tempfile.mkdtemp(prefix="lister_old_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        shutil.copyfile(SCRIPTS / "anchors.py", d / "anchors.py")
        (d / "rust_src.py").write_text("def tokens(text):\n    return []\n", encoding="utf-8")
        (d / "rust_tests.py").write_text("DERIVED = ''\n", encoding="utf-8")
        p = subprocess.run([sys.executable, "-c", "import anchors; print(anchors.property_file('F01', anchors.BUILTIN['cargo']))"],
                           cwd=d, capture_output=True, text=True)
        self.assertEqual(p.stdout.strip(), "tests/property/test_f01.rs", p.stderr)


class ScannerPartsTest(unittest.TestCase):
    def test_functions_attrs_and_unchanged_keys(self):
        text = '#[test]\n#[ignore = "a ] b"]\npub async fn t() {}\n#[cfg_attr(\n  unix,\n  ignore)]\nconst fn h() {}\nfn n() {}\n'
        toks = rust_src.tokens(text)
        fns = rust_src.functions(toks)
        self.assertEqual([(f["name"], f["test"], f["line"]) for f in fns], [("t", True, 3), ("h", False, 7), ("n", False, 8)])
        self.assertEqual([[toks[a][2] for a, _ in f["attrs"]] for f in fns], [[1, 2], [4], []])
        self.assertEqual([f["attrs"] for f in fns], [rust_src.item_attrs(toks, f["start"]) for f in fns])
        self.assertTrue(all(toks[a][1] == "#" and toks[b][1] == "]" for f in fns for a, b in f["attrs"]))

    def test_mod_items_and_mod_decls(self):
        toks = rust_src.tokens('mod x;\npub mod y;\nmod z { }\n#[path = ".."]\nmod w;\n')
        self.assertEqual([(toks[i][2], n, k) for i, n, k in rust_src.mod_items(toks)],
                         [(1, "x", "decl"), (2, "y", "decl"), (3, "z", "inline"), (5, "w", "decl")])
        self.assertEqual(rust_src.mod_decls(toks), ["x", "y", "w"])

    def test_depth_is_public(self):
        toks = rust_src.tokens("fn f() { g([1, (2)]) }")
        self.assertEqual(rust_src.depth(toks, 0, 6), 1)
        self.assertFalse(hasattr(rust_src, "_depth"))

    def test_derived_include_moved_beside_its_data(self):
        self.assertEqual(rust_tests.derived_include(PROP_ROOT), INCLUDE.format(d="property"))
        self.assertEqual(rust_tests.derived_include(ROOT), INCLUDE.format(d="acceptance"))
        self.assertIsNone(rust_tests.derived_include(MEMBER))
        twice = ROOT_TEXT + INCLUDE.format(d="acceptance") + "\n"
        self.assertEqual(rust_tests.strip_derived_include(ROOT, twice),
                         twice.replace(INCLUDE.format(d="acceptance"), "", 1))
        self.assertEqual(rust_tests.strip_derived_include(MEMBER, twice), twice)



def shipped_code():
    """(rel, line number, line) of every shipped skill script line (remote.SHIP_SKIP leaves out tests and legacy)."""
    for p in sorted(SCRIPTS.rglob("*.py")):
        rel = p.relative_to(SCRIPTS)
        if not any(part in remote.SHIP_SKIP for part in rel.parts):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                yield rel.as_posix(), n, line


class KeepChecksTest(unittest.TestCase):
    """The lister's one-owner checks over the shipped skill (proof-integrity-core A2c): each rule has one home."""

    def hits(self, pattern, allowed):
        return [f"{rel}:{n}" for rel, n, line in shipped_code() if re.search(pattern, line) and rel not in allowed]

    def test_no_item_split_outside_anchors(self):  # C6-3: anchors.split_item and test_file are the one split
        self.assertEqual(self.hits(r"""\.split\(["']::["']\)\[0\]|\.partition\(["']::["']\)""", {"anchors.py"}), [])

    def test_derived_include_rule_and_data_only_in_rust_tests(self):  # C6-1: the one rule of which include! passes
        self.assertEqual(self.hits(r"\bdef derived_include\b|/test_groups/\x27", {"rust_tests.py"}), [])

    def test_mod_item_scan_only_in_rust_src(self):  # C7-3, A2b build ruling 2: rust_src.mod_items is the one scan
        pattern = r'\b(?:tok|t)\s*==\s*"mod"|\[1\]\s*==\s*"mod"|\("ident",\s*"mod"\)'
        self.assertEqual(self.hits(pattern, {"rust_src.py", "anchors.py"}), [])

@unittest.skipUnless(HAVE_RUSTC, "rustc not on PATH")
class FixtureBinaryTest(unittest.TestCase):
    """Each allowed id, and each compiled refusal's missed name, as libtest names it."""

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="lister_bin_"))
        members = {"r_ok": ALLOWED, "r1_a": R1_A, "r1_b": R1_B, "r_h": H_MEMBER, "r_hx": HX_MEMBER, "r_plat": PLATFORM,
                   "r_d": D_MEMBER, "r_dx": DX_MEMBER, **{s: t for s, t, _ in COMPILED_REFUSALS}}
        root = TOY_PROPTEST
        for rel, text in {**{f"{s}.rs": t for s, t in {**members, **H_HELPERS}.items()}, **D_FILES}.items():
            (cls.dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (cls.dir / rel).write_text(text, encoding="utf-8")
        for stem in members:
            root += f'#[path = "{(cls.dir / stem).as_posix()}.rs"]\nmod {stem};\n'
        (cls.dir / "group.rs").write_text(root, encoding="utf-8")
        exe = cls.dir / ("group.exe" if os.name == "nt" else "group")
        b = subprocess.run(["rustc", "--test", "--edition", "2021", "-A", "warnings", "group.rs", "-o", exe.name],
                           cwd=cls.dir, capture_output=True, text=True)
        if b.returncode:
            raise AssertionError(b.stderr[-2000:])

        def names(*flags):
            out = subprocess.run([str(exe), "--list", *flags], capture_output=True, text=True).stdout
            return {ln[:-len(": test")] for ln in out.splitlines() if ln.endswith(": test")}
        cls.listed, cls.ignored = names(), names("--ignored")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_allowed_ids_are_the_binary_names(self):
        fns = anchors.test_fns("tests/acceptance/r_ok.rs", ALLOWED)
        self.assertEqual({"r_ok::" + f.path for f in fns}, {n for n in self.listed if n.startswith("r_ok::")})
        host = "windows" if os.name == "nt" else "linux"
        self.assertEqual({"r_ok::" + f.path for f in fns if not f.ignore.runs_on(host)},
                         {n for n in self.ignored if n.startswith("r_ok::")})

    def test_refused_shapes_hold_names_a_silent_lister_would_miss(self):
        for stem, text, missed in COMPILED_REFUSALS:
            with self.subTest(stem=stem):
                self.assertIn(f"{stem}::{missed}", self.listed)
                self.assertRaises(ListerError, anchors.test_fns, f"tests/acceptance/{stem}.rs", text)
        self.assertTrue({"r1_a::a", "r1_a::r1_b::t", "r1_b::t"} <= self.listed, self.listed)
        self.assertEqual(listing("tests/acceptance/r1_b.rs", R1_B), [("tests/acceptance/r1_b.rs::t", IgnoreWhen.NEVER, False)])
        with self.assertRaisesRegex(ListerError, r"\(R1\)$"):  # with a reader too: r1_b.rs is no helper module
            listing("tests/acceptance/r1_a.rs", R1_A, {"tests/acceptance/r1_b.rs": R1_B})

    def test_platform_ids_are_the_binary_names_on_this_host(self):  # P1: rustc compiles out what compiled_on says
        fns, host = anchors.test_fns("tests/acceptance/r_plat.rs", PLATFORM), anchors.host_os()
        self.assertEqual({"r_plat::" + f.path for f in fns if f.compiled_on(host)},
                         {n for n in self.listed if n.startswith("r_plat::")})

    def test_a_helpers_children_resolve_as_rustc_does(self):  # ruling 13
        read = lambda rel: anchors.dir_reader(self.dir)(rel.removeprefix("tests/acceptance/"))  # noqa: E731
        self.assertEqual({"r_d::" + f.path for f in anchors.test_fns("tests/acceptance/r_d.rs", D_MEMBER, read)},
                         {n for n in self.listed if n.startswith("r_d::")})
        self.assertIn("r_dx::dx_help::more::deep::hidden", self.listed)
        with self.assertRaisesRegex(ListerError, r"its module tests/acceptance/dx_help/more/deep\.rs, line 1: a test attribute"):
            anchors.test_fns("tests/acceptance/r_dx.rs", DX_MEMBER, read)

    def test_a_helper_module_adds_no_name_and_one_with_a_test_is_refused(self):  # M1
        files = {f"tests/acceptance/{stem}.rs": text for stem, text in H_HELPERS.items()}
        self.assertEqual({"r_h::" + f.path for f in anchors.test_fns("tests/acceptance/r_h.rs", H_MEMBER, reader(files))},
                         {n for n in self.listed if n.startswith("r_h::")})
        self.assertIn("r_hx::hx_help::hidden", self.listed)
        with self.assertRaisesRegex(ListerError, r"its module tests/acceptance/hx_help\.rs, line 20: a test attribute.+\(R1\)$"):
            listing("tests/acceptance/r_hx.rs", HX_MEMBER, files)


class HarnessSeamsTest(unittest.TestCase):  # the two facts a harness's place rule reads (core A2d, P1)
    def test_helper_fns_judges_a_helper_module_on_its_own(self):
        files = {f"tests/acceptance/{stem}.rs": text for stem, text in H_HELPERS.items()}
        for rel, text in files.items():
            if "#[test]" not in text:
                self.assertEqual(anchors.helper_fns(rel, text, reader(files)), [], rel)
        bad = "#![allow(dead_code)]\npub fn help() {}\n#[test]\nfn hidden() {}\n"
        with self.assertRaisesRegex(ListerError, r"^test lister: tests/acceptance/entry/mod\.rs: a test attribute at line 3: .+\(R1\)$"):
            anchors.helper_fns("tests/acceptance/entry/mod.rs", bad, reader({}))
        self.assertEqual(anchors.helper_fns("tests/acceptance/entry/mod.rs", bad.split("#[test]")[0], reader({})), [])

    def test_entry_module_is_the_file_a_roots_mod_entry_loads(self):
        self.assertEqual(anchors.entry_module(ROOT, ROOT_TEXT), "tests/acceptance/entry/mod.rs")
        self.assertEqual(anchors.entry_module(PROP_ROOT, PROP_ROOT_TEXT), "tests/acceptance/entry/mod.rs")
        self.assertEqual(anchors.entry_module(PROP_ROOT, PROP_ROOT_TEXT.replace("../acceptance/", "../other/")),
                         "tests/other/entry/mod.rs")
        self.assertIsNone(anchors.entry_module(MEMBER, "#[test]\nfn t() {}\n"))


if __name__ == "__main__":
    unittest.main()
