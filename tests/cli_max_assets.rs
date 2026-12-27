//! Actual CLI tests for the optional maximum successful selected inventory count.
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
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");
const FLAG: &str = "--max-assets";
const CODE: &str = "ASSET_INVENTORY_LARGE";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-max-assets-{}-{}",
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
fn selected_successful_paths_count_once_including_same_contents() {
    let f = Fixture::new();
    let files = [
        ("mixed/a.png", PNG),
        ("mixed/b.png", PNG),
        ("mixed/c.JPG", JPEG),
        ("mixed/d.webp", WEBP),
        ("mixed/notes.txt", PNG),
        ("mixed/build/pruned.png", PNG),
    ];
    for (path, bytes) in files {
        f.put(path, bytes);
    }
    let stamps: Vec<_> = files
        .iter()
        .map(|(path, _)| fs::metadata(f.0.join(path)).unwrap().modified().unwrap())
        .collect();
    for (scope, label, count, schema) in [
        (&[][..], "PNG", 2, 1),
        (&["--jpeg"][..], "PNG/JPEG", 3, 3),
        (&["--webp"][..], "PNG/WebP", 3, 4),
        (&["--jpeg", "--webp"][..], "PNG/JPEG/WebP", 4, 4),
    ] {
        let default_args: Vec<_> = ["mixed", "--json"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let default = f.report(&default_args, 0);
        for maximum in [count - 1, count, count + 1] {
            let value = maximum.to_string();
            let args: Vec<_> = default_args
                .iter()
                .copied()
                .chain([FLAG, value.as_str()])
                .collect();
            let json = f.report(&args, i32::from(maximum < count));
            assert!(json.contains(&format!(r#""schema_version":{schema},"complete":true"#)));
            assert_eq!(
                json.split_once(r#"],"issues":["#).unwrap().0,
                default.split_once(r#"],"issues":["#).unwrap().0
            );
            assert_eq!(json.matches(CODE).count(), usize::from(maximum < count));
            assert!(
                !json.contains("ASSET_INVENTORY_EMPTY") && !json.contains("ASSET_INVENTORY_SMALL")
            );
            if maximum < count {
                assert!(json.contains(&format!(r#""code":"{CODE}","path":"","message":"Inventoried {count} {label} metadata record(s), above the project maximum of {maximum}."#)));
            } else {
                assert_eq!(json, default);
            }
        }
    }
    for ((path, bytes), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn count_finding_renders_all_outputs_and_pass_leaves_only_optional_html_setting() {
    let f = Fixture::new();
    f.put("one/a.png", PNG);
    f.put("one/b.webp", WEBP);
    for format in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--html"][..],
    ] {
        for extras in [
            &[][..],
            &["--webp"][..],
            &["--min-assets", "1"][..],
            &["--require-assets"][..],
        ] {
            let args: Vec<_> = ["one"]
                .into_iter()
                .chain(format.iter().copied())
                .chain(extras.iter().copied())
                .collect();
            let chosen: Vec<_> = args.iter().copied().chain([FLAG, "2"]).collect();
            let before = f.report(&args, 0);
            let after = f.report(&chosen, 0);
            if format == ["--html"] {
                policy_settings::assert_only_setting_added(&before, &after, FLAG, "2");
            } else {
                assert_eq!(before, after);
            }
        }
    }
    let text = f.report(&["one", FLAG, "1", "--webp"], 1);
    assert!(text.contains("warning [ASSET_INVENTORY_LARGE] (scan root): Inventoried 2 PNG/WebP metadata record(s), above the project maximum of 1."));
    let summary = f.report(&["one", FLAG, "1", "--webp", "--summary"], 1);
    assert!(summary.contains("ASSET_INVENTORY_LARGE: 1\n"));
    let html = f.report(&["one", FLAG, "0001", "--webp", "--html"], 1);
    assert!(
        html.contains(r#"<code>--max-assets</code></th><td class="metadata-value"><code>1</code>"#)
    );
    assert!(html.contains(r#"<code class="issue-code">ASSET_INVENTORY_LARGE</code>"#));
    assert!(html.contains(
        r#"<dt><code>ASSET_INVENTORY_LARGE</code></dt><dd class="number finding-code-count">1</dd>"#
    ));
    assert!(html.contains("(scan root)"));
}

#[test]
fn exact_and_inclusive_ranges_and_legacy_presence_coexist() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("two/a.png", PNG);
    f.put("two/b.png", PNG);
    for (root, minimum, maximum, expected, code) in [
        ("two", "1", "2", None, 0),
        ("two", "2", "2", None, 0),
        ("two", "2", "3", None, 0),
        ("two", "1", "1", Some(CODE), 1),
        ("two", "3", "4", Some("ASSET_INVENTORY_SMALL"), 1),
        ("empty", "1", "2", Some("ASSET_INVENTORY_SMALL"), 1),
    ] {
        let args = [root, "--min-assets", minimum, FLAG, maximum, "--json"];
        let report = f.report(&args, code);
        assert_eq!(
            report,
            f.report(
                &[FLAG, maximum, "--min-assets", minimum, "--json", root],
                code
            )
        );
        for check in [CODE, "ASSET_INVENTORY_SMALL"] {
            assert_eq!(
                report.matches(check).count(),
                usize::from(expected == Some(check))
            );
        }
    }
    assert_eq!(
        f.report(&["empty", FLAG, "1", "--json"], 0),
        f.report(&["empty", "--json"], 0)
    );
    let required = f.report(&["empty", FLAG, "1", "--require-assets", "--json"], 1);
    assert_eq!(
        required,
        f.report(&["empty", "--require-assets", "--json"], 1)
    );
    let required = f.report(&["two", FLAG, "1", "--require-assets", "--json"], 1);
    assert!(required.contains(CODE) && !required.contains("ASSET_INVENTORY_EMPTY"));
    let conflict = f.run(
        &[
            "missing",
            FLAG,
            "3",
            "--require-assets",
            "--min-assets",
            "1",
            "--json",
        ],
        2,
    );
    assert!(
        conflict.stdout.is_empty()
            && String::from_utf8(conflict.stderr)
                .unwrap()
                .contains("Choose either --min-assets or --require-assets")
    );
}

#[test]
fn malformed_unselected_and_incomplete_scans_never_invent_an_upper_bound_verdict() {
    let f = Fixture::new();
    f.put("broken/bad.png", b"not PNG");
    f.put("broken/bad.jpg", b"not JPEG");
    f.put("broken/animated.webp", ANIMATED);
    f.put("broken/valid.png", PNG);
    for flags in [&[][..], &["--jpeg", "--webp"][..]] {
        let args: Vec<_> = ["broken", "--json"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let chosen: Vec<_> = args.iter().copied().chain([FLAG, "1"]).collect();
        assert_eq!(f.report(&args, 1), f.report(&chosen, 1));
    }
    f.put("partial/a.png", PNG);
    f.put("partial/b.png", PNG);
    f.put("partial/z-child/c.png", PNG);
    for (minimum, maximum) in [("1", "1"), ("3", "3")] {
        let args = [
            "partial",
            "--max-entries",
            "3",
            "--min-assets",
            minimum,
            FLAG,
            maximum,
            "--max-total-file-bytes",
            "1",
            "--max-total-image-pixels",
            "1",
            "--json",
        ];
        let incomplete = f.report(&args, 2);
        assert!(
            incomplete.contains(r#""complete":false"#)
                && incomplete.contains(r#""path":"a.png""#)
                && incomplete.contains(r#""path":"b.png""#)
        );
        assert!(
            !incomplete.contains(CODE)
                && !incomplete.contains("ASSET_INVENTORY_SMALL")
                && !incomplete.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
                && !incomplete.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
        );
    }
    let previous = f.report(&["missing", "--json"], 2);
    assert_eq!(previous, f.report(&["missing", FLAG, "1", "--json"], 2));
    let html = f.report(&["partial", "--max-entries", "3", FLAG, "1", "--html"], 2);
    assert!(
        html.contains("The maximum inventory count also requires a completed scan.")
            && !html.contains(CODE)
    );
    let summary = f.report(
        &["partial", "--max-entries", "3", FLAG, "1", "--summary"],
        2,
    );
    assert!(summary.contains("incomplete") && !summary.contains(CODE));
}

#[test]
fn upper_bound_independent_of_other_budget_findings_and_caps_keep_equality() {
    let f = Fixture::new();
    f.put("two/a.png", PNG);
    f.put("two/b.png", PNG);
    let args = [
        "two",
        FLAG,
        "1",
        "--max-edge-pixels",
        "1",
        "--max-file-bytes",
        "1",
        "--max-image-pixels",
        "1",
        "--max-total-file-bytes",
        "1",
        "--max-total-image-pixels",
        "1",
        "--json",
    ];
    let json = f.report(&args, 1);
    for code in [
        CODE,
        "ASSET_TOTAL_FILE_BYTES_LARGE",
        "ASSET_TOTAL_IMAGE_PIXELS_LARGE",
    ] {
        assert_eq!(json.matches(code).count(), 1);
    }
    for code in [
        "PNG_DIMENSION_LARGE",
        "PNG_FILE_LARGE",
        "PNG_PIXEL_COUNT_LARGE",
    ] {
        assert_eq!(json.matches(code).count(), 2);
    }
    let passes = f.report(&["two", "--max-entries", "2", FLAG, "2", "--json"], 0);
    assert_eq!(
        passes,
        f.report(&["two", "--max-entries", "2", "--json"], 0)
    );
    let largest = f.report(
        &["two", FLAG, "20000", "--max-entries", "20000", "--json"],
        0,
    );
    assert_eq!(largest, f.report(&["two", "--json"], 0));
}

#[test]
fn strict_value_range_and_entry_conflicts_and_literal_roots() {
    let f = Fixture::new();
    for value in [
        "",
        "0",
        "-1",
        "+1",
        "1.0",
        "1e2",
        " 1",
        "1 ",
        "１",
        "1,000",
        "20001",
        "18446744073709551616",
        "--json",
    ] {
        let bad = f.run(&["missing", FLAG, value, "--json"], 2);
        assert!(
            bad.stdout.is_empty()
                && String::from_utf8(bad.stderr)
                    .unwrap()
                    .contains("--max-assets needs an integer from 1 to 20000.")
        );
    }
    let absent = f.run(&["missing", "--json", FLAG], 2);
    assert!(
        absent.stdout.is_empty()
            && String::from_utf8(absent.stderr)
                .unwrap()
                .contains("--max-assets needs an integer")
    );
    let duplicate = f.run(&["missing", FLAG, "1", FLAG, "2", "--json"], 2);
    assert!(
        duplicate.stdout.is_empty()
            && String::from_utf8(duplicate.stderr)
                .unwrap()
                .contains("Duplicate option")
    );
    for args in [
        ["missing", FLAG, "2", "--max-entries", "1", "--json"],
        ["missing", "--max-entries", "1", FLAG, "2", "--json"],
    ] {
        let bad = f.run(&args, 2);
        assert!(
            bad.stdout.is_empty()
                && String::from_utf8(bad.stderr)
                    .unwrap()
                    .contains("--max-assets (2) cannot exceed the effective --max-entries (1).")
        );
    }
    for args in [
        ["missing", FLAG, "2", "--min-assets", "3", "--json"],
        ["missing", "--min-assets", "3", FLAG, "2", "--json"],
    ] {
        let bad = f.run(&args, 2);
        assert!(
            bad.stdout.is_empty()
                && String::from_utf8(bad.stderr)
                    .unwrap()
                    .contains("--min-assets (3) cannot exceed --max-assets (2).")
        );
    }
    f.put("--max-assets/a.png", PNG);
    f.put("--max-assets/b.png", PNG);
    assert!(!f.report(&["--json", "--", FLAG], 0).contains(CODE));
    assert!(f
        .report(&[FLAG, "0001", "--json", "--", FLAG], 1)
        .contains(CODE));
}
