//! Actual CLI: explicit project relative UTF-8 key budget, never an OS path limit.
#[path = "support/policy_settings.rs"]
mod policy_settings;
use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
    sync::atomic::{AtomicUsize, Ordering},
};
static NEXT: AtomicUsize = AtomicUsize::new(0);
const BIN: &str = env!("CARGO_BIN_EXE_toris-asset-doctor");
const PNG: &[u8] = include_bytes!("../examples/demo/clean/gem.png");
const JPEG: &[u8] = include_bytes!("fixtures/jpeg/orientation-6.jpg");
const WEBP: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const FLAG: &str = "--max-relative-path-bytes";
const CODE: &str = "ASSET_RELATIVE_PATH_BYTES_LARGE";
const HINT:&str=" Relative asset-key bytes count raw UTF-8 relative paths, including separators and extensions, not OS path length.";
struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let p = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-relative-key-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            match fs::create_dir(&p) {
                Ok(()) => return Self(p),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("fixture: {e}"),
            }
        }
    }
    fn put(&self, rel: &str, bytes: &[u8]) {
        let p = self.0.join(rel);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, bytes).unwrap();
    }
    fn run(&self, args: &[&str], code: i32) -> Output {
        let out = Command::new(BIN)
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
        out
    }
    fn report(&self, args: &[&str], code: i32) -> String {
        let p = self.run(args, code);
        assert!(p.stderr.is_empty(), "{args:?}: {p:?}");
        String::from_utf8(p.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn raw_unicode_bytes_separator_and_extension_scope_in_actual_files() {
    let f = Fixture::new();
    let root = "Very long root label excluded from the budget";
    let files = [
        ("a/漢.png", PNG),
        ("b/🙂.png", PNG),
        ("folder/deep/tile.png", PNG),
        ("c/写真.jpg", JPEG),
        ("d/絵.webp", WEBP),
    ];
    for (name, data) in files {
        f.put(&format!("{root}/{name}"), data);
    }
    let before: Vec<_> = files
        .iter()
        .map(|(n, _)| {
            let p = f.0.join(root).join(n);
            (
                fs::read(&p).unwrap(),
                fs::metadata(p).unwrap().modified().unwrap(),
            )
        })
        .collect();
    for (scope, count) in [
        (&[][..], 2),
        (&["--jpeg"][..], 3),
        (&["--webp"][..], 3),
        (&["--jpeg", "--webp"][..], 4),
    ] {
        let mut args = vec!["scan", root, "--json"];
        args.extend_from_slice(scope);
        let prior = f.report(&args, 0);
        args.extend([FLAG, "9"]);
        let report = f.report(&args, 1);
        assert_eq!(report.matches(CODE).count(), count);
        let (inventory, issues) = report.split_once("\"issues\"").unwrap();
        assert_eq!(inventory, prior.split_once("\"issues\"").unwrap().0);
        assert!(issues.contains("\"path\":\"b/🙂.png\"") && issues.contains("10 UTF-8 bytes"));
        assert!(
            issues.contains("\"path\":\"folder/deep/tile.png\"")
                && issues.contains("20 UTF-8 bytes")
        );
        assert!(!issues.contains("\"path\":\"a/漢.png\""));
        if scope.contains(&"--jpeg") {
            assert!(
                issues.contains("\"path\":\"c/写真.jpg\"") && issues.contains("12 UTF-8 bytes")
            );
        }
        if scope.contains(&"--webp") {
            assert!(issues.contains("\"path\":\"d/絵.webp\""));
        }
        let abs = f.0.join(root);
        let mut reordered = vec!["scan", FLAG, "0009", "--json", abs.to_str().unwrap()];
        reordered.extend_from_slice(scope);
        assert_eq!(report, f.report(&reordered, 1));
    }
    for ((name, _), stamp) in files.iter().zip(before) {
        let p = f.0.join(root).join(name);
        assert_eq!(
            (
                fs::read(&p).unwrap(),
                fs::metadata(p).unwrap().modified().unwrap()
            ),
            stamp
        );
    }
}

#[test]
fn equality_and_positive_u64_limit_old_outputs_except_opt_in_html_context() {
    let f = Fixture::new();
    f.put("root/a/漢.png", PNG);
    for mode in [
        None,
        Some("--summary"),
        Some("--dimensions"),
        Some("--totals"),
        Some("--json"),
    ] {
        let mut args = vec!["scan", "root"];
        if let Some(m) = mode {
            args.push(m);
        }
        let old = f.report(&args, 0);
        for limit in ["9", "18446744073709551615"] {
            let mut chosen = args.clone();
            chosen.extend([FLAG, limit]);
            assert_eq!(old, f.report(&chosen, 0));
        }
    }
    let old = f.report(&["scan", "root", "--html"], 0);
    let html = f.report(&["scan", "root", "--html", FLAG, "9"], 0);
    assert_eq!(html.matches(HINT).count(), 1);
    policy_settings::assert_only_setting_added(&old, &html.replacen(HINT, "", 1), FLAG, "9");
    let warn = f.report(&["scan", "root", "--json", FLAG, "8"], 1);
    assert!(warn.contains(CODE) && warn.contains("9 UTF-8 bytes"));
    for v in [
        "0",
        "+1",
        "-1",
        "1.0",
        "1 ",
        "",
        "１",
        "18446744073709551616",
    ] {
        let p = f.run(&["scan", "missing", "--json", FLAG, v], 2);
        assert!(p.stdout.is_empty() && !p.stderr.is_empty());
    }
    for args in [
        vec!["scan", "missing", "--json", FLAG],
        vec!["scan", "missing", "--json", FLAG, "9", FLAG, "10"],
    ] {
        let p = f.run(&args, 2);
        assert!(p.stdout.is_empty() && !p.stderr.is_empty());
    }
    fs::create_dir(f.0.join(FLAG)).unwrap();
    assert!(f
        .report(&["scan", "--json", "--", FLAG], 0)
        .contains("\"complete\":true"));
}

#[test]
fn incomplete_can_warn_observed_paths_but_invalid_or_pruned_are_not_inventoried() {
    let f = Fixture::new();
    f.put("partial/a-over.png", PNG);
    f.put("partial/z/deep/late.png", PNG);
    let p = f.report(
        &["scan", "partial", "--max-depth", "1", "--json", FLAG, "5"],
        2,
    );
    assert!(
        p.contains("\"complete\":false")
            && p.contains(CODE)
            && p.contains("\"path\":\"a-over.png\"")
    );
    assert!(!p.contains("\"path\":\"z/deep/late.png\""));
    let html = f.report(
        &["scan", "partial", "--max-depth", "1", "--html", FLAG, "5"],
        2,
    );
    assert!(html.contains("Only observed paths are reviewed while the scan is incomplete."));
    f.put("broken/long-not-an-image.png", b"invalid");
    f.put("broken/build/ignored-long.png", PNG);
    let old = f.report(&["scan", "broken", "--json"], 1);
    assert_eq!(f.report(&["scan", "broken", "--json", FLAG, "1"], 1), old);
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["scan", "empty", "--json", FLAG, "1"], 0),
        f.report(&["scan", "empty", "--json"], 0)
    );
}

#[test]
fn composes_with_other_policies_without_changing_inventory_or_totals_metadata() {
    let f = Fixture::new();
    f.put("root/UI/item.png", PNG);
    f.put("root/Other/item.png", PNG);
    let a = [
        "scan",
        "root",
        "--json",
        "--lowercase-paths",
        "--require-unique-filenames",
        "--max-format-total-file-bytes",
        "png:1",
    ];
    let old = f.report(&a, 1);
    let mut args = a.to_vec();
    args.extend([FLAG, "1"]);
    let new = f.report(&args, 1);
    assert_eq!(new.matches(CODE).count(), 2);
    assert_eq!(
        old.split_once("\"issues\"").unwrap().0,
        new.split_once("\"issues\"").unwrap().0
    );
    for code in [
        "PNG_PATH_ASCII_UPPERCASE",
        "ASSET_FILENAME_COLLISION",
        "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE",
    ] {
        assert_eq!(new.matches(code).count(), old.matches(code).count());
    }
    for m in ["--totals", "--dimensions"] {
        let t = f.report(&["scan", "root", m, FLAG, "1"], 1);
        assert!(t.contains("0 error(s), 2 warning(s)") && !t.contains("item.png"));
    }
}
