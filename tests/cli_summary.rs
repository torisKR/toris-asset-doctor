//! Actual CLI tests for optional compact terminal finding summary.
use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
    sync::atomic::{AtomicUsize, Ordering},
};

static NEXT: AtomicUsize = AtomicUsize::new(0);
const BIN: &str = env!("CARGO_BIN_EXE_toris-asset-doctor");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-terminal-summary-{}-{}",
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

// Metadata-only envelopes, consistent with the scanner's documented scope.
fn png_header(width: u32, height: u32) -> Vec<u8> {
    let mut data = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    data.extend(width.to_be_bytes());
    data.extend(height.to_be_bytes());
    data.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    data
}
#[test]
fn repeated_findings_compact_log_by_code_without_asset_paths_or_changes() {
    let f = Fixture::new();
    for i in 0..1000 {
        f.put(
            &format!("many/asset-synthetic-example-{i:04}.png"),
            b"ordinary text",
        );
    }
    let selected = f.0.join("many/asset-synthetic-example-0000.png");
    let stamp = fs::metadata(&selected).unwrap().modified().unwrap();
    let plain = f.report(&["many"], 1);
    let summary = f.report(&["many", "--summary"], 1);
    assert_eq!(
        summary,
        concat!(
            "Toris Asset Doctor | local PNG preflight summary\n",
            "Checked 1000 directory entries; 0 PNG metadata record(s).\n",
            "Status: complete.\n",
            "0 error(s), 1000 warning(s) (finding records, not unique files).\n",
            "Warnings by code:\n",
            "  PNG_HEADER_INVALID: 1000\n",
            "No PNG metadata records found.\n",
            "Details omitted; rerun without --summary for paths and messages.\n",
            "Read-only check; no files changed. This is not a full image decoder.\n",
        )
    );
    assert_eq!(plain.matches("warning [PNG_HEADER_INVALID]").count(), 1000);
    assert_eq!(summary.lines().count(), 9);
    assert!(summary.len() * 10 < plain.len());
    assert!(!summary.contains("asset-synthetic-example"));
    assert_eq!(f.report(&["--summary", "many"], 1), summary);
    assert_eq!(fs::metadata(&selected).unwrap().modified().unwrap(), stamp);
    assert_eq!(fs::read(&selected).unwrap(), b"ordinary text");
    assert_eq!(fs::read_dir(f.0.join("many")).unwrap().count(), 1000);
}

#[test]
fn summary_counts_selected_formats_and_all_records_sorted_by_count_then_code() {
    let f = Fixture::new();
    for i in 0..3 {
        f.put(&format!("mixed/invalid-png-{i}.png"), b"ordinary text");
    }
    for i in 0..2 {
        f.put(&format!("mixed/invalid-jpeg-{i}.JPG"), b"ordinary text");
    }
    f.put("mixed/invalid.webp", b"ordinary text");
    f.put("mixed/animated.webp", ANIMATED);
    f.put("mixed/tile.png", &png_header(32, 16));
    for (flags, scope, warnings) in [
        (&[][..], "PNG", 4),
        (&["--jpeg"][..], "PNG/JPEG", 6),
        (&["--webp"][..], "PNG/WebP", 6),
        (&["--webp", "--jpeg"][..], "PNG/JPEG/WebP", 8),
    ] {
        let args: Vec<_> = ["mixed", "--max-image-pixels", "1", "--summary"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let summary = f.report(&args, 1);
        assert!(summary.contains(&format!(
            "Checked 8 directory entries; 1 {scope} metadata record(s)."
        )));
        assert!(summary.contains(&format!("0 error(s), {warnings} warning(s)")));
        let mut expected = vec!["  PNG_HEADER_INVALID: 3"];
        if flags.contains(&"--jpeg") {
            expected.push("  JPEG_HEADER_INVALID: 2");
        }
        expected.push("  PNG_PIXEL_COUNT_LARGE: 1");
        if flags.contains(&"--webp") {
            expected.push("  WEBP_HEADER_INVALID: 1");
            expected.push("  WEBP_HEADER_UNSUPPORTED: 1");
        }
        let rows: Vec<_> = summary
            .lines()
            .filter(|line| line.starts_with("  "))
            .collect();
        assert_eq!(rows, expected);
        let json_args: Vec<_> = ["mixed", "--max-image-pixels", "1", "--json"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let json = f.report(&json_args, 1);
        assert_eq!(json.matches(r#""severity":"warning""#).count(), warnings);
        assert!(
            !summary.contains("invalid-png")
                && !summary.contains("tile.png")
                && !summary.contains("animated.webp")
        );
    }
}

#[test]
fn partial_counts_observed_subsets_and_suppresses_existing_whole_inventory_rules() {
    let f = Fixture::new();
    f.put("partial/a.png", &png_header(32, 16));
    f.put("partial/z-child/b.png", &png_header(32, 16));
    let tail = [
        "partial",
        "--max-entries",
        "2",
        "--require-assets",
        "--max-image-pixels",
        "1",
        "--max-total-file-bytes",
        "1",
        "--max-total-image-pixels",
        "1",
    ];
    let args: Vec<_> = tail.into_iter().chain(["--summary"]).collect();
    let summary = f.report(&args, 2);
    assert!(summary.contains("Checked 2 directory entries; 1 PNG metadata record(s)."));
    assert!(summary.contains("Status: incomplete (observed subset only; not exhaustive)."));
    assert!(summary.contains("1 error(s), 1 warning(s)"));
    assert!(summary.contains(
        "Errors by code:\n  SCAN_ENTRY_LIMIT: 1\nWarnings by code:\n  PNG_PIXEL_COUNT_LARGE: 1\n"
    ));
    assert!(
        !summary.contains("Status: complete")
            && !summary.contains("No findings")
            && !summary.contains("No PNG metadata records found.")
    );
    assert!(
        !summary.contains("ASSET_INVENTORY_EMPTY")
            && !summary.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
            && !summary.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
    );
    assert!(!summary.contains("a.png") && !summary.contains("z-child"));
}

#[test]
fn completed_empty_and_clean_are_distinguished_and_root_findings_are_counted() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    let empty = f.report(&["empty", "--summary", "--webp"], 0);
    assert!(
        empty.contains("No PNG/WebP metadata records found.")
            && empty.contains("0 error(s), 0 warning(s)")
    );
    assert!(
        !empty.contains("No findings in the metadata and policy checks.")
            && !empty.contains("Warnings by code:")
    );
    let required = f.report(
        &["empty", "--summary", "--jpeg", "--webp", "--require-assets"],
        1,
    );
    assert!(
        required.contains("No PNG/JPEG/WebP metadata records found.")
            && required.contains("  ASSET_INVENTORY_EMPTY: 1")
    );
    assert!(!required.contains("(scan root)"));
    f.put("clean/tile.png", &png_header(32, 16));
    let clean = f.report(&["clean", "--summary"], 0);
    assert!(
        clean.contains("No findings in the metadata and policy checks.")
            && clean.contains("1 PNG metadata record(s)")
    );
    assert!(!clean.contains("No PNG metadata records found."));
    let totals = f.report(
        &[
            "clean",
            "--summary",
            "--max-total-file-bytes",
            "1",
            "--max-total-image-pixels",
            "1",
        ],
        1,
    );
    assert!(totals.contains("Warnings by code:\n  ASSET_TOTAL_FILE_BYTES_LARGE: 1\n  ASSET_TOTAL_IMAGE_PIXELS_LARGE: 1\n"));
    assert!(!totals.contains("(scan root)"));
}

#[test]
fn summary_conflicts_and_root_fatal_behavior_are_unambiguous() {
    let f = Fixture::new();
    f.put("file.png", &png_header(32, 16));
    for root in ["missing", "file.png"] {
        let normal = f.run(&[root], 2);
        let summary = f.run(&[root, "--summary"], 2);
        assert_eq!(normal.stdout, summary.stdout);
        assert_eq!(normal.stderr, summary.stderr);
        assert!(summary.stdout.is_empty() && !summary.stderr.is_empty());
    }
    for other in ["--json", "--html"] {
        let forward = f.run(&["missing", "--summary", other], 2);
        let reverse = f.run(&["missing", other, "--summary"], 2);
        assert!(forward.stdout.is_empty() && reverse.stdout.is_empty());
        assert_eq!(forward.stderr, reverse.stderr);
        assert!(String::from_utf8(forward.stderr)
            .unwrap()
            .contains("Choose only one of --summary, --json or --html."));
    }
    let duplicate = f.run(&["missing", "--summary", "--summary"], 2);
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option."));
    for args in [
        ["missing", "--json", "--html"],
        ["missing", "--html", "--json"],
    ] {
        let prior = f.run(&args, 2);
        assert!(prior.stdout.is_empty());
        assert!(String::from_utf8(prior.stderr)
            .unwrap()
            .contains("Choose either --json or --html, not both."));
    }
    f.put("--summary/tile.png", &png_header(32, 16));
    let literal = f.report(&["--", "--summary"], 0);
    let summary = f.report(&["--summary", "--", "--summary"], 0);
    assert!(!literal.contains("preflight summary"));
    assert!(summary.contains("preflight summary"));
    assert!(summary.contains("1 PNG metadata record(s)."));
}
