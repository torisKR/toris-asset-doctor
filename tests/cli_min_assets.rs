//! Actual CLI tests for the optional minimum successful selected inventory count.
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
const FLAG: &str = "--min-assets";
const CODE: &str = "ASSET_INVENTORY_SMALL";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-min-assets-{}-{}",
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
fn selected_successful_paths_count_once_including_equal_contents() {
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
        for minimum in [count - 1, count, count + 1] {
            let value = minimum.to_string();
            let args: Vec<_> = default_args
                .iter()
                .copied()
                .chain([FLAG, value.as_str()])
                .collect();
            let json = f.report(&args, i32::from(minimum > count));
            assert!(json.contains(&format!(r#""schema_version":{schema},"complete":true"#)));
            assert_eq!(
                json.split_once(r#"],"issues":["#).unwrap().0,
                default.split_once(r#"],"issues":["#).unwrap().0
            );
            assert_eq!(json.matches(CODE).count(), usize::from(minimum > count));
            assert!(!json.contains("ASSET_INVENTORY_EMPTY"));
            if minimum > count {
                assert!(json.contains(&format!(r#""code":"{CODE}","path":"","message":"Inventoried {count} {label} metadata record(s), below the project minimum of {minimum}."#)));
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
fn count_finding_is_rendered_by_all_outputs_and_pass_keeps_old_bytes() {
    let f = Fixture::new();
    f.put("one/a.png", PNG);
    f.put("one/b.webp", WEBP);
    for format in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--html"][..],
    ] {
        for extras in [&[][..], &["--webp"][..], &["--max-edge-pixels", "4097"][..]] {
            let args: Vec<_> = ["one"]
                .into_iter()
                .chain(format.iter().copied())
                .chain(extras.iter().copied())
                .collect();
            let expected_pass: Vec<_> = args.iter().copied().chain([FLAG, "1"]).collect();
            let before = f.report(&args, 0);
            let after = f.report(&expected_pass, 0);
            if format == ["--html"] {
                policy_settings::assert_only_setting_added(&before, &after, FLAG, "1");
            } else {
                assert_eq!(before, after);
            }
        }
    }
    let text = f.report(&["one", FLAG, "3", "--webp"], 1);
    assert!(text.contains("warning [ASSET_INVENTORY_SMALL] (scan root): Inventoried 2 PNG/WebP metadata record(s), below the project minimum of 3."));
    let summary = f.report(&["one", FLAG, "3", "--webp", "--summary"], 1);
    assert!(summary.contains("ASSET_INVENTORY_SMALL: 1\n"));
    let html = f.report(&["one", FLAG, "03", "--webp", "--html"], 1);
    assert!(
        html.contains(r#"<code>--min-assets</code></th><td class="metadata-value"><code>3</code>"#)
    );
    assert!(html.contains(r#"<code class="issue-code">ASSET_INVENTORY_SMALL</code>"#));
    assert!(html.contains(
        r#"<dt><code>ASSET_INVENTORY_SMALL</code></dt><dd class="number finding-code-count">1</dd>"#
    ));
    assert!(html.contains("(scan root)"));
}

#[test]
fn empty_malformed_unselected_and_partial_have_distinct_contracts() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    for flags in [&[][..], &["--jpeg", "--webp"][..]] {
        let args: Vec<_> = ["empty", FLAG, "1", "--json"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let json = f.report(&args, 1);
        assert!(
            json.contains(r#""assets":[]"#)
                && json.contains("Inventoried 0")
                && json.contains(CODE)
        );
        assert!(!json.contains("ASSET_INVENTORY_EMPTY"));
    }
    // Legacy option retains its original finding, not the new code.
    let legacy = f.report(&["empty", "--require-assets", "--json"], 1);
    assert!(legacy.contains("ASSET_INVENTORY_EMPTY") && !legacy.contains(CODE));
    f.put("broken/bad.png", b"not PNG");
    f.put("broken/bad.jpg", b"not JPEG");
    f.put("broken/animated.webp", ANIMATED);
    let bad = f.report(&["broken", FLAG, "1", "--webp", "--jpeg", "--json"], 1);
    assert!(bad.contains(r#""complete":true"#) && bad.contains(r#""assets":[]"#));
    for code in [
        "PNG_HEADER_INVALID",
        "JPEG_HEADER_INVALID",
        "WEBP_HEADER_UNSUPPORTED",
        CODE,
    ] {
        assert_eq!(bad.matches(code).count(), 1);
    }
    let unselected = f.report(&["broken", FLAG, "1", "--json"], 1);
    assert!(
        unselected.contains("PNG_HEADER_INVALID")
            && !unselected.contains("JPEG_HEADER_INVALID")
            && !unselected.contains("WEBP_HEADER_UNSUPPORTED")
    );
    f.put("partial/a.png", PNG);
    f.put("partial/z-child/b.png", PNG);
    for minimum in ["1", "2"] {
        let args = [
            "partial",
            "--max-entries",
            "2",
            FLAG,
            minimum,
            "--max-total-file-bytes",
            "1",
            "--max-total-image-pixels",
            "1",
            "--json",
        ];
        let incomplete = f.report(&args, 2);
        assert!(
            incomplete.contains(r#""complete":false"#) && incomplete.contains(r#""path":"a.png"#)
        );
        assert!(
            !incomplete.contains(CODE)
                && !incomplete.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
                && !incomplete.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
        );
    }
    let missing = f.report(&["missing", FLAG, "2", "--json"], 2);
    assert_eq!(missing, f.report(&["missing", "--json"], 2));
    let html = f.report(&["partial", "--max-entries", "2", FLAG, "2", "--html"], 2);
    assert!(
        html.contains("The minimum inventory count also requires a completed scan.")
            && !html.contains(CODE)
    );
}

#[test]
fn count_composes_with_other_policies_and_caps_keep_equality() {
    let f = Fixture::new();
    f.put("one/a.png", PNG);
    let args = [
        "one",
        FLAG,
        "2",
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
        "PNG_DIMENSION_LARGE",
        "PNG_FILE_LARGE",
        "PNG_PIXEL_COUNT_LARGE",
        "ASSET_TOTAL_FILE_BYTES_LARGE",
        "ASSET_TOTAL_IMAGE_PIXELS_LARGE",
    ] {
        assert_eq!(json.matches(code).count(), 1);
    }
    let passes = f.report(&["one", "--max-entries", "1", FLAG, "1", "--json"], 0);
    assert_eq!(
        passes,
        f.report(&["one", "--max-entries", "1", "--json"], 0)
    );
    let largest = f.report(
        &["one", FLAG, "20000", "--max-entries", "20000", "--json"],
        1,
    );
    assert!(largest.contains("minimum of 20000"));
}

#[test]
fn strict_value_conflicts_and_literal_roots_reject_before_scanning() {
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
        assert!(bad.stdout.is_empty());
        assert!(String::from_utf8(bad.stderr)
            .unwrap()
            .contains("--min-assets needs an integer from 1 to 20000."));
    }
    let absent = f.run(&["missing", "--json", FLAG], 2);
    assert!(
        absent.stdout.is_empty()
            && String::from_utf8(absent.stderr)
                .unwrap()
                .contains("--min-assets needs an integer")
    );
    let duplicate = f.run(&["missing", FLAG, "1", FLAG, "2", "--json"], 2);
    assert!(
        duplicate.stdout.is_empty()
            && String::from_utf8(duplicate.stderr)
                .unwrap()
                .contains("Duplicate option")
    );
    for args in [
        ["missing", FLAG, "1", "--require-assets", "--json"],
        ["missing", "--require-assets", FLAG, "1", "--json"],
    ] {
        let bad = f.run(&args, 2);
        assert!(
            bad.stdout.is_empty()
                && String::from_utf8(bad.stderr)
                    .unwrap()
                    .contains("Choose either --min-assets or --require-assets")
        );
    }
    for args in [
        ["missing", FLAG, "2", "--max-entries", "1", "--json"],
        ["missing", "--max-entries", "1", FLAG, "2", "--json"],
    ] {
        let bad = f.run(&args, 2);
        assert!(
            bad.stdout.is_empty()
                && String::from_utf8(bad.stderr)
                    .unwrap()
                    .contains("--min-assets (2) cannot exceed the effective --max-entries (1).")
        );
    }
    f.put("--min-assets/a.png", PNG);
    let literal = f.report(&["--json", "--", FLAG], 0);
    let chosen = f.report(&[FLAG, "0001", "--json", "--", FLAG], 0);
    assert_eq!(literal, chosen);
}
