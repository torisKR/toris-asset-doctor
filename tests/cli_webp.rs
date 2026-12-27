//! Actual CLI checks for opt-in static WebP metadata and selected formats.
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
const LOSSY: &[u8] = include_bytes!("fixtures/webp/simple-lossy.webp");
const LOSSLESS: &[u8] = include_bytes!("fixtures/webp/simple-lossless.webp");
const ALPHA: &[u8] = include_bytes!("fixtures/webp/extended-alpha.webp");
const METADATA: &[u8] = include_bytes!("fixtures/webp/extended-metadata.webp");
const ALIGNED: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-webp-{}-{}",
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

fn cap_file() -> Vec<u8> {
    let mut data = ALIGNED.to_vec();
    // Valid empty unknown-chunk envelopes; deliberately exceed the
    // documented metadata traversal cap, not the byte envelope.
    for _ in 0..128 {
        data.extend(b"JUNK");
        data.extend(0_u32.to_le_bytes());
    }
    let len = (data.len() - 8) as u32;
    data[4..8].copy_from_slice(&len.to_le_bytes());
    data
}

#[test]
fn literal_opt_in_and_encoded_dimensions_for_original_static_webp_fixtures() {
    let f = Fixture::new();
    let static_files = [
        ("a.WEBP", LOSSY, 13, 9),
        ("b.webp", LOSSLESS, 17, 11),
        ("c.WebP", ALPHA, 16, 8),
        ("d.webp", METADATA, 19, 7),
        ("e.webp", ALIGNED, 32, 16),
    ];
    for (name, bytes, _, _) in static_files {
        f.put(&format!("catalog/{name}"), bytes);
    }
    f.put("catalog/photo.JPG", JPEG);
    f.put("catalog/gem.png", PNG);
    f.put("catalog/unrelated.webp.txt", LOSSY);
    f.put("catalog/build/ignored.webp", ALPHA);
    let stamps: Vec<_> = static_files
        .iter()
        .map(|(name, _, _, _)| {
            fs::metadata(f.0.join("catalog").join(name))
                .unwrap()
                .modified()
                .unwrap()
        })
        .collect();
    let default = f.report(&["catalog", "--json"], 0);
    assert!(default.contains(r#""schema_version":1"#));
    assert!(!default.contains("selected_formats") && !default.contains("webp"));
    let jpeg = f.report(&["catalog", "--jpeg", "--json"], 0);
    assert!(jpeg.contains(r#""schema_version":3"#));
    assert!(jpeg.contains(r#""format":"jpeg""#));
    assert!(!jpeg.contains("selected_formats") && !jpeg.contains("webp"));
    for all in [false, true] {
        let mut args = vec!["catalog", "--webp", "--json"];
        if all {
            args.push("--jpeg")
        }
        let report = f.report(&args, 0);
        assert!(report.contains(r#""schema_version":4"#));
        assert!(report.contains(if all {
            r#""selected_formats":["png","jpeg","webp"]"#
        } else {
            r#""selected_formats":["png","webp"]"#
        }));
        assert!(report.contains(r#""format":"png""#));
        assert_eq!(report.contains(r#""format":"jpeg""#), all);
        assert_eq!(report.matches(r#""format":"webp""#).count(), 5);
        for (name, bytes, w, h) in static_files {
            assert!(
                report.contains(&format!(
                    r#"{{"path":"{name}","format":"webp","width":{w},"height":{h},"bytes":{}}}"#,
                    bytes.len()
                )),
                "{report}"
            );
        }
        assert!(!report.contains("build/") && !report.contains("unrelated.webp.txt"));
    }
    for ((name, data, _, _), stamp) in static_files.into_iter().zip(stamps) {
        let path = f.0.join("catalog").join(name);
        assert_eq!(fs::read(&path).unwrap(), data);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
    let html = f.report(&["catalog", "--webp", "--html"], 0);
    assert!(html.contains("PNG/WebP metadata inventory"));
    assert!(html.contains("<dt>WebP</dt>"));
    assert!(!html.contains("<dt>JPEG</dt>"));
    assert!(html.contains("Largest metadata records"));
    let text = f.report(&["catalog", "--webp"], 0);
    assert!(text.contains("local PNG/WebP preflight"));
    assert!(text.contains("animation is not inventoried"));
}

#[test]
fn schema4_selected_scope_is_explicit_for_empty_missing_and_incomplete_reports() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("partial/a.webp", ALIGNED);
    f.put("partial/z-child/b.webp", METADATA);
    for (scope, formats) in [
        (&[][..], r#""selected_formats":["png","webp"]"#),
        (
            &["--jpeg"][..],
            r#""selected_formats":["png","jpeg","webp"]"#,
        ),
    ] {
        let mut args = vec!["empty", "--webp", "--json"];
        args.extend_from_slice(scope);
        let empty = f.report(&args, 0);
        assert!(empty.contains(formats));
        assert!(
            empty.contains(r#""complete":true"#) && empty.contains(r#""assets":[],"issues":[]"#)
        );
        args.push("--require-assets");
        let required = f.report(&args, 1);
        assert!(required.contains("ASSET_INVENTORY_EMPTY") && required.contains(formats));
        let mut missing = vec![
            "missing",
            "--webp",
            "--json",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
        ];
        missing.extend_from_slice(scope);
        let invalid = f.report(&missing, 2);
        assert!(invalid.contains(formats) && invalid.contains(r#""complete":false"#));
        assert!(invalid.contains("SCAN_FAILED") && !invalid.contains("ASSET_INVENTORY_EMPTY"));
        let mut partial = vec![
            "partial",
            "--webp",
            "--max-entries",
            "2",
            "--json",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
        ];
        partial.extend_from_slice(scope);
        let incomplete = f.report(&partial, 2);
        assert!(incomplete.contains(formats) && incomplete.contains(r#""complete":false"#));
        assert!(incomplete.contains(r#""path":"a.webp","format":"webp""#));
        assert!(
            !incomplete.contains("ASSET_INVENTORY_EMPTY")
                && !incomplete.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
        );
        partial[3] = "1";
        let zero = f.report(&partial, 2);
        assert!(zero.contains(formats) && zero.contains(r#""assets":[]"#));
        assert!(!zero.contains("ASSET_INVENTORY_EMPTY"));
    }
}

#[test]
fn animation_trailing_and_truncation_have_distinct_warning_or_incomplete_semantics() {
    let f = Fixture::new();
    let mut trailing = ALIGNED.to_vec();
    trailing.extend(b"ordinary suffix");
    f.put("warnings/animated.webp", ANIMATED);
    f.put("warnings/trailing.webp", &trailing);
    f.put("warnings/truncated.webp", &LOSSY[..LOSSY.len() - 1]);
    f.put("warnings/not-webp.webp", b"ordinary text");
    let report = f.report(&["warnings", "--webp", "--json", "--require-assets"], 1);
    assert!(report.contains(r#""complete":true"#) && report.contains(r#""assets":[]"#));
    assert_eq!(report.matches("WEBP_HEADER_UNSUPPORTED").count(), 2);
    assert_eq!(report.matches("WEBP_HEADER_INVALID").count(), 2);
    assert!(report.contains("Animated WebP") && report.contains("Trailing bytes"));
    assert!(report.contains("ASSET_INVENTORY_EMPTY"));
    f.put("cap/a.webp", ALIGNED);
    f.put("cap/z-cap.webp", &cap_file());
    let report = f.report(
        &[
            "cap",
            "--webp",
            "--json",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
        ],
        2,
    );
    assert!(report.contains(r#""complete":false"#));
    assert!(report.contains(r#""path":"a.webp","format":"webp""#));
    assert!(report.contains(r#""severity":"error","code":"WEBP_HEADER_LIMIT","path":"z-cap.webp""#));
    assert!(
        !report.contains(r#""path":"z-cap.webp","format":"webp""#)
            && !report.contains("ASSET_INVENTORY_EMPTY")
            && !report.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
    );
}

#[test]
fn all_budget_rules_and_presence_apply_to_successful_static_webp() {
    let f = Fixture::new();
    f.put("one/tile.webp", LOSSY);
    let report = f.report(
        &[
            "one",
            "--webp",
            "--json",
            "--require-assets",
            "--max-edge-pixels",
            "1",
            "--max-file-bytes",
            "1",
            "--max-image-pixels",
            "1",
            "--dimension-multiple",
            "16x8",
            "--max-total-file-bytes",
            "1",
        ],
        1,
    );
    for code in [
        "WEBP_DIMENSION_LARGE",
        "WEBP_FILE_LARGE",
        "WEBP_PIXEL_COUNT_LARGE",
        "WEBP_DIMENSION_MISALIGNED",
        "ASSET_TOTAL_FILE_BYTES_LARGE",
    ] {
        assert_eq!(report.matches(code).count(), 1, "{report}");
    }
    assert!(report.contains("width remainder 13 px, height remainder 1 px"));
    assert!(report.contains(&format!(
        "Inventoried PNG/WebP file sizes total {} bytes",
        LOSSY.len()
    )));
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
    let reordered = f.report(
        &[
            "--max-total-file-bytes",
            "1",
            "--dimension-multiple",
            "16x8",
            "--webp",
            "--require-assets",
            "--max-image-pixels",
            "1",
            "--max-file-bytes",
            "1",
            "--max-edge-pixels",
            "1",
            "--json",
            "one",
        ],
        1,
    );
    assert_eq!(report, reordered);
    f.put("aligned/tile.webp", ALIGNED);
    let limit = ALIGNED.len().to_string();
    let normal = f.report(&["aligned", "--webp", "--json"], 0);
    assert_eq!(
        normal,
        f.report(
            &[
                "aligned",
                "--webp",
                "--json",
                "--require-assets",
                "--max-edge-pixels",
                "32",
                "--max-file-bytes",
                &limit,
                "--max-total-file-bytes",
                &limit,
                "--max-image-pixels",
                "512",
                "--dimension-multiple",
                "16x8"
            ],
            0
        )
    );
}

#[test]
fn literal_flags_and_invalid_usage_are_not_scans() {
    let f = Fixture::new();
    f.put("--webp/tile.webp", ALIGNED);
    let literal = f.report(&["--json", "--", "--webp"], 0);
    assert!(literal.contains(r#""schema_version":1"#));
    let selected = f.report(&["--webp", "--json", "--", "--webp"], 0);
    assert!(selected.contains(r#""selected_formats":["png","webp"]"#));
    for args in [
        &["missing", "--webp", "--webp", "--json"][..],
        &["missing", "--webp", "--json", "--html"][..],
        &["missing", "--webp", "--duplicates", "--json"][..],
    ] {
        let bad = f.run(args, 2);
        assert!(bad.stdout.is_empty() && !bad.stderr.is_empty());
    }
}

#[cfg(unix)]
#[test]
fn literal_webp_extension_paths_and_unread_links_follow_existing_scope() {
    use std::os::unix::fs::symlink;
    let f = Fixture::new();
    f.put("paths/hero\u{200b}.webp", LOSSY);
    f.put("paths/ edge/ordinary.webp", ALPHA);
    f.put("paths/trim.webp ", METADATA);
    f.put("paths/trim.webp.", METADATA);
    symlink(
        f.0.join("paths/hero\u{200b}.webp"),
        f.0.join("paths/link.webp"),
    )
    .unwrap();
    let without = f.report(&["paths", "--json"], 1);
    assert!(!without.contains("WEBP_PATH_WINDOWS_INCOMPATIBLE"));
    let report = f.report(&["paths", "--webp", "--json"], 1);
    assert_eq!(report.matches("WEBP_PATH_WINDOWS_INCOMPATIBLE").count(), 3);
    assert!(report.contains(r#""path":" edge/ordinary.webp","format":"webp""#));
    assert!(report.contains(r#""path":"hero"#));
    assert!(!report.contains(r#""path":"trim.webp ","format":"webp""#));
    assert!(!report.contains(r#""path":"trim.webp.","format":"webp""#));
    assert!(report.contains("SYMLINK_SKIPPED"));
    assert!(!report.contains(r#""path":"link.webp","format":"webp""#));
    let html = f.report(&["paths", "--webp", "--html"], 1);
    assert!(html.contains("Path note") && html.contains("U+200B"));
}

#[test]
fn webp_case_collision_only_counts_names_that_coexist_on_actual_filesystem() {
    let f = Fixture::new();
    f.put("case/Tile.webp", ALIGNED);
    f.put("case/tile.WEBP", ALIGNED);
    let count = fs::read_dir(f.0.join("case")).unwrap().count();
    let report = f.report(
        &["case", "--webp", "--json"],
        if count == 2 { 1 } else { 0 },
    );
    assert_eq!(
        report.matches("WEBP_PATH_CASE_COLLISION").count(),
        if count == 2 { 2 } else { 0 }
    );
}
