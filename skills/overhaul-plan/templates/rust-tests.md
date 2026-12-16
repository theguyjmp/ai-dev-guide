# Rust test layout

The one layout overhaul-build's test lister (anchors.test_fns) reads. A test file holding any other shape (a `mod`, a
`#[cfg]`, an attribute macro, a `macro_rules!`, an `include!`) is a plan_validate problem line. The planner writes
the files below once, before the module briefs, with `f` replaced by the lower-case id letter and `shop` by the
binary; the module subagents only add test files. Each test folder has one group target per id letter, whose
modules build.rs declares from the file names, so a new test file is only added, never listed.

`Cargo.toml` (root package, beside its `[package]`):
```toml
[[test]]
name = "acceptance_f"
path = "tests/acceptance/group_f.rs"

[[test]]
name = "property_f"
path = "tests/property/group_f.rs"

[dev-dependencies]
proptest = "1"
```

`build.rs` (root package):
```rust
//! Writes `$OUT_DIR/test_groups/<dir>/<area>.rs` for each test group root `tests/<dir>/group_<area>.rs`: one
//! `mod <stem>;` per sibling test file whose stem, less an optional `test_`, starts with the area (the longest
//! area wins). A test file no area fits stops the build.
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::{env, fs};

fn main() {
    let root = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR")).join("tests");
    let out = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR")).join("test_groups");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=tests");
    for dir in fs::read_dir(&root).expect("read tests/").flatten().map(|e| e.path()).filter(|p| p.is_dir()) {
        let mut stems: Vec<String> = fs::read_dir(&dir).expect("read a test dir").flatten().map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|x| x == "rs"))
            .filter_map(|p| p.file_stem().and_then(|s| s.to_str()).map(String::from))
            .collect();
        stems.sort();
        let mut groups: BTreeMap<String, String> = stems.iter()
            .filter_map(|s| s.strip_prefix("group_")).map(|a| (a.to_string(), String::new())).collect();
        if groups.is_empty() {
            continue;
        }
        let name = dir.file_name().and_then(|n| n.to_str()).expect("a UTF-8 test dir").to_string();
        for stem in stems.iter().filter(|s| !s.starts_with("group_")) {
            let rest = stem.strip_prefix("test_").unwrap_or(stem);
            let area = groups.keys().filter(|a| rest.starts_with(a.as_str())).max_by_key(|a| a.len()).cloned()
                .unwrap_or_else(|| panic!("tests/{name}/{stem}.rs: no group_<area>.rs of tests/{name} fits its name"));
            let path = dir.join(format!("{stem}.rs")).display().to_string();
            groups.entry(area).or_default().push_str(&format!("#[path = {path:?}]\nmod {stem};\n"));
        }
        fs::create_dir_all(out.join(&name)).expect("create the test_groups dir");
        for (area, mods) in groups {
            fs::write(out.join(&name).join(format!("{area}.rs")), mods).expect("write a test group");
        }
    }
}
```

`tests/acceptance/group_f.rs`:
```rust
//! Acceptance tests `f*`: one target, one module per test file (build.rs declares them).

mod entry;

include!(concat!(env!("OUT_DIR"), "/test_groups/acceptance/f.rs"));
```

`tests/acceptance/entry/mod.rs`, the only door into the product:
```rust
use std::process::{Command, Output};

/// Runs the built binary with `args`.
pub fn run(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_shop")).args(args).output().expect("run the binary")
}
```

`tests/property/group_f.rs`:
```rust
//! Property tests `test_f*`: one target, one module per test file (build.rs declares them).

#[path = "../acceptance/entry/mod.rs"]
mod entry;

include!(concat!(env!("OUT_DIR"), "/test_groups/property/f.rs"));
```

`tests/acceptance/f02_sum.rs`, an acceptance test file (`<id>_<what>.rs`; its tests run as `f02_sum::<fn>`):
```rust
use crate::entry;

#[test]
fn f02_sums_two() {
    let out = entry::run(&["sum", "2", "3"]);
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), "5");
}
```

`tests/property/test_f02.rs`, a property test file (1 to 3 `#[test] fn`s inside `proptest!`):
```rust
use crate::entry;
use proptest::prelude::*;

proptest! {
    #[test]
    fn f02_adds_zero(a in 0i64..100) {
        let out = entry::run(&["sum", &a.to_string(), "0"]);
        assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), a.to_string());
    }
}
```
