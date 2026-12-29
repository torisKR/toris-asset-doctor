//! Actual CLI: optional filename-keyed project rule, not a global path or content check.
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
const FLAG: &str = "--require-unique-filenames";
const CODE: &str = "ASSET_FILENAME_COLLISION";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-unique-filenames-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            match fs::create_dir(&path) {
                Ok(()) => return Self(path),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("fixture: {e}"),
            }
        }
    }
    fn put(&self, rel: &str, bytes: &[u8]) {
        let path = self.0.join(rel);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, bytes).unwrap();
    }
    fn run(&self, args: &[&str], code: i32) -> Output {
        let output = Command::new(BIN)
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(output.status.code(), Some(code), "{args:?}: {output:?}");
        output
    }
    fn report(&self, args: &[&str], code: i32) -> String {
        let output = self.run(args, code);
        assert!(output.stderr.is_empty(), "{args:?}: {output:?}");
        String::from_utf8(output.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn exact_names_include_extensions_and_scope_independently_of_directory_case() {
    let f = Fixture::new();
    let paths = [
        ("icon.png", PNG),
        ("items/icon.png", PNG),
        ("ui/icon.png", PNG),
        ("case/Icon.png", PNG),
        ("extension/icon.PNG", PNG),
        ("one/photo.jpg", JPEG),
        ("two/photo.jpg", JPEG),
        ("alias/photo.jpeg", JPEG),
        ("a/atlas.webp", WEBP),
        ("b/atlas.webp", WEBP),
        ("build/icon.png", PNG),
    ];
    for (name, bytes) in paths {
        f.put(name, bytes);
    }
    let before: Vec<_> = paths
        .iter()
        .map(|(name, _)| {
            let p = f.0.join(name);
            (
                fs::read(&p).unwrap(),
                fs::metadata(p).unwrap().modified().unwrap(),
            )
        })
        .collect();
    for (scope, count) in [
        (&[][..], 3),
        (&["--jpeg"][..], 5),
        (&["--webp"][..], 5),
        (&["--jpeg", "--webp"][..], 7),
    ] {
        let mut old = vec!["scan", ".", "--json"];
        old.extend_from_slice(scope);
        let prior = f.report(&old, 0);
        let mut chosen = old.clone();
        chosen.push(FLAG);
        let report = f.report(&chosen, 1);
        assert_eq!(report.matches(CODE).count(), count);
        let (inventory, issues) = report.split_once("\"issues\"").unwrap();
        assert_eq!(prior.split_once("\"issues\"").unwrap().0, inventory);
        for path in ["icon.png", "items/icon.png", "ui/icon.png"] {
            assert!(issues.contains(&format!("\"path\":\"{path}\"")));
        }
        for path in [
            "case/Icon.png",
            "extension/icon.PNG",
            "alias/photo.jpeg",
            "build/icon.png",
        ] {
            assert!(!issues.contains(&format!("\"path\":\"{path}\"")));
        }
        assert!(issues.contains("3 successfully inventoried paths"));
        chosen.remove(0); // implicit scan form is equivalent
        assert_eq!(f.report(&chosen, 1), report);
    }
    for ((name, _), stamp) in paths.iter().zip(before) {
        let p = f.0.join(name);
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
fn incomplete_suppresses_collision_and_invalid_metadata_does_not_count() {
    let f = Fixture::new();
    f.put("partial/a/icon.png", PNG);
    f.put("partial/b/icon.png", PNG);
    f.put("partial/z/deep/late.png", PNG);
    let partial = f.report(&["scan", "partial", "--max-depth", "1", "--json", FLAG], 2);
    assert!(
        partial.contains("\"path\":\"a/icon.png\"") && partial.contains("\"path\":\"b/icon.png\"")
    );
    assert!(partial.contains("\"complete\":false") && !partial.contains(CODE));
    let old = f.report(&["scan", "partial", "--max-depth", "1", "--json"], 2);
    assert_eq!(old, partial);
    f.put("broken/a/icon.png", PNG);
    f.put("broken/b/icon.png", b"not a PNG");
    let old = f.report(&["scan", "broken", "--json"], 1);
    assert_eq!(f.report(&["scan", "broken", "--json", FLAG], 1), old);
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["scan", "empty", "--json", FLAG], 0),
        f.report(&["scan", "empty", "--json"], 0)
    );
    assert_eq!(
        f.report(&["scan", "missing", "--json", FLAG], 2),
        f.report(&["scan", "missing", "--json"], 2)
    );
}

#[test]
fn clean_html_only_adds_setting_and_other_modes_are_unchanged() {
    let f = Fixture::new();
    f.put("input/ui/icon.png", PNG);
    f.put("input/items/Icon.png", PNG);
    for mode in [
        None,
        Some("--summary"),
        Some("--dimensions"),
        Some("--totals"),
        Some("--json"),
    ] {
        let mut old = vec!["scan", "input"];
        if let Some(x) = mode {
            old.push(x);
        }
        let prior = f.report(&old, 0);
        old.push(FLAG);
        assert_eq!(f.report(&old, 0), prior);
    }
    let prior = f.report(&["scan", "input", "--html"], 0);
    let selected = f.report(&["scan", "input", "--html", FLAG], 0);
    policy_settings::assert_only_setting_added(&prior, &selected, FLAG, "Enabled");
    for flags in [
        &[FLAG, FLAG, "missing", "--json"][..],
        &[FLAG, "true", "missing", "--json"][..],
        &["--require-unique-filenames=true", "missing", "--json"][..],
    ] {
        let result = f.run(flags, 2);
        assert!(result.stdout.is_empty() && !result.stderr.is_empty());
    }
    fs::create_dir(f.0.join(FLAG)).unwrap();
    assert_eq!(
        f.report(&["scan", "--json", "--", FLAG], 0),
        f.report(&["scan", FLAG, "--json", "--", FLAG], 0)
    );
}

#[test]
fn selected_collision_is_independent_of_existing_policies_and_output_modes() {
    let f = Fixture::new();
    f.put("input/UI/Tile.PNG", PNG);
    f.put("input/Other/Tile.PNG", PNG);
    // Existing path case fold compares the WHOLE relative path. Distinct
    // parents here avoid needing case-variant siblings on insensitive disks.
    let flags = [
        "scan",
        "input",
        "--lowercase-paths",
        "--max-format-total-file-bytes",
        "png:1",
        "--require-format",
        "png",
    ];
    let mut old = flags.to_vec();
    old.push("--json");
    let before = f.report(&old, 1);
    old.push(FLAG);
    let chosen = f.report(&old, 1);
    assert_eq!(chosen.matches(CODE).count(), 2);
    for code in [
        "PNG_PATH_ASCII_UPPERCASE",
        "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE",
    ] {
        assert_eq!(chosen.matches(code).count(), before.matches(code).count());
    }
    assert!(!chosen.contains("PNG_PATH_CASE_COLLISION"));
    let summary = f.report(&["scan", "input", "--summary", FLAG], 1);
    assert!(summary.contains(CODE) && summary.contains("2"));
    for mode in ["--totals", "--dimensions"] {
        let text = f.report(&["scan", "input", mode, FLAG], 1);
        assert!(text.contains("0 error(s), 2 warning(s)") && !text.contains("Tile.PNG"));
    }
    let html = f.report(&["scan", "input", "--html", FLAG], 1);
    assert!(html.contains(CODE) && html.contains(FLAG));
}
