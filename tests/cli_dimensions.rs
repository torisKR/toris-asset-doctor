//! Actual CLI tests for the opt-in encoded-dimensions inventory.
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
const WEBP_OTHER: &[u8] = include_bytes!("fixtures/webp/simple-lossy.webp");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-dimensions-{}-{}",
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

// Metadata-only PNGs are intentional for arbitrary dimensions and align with
// the scanner's header-level contract. Real PNG/JPEG/WebP fixtures coexist.
fn png_header(width: u32, height: u32) -> Vec<u8> {
    let mut data = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    data.extend(width.to_be_bytes());
    data.extend(height.to_be_bytes());
    data.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    data
}

fn group_rows(report: &str) -> Vec<&str> {
    report
        .lines()
        .skip_while(|line| !line.starts_with("Encoded dimensions by format"))
        .skip(1)
        .take_while(|line| line.starts_with("  "))
        .collect()
}

#[test]
fn encoded_groups_rank_records_then_format_and_numeric_dimensions() {
    let f = Fixture::new();
    for n in 0..3 {
        f.put(&format!("mixed/real-png-{n}.PNG"), PNG);
    }
    for (width, height, count) in [(32, 16, 2), (2, 40, 2), (10, 3, 2), (2, 39, 2), (16, 32, 1)] {
        for n in 0..count {
            f.put(
                &format!("mixed/mock-{width}-{height}-{n}.png"),
                &png_header(width, height),
            );
        }
    }
    for n in 0..2 {
        f.put(&format!("mixed/exif-{n}.JPG"), JPEG);
        f.put(&format!("mixed/webp-{n}.WeBp"), WEBP);
    }
    f.put("mixed/small.webp", WEBP_OTHER);
    f.put("mixed/broken-png.png", b"ordinary text");
    f.put("mixed/broken-jpeg.jpeg", b"ordinary text");
    f.put("mixed/broken-webp.webp", b"ordinary text");
    f.put("mixed/animated.webp", ANIMATED);

    for (flags, scope, records, warnings) in [
        (&[][..], "PNG", 12, 1),
        (&["--jpeg"][..], "PNG/JPEG", 14, 2),
        (&["--webp"][..], "PNG/WebP", 15, 3),
        (&["--jpeg", "--webp"][..], "PNG/JPEG/WebP", 17, 4),
    ] {
        let args: Vec<_> = ["mixed", "--dimensions"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let report = f.report(&args, 1);
        assert!(report.contains(&format!(
            "Checked 21 directory entries; {records} {scope} metadata record(s)."
        )));
        assert!(report.contains("Status: complete."));
        assert!(report.contains(&format!("0 error(s), {warnings} warning(s)")));
        assert!(report.contains("Metadata records by selected format:\n  PNG: 12\n"));
        assert_eq!(report.contains("  JPEG: 2\n"), flags.contains(&"--jpeg"));
        assert_eq!(report.contains("  WebP: 3\n"), flags.contains(&"--webp"));
        assert_eq!(
            report.contains("EXIF orientation is not applied.")
                && report.contains("JPEG dimensions"),
            flags.contains(&"--jpeg")
        );
        assert_eq!(
            report.contains("animation is not inventoried"),
            flags.contains(&"--webp")
        );
        let mut expected = vec![
            "  PNG 16x16: 3",
            "  PNG 2x39: 2",
            "  PNG 2x40: 2",
            "  PNG 10x3: 2",
            "  PNG 32x16: 2",
        ];
        if flags.contains(&"--jpeg") {
            expected.push("  JPEG 1200x800: 2");
        }
        if flags.contains(&"--webp") {
            expected.push("  WebP 32x16: 2");
        }
        expected.push("  PNG 16x32: 1");
        if flags.contains(&"--webp") {
            expected.push("  WebP 13x9: 1");
        }
        assert!(report.contains(&format!(
            "Encoded dimensions by format ({} group(s); counts):",
            expected.len()
        )));
        assert_eq!(group_rows(&report), expected);
        assert!(
            !report.contains("mock-") && !report.contains("broken-") && !report.contains("exif-")
        );
        let json_args: Vec<_> = ["mixed", "--json"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let json = f.report(&json_args, 1);
        assert_eq!(json.matches(r#""severity":"warning""#).count(), warnings);
        assert_eq!(json.matches(r#""width":"#).count(), records);
    }
}

#[test]
fn completed_empty_selected_formats_and_require_assets_are_visible() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    for (required, code, warnings) in [(false, 0, 0), (true, 1, 1)] {
        let mut args = vec!["empty", "--dimensions", "--jpeg", "--webp"];
        if required {
            args.push("--require-assets");
        }
        let report = f.report(&args, code);
        assert!(report.contains("Checked 0 directory entries; 0 PNG/JPEG/WebP metadata record(s)."));
        assert!(report.contains("Status: complete."));
        assert!(report
            .contains("Metadata records by selected format:\n  PNG: 0\n  JPEG: 0\n  WebP: 0\n"));
        assert!(report.contains("Encoded dimensions by format (0 group(s); counts):"));
        assert!(report.contains(&format!("0 error(s), {warnings} warning(s)")));
        assert!(group_rows(&report).is_empty());
    }
}

#[test]
fn incomplete_scan_only_reports_observed_groups_and_unchanged_exit_status() {
    let f = Fixture::new();
    f.put("partial/a.png", &png_header(32, 16));
    f.put("partial/z-nested/b.png", &png_header(64, 32));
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
        "--jpeg",
        "--webp",
    ];
    let args: Vec<_> = tail.into_iter().chain(["--dimensions"]).collect();
    let report = f.report(&args, 2);
    assert!(report.contains("Checked 2 directory entries; 1 PNG/JPEG/WebP metadata record(s)."));
    assert!(report.contains("Status: incomplete (observed subset only; not exhaustive)."));
    assert!(
        report.contains("Metadata records by selected format:\n  PNG: 1\n  JPEG: 0\n  WebP: 0\n")
    );
    assert!(report.contains("1 error(s), 1 warning(s)"));
    assert_eq!(group_rows(&report), ["  PNG 32x16: 1"]);
    assert!(!report.contains("a.png") && !report.contains("z-nested") && !report.contains("64x32"));

    let json_args: Vec<_> = tail.into_iter().chain(["--json"]).collect();
    let json = f.report(&json_args, 2);
    assert!(json.contains(r#""complete":false"#));
    assert_eq!(json.matches(r#""width":"#).count(), 1);
    assert_eq!(json.matches(r#""severity":"warning""#).count(), 1);
    assert_eq!(json.matches(r#""severity":"error""#).count(), 1);
    assert!(
        !json.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
            && !json.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
    );
}

#[test]
fn compact_dimensions_inventory_for_many_images_and_rare_outlier() {
    let f = Fixture::new();
    for n in 0..1000 {
        f.put(&format!("many/tile-{n:04}.png"), &png_header(32, 16));
    }
    f.put("many/rare-outlier.png", &png_header(33, 16));
    let sample = f.0.join("many/rare-outlier.png");
    let stamp = fs::metadata(&sample).unwrap().modified().unwrap();
    let bytes = fs::read(&sample).unwrap();
    let json = f.report(&["many", "--json"], 0);
    let report = f.report(&["many", "--dimensions"], 0);
    assert_eq!(group_rows(&report), ["  PNG 32x16: 1000", "  PNG 33x16: 1"]);
    assert!(report.contains("0 error(s), 0 warning(s)"));
    assert_eq!(f.report(&["--dimensions", "many"], 0), report);
    assert!(report.len() * 100 < json.len());
    assert!(!report.contains("tile-") && !report.contains("rare-outlier"));
    assert_eq!(fs::read(&sample).unwrap(), bytes);
    assert_eq!(fs::metadata(&sample).unwrap().modified().unwrap(), stamp);
    assert_eq!(fs::read_dir(f.0.join("many")).unwrap().count(), 1001);
}

#[test]
fn conflicts_root_errors_and_literal_path_use_existing_cli_conventions() {
    let f = Fixture::new();
    f.put("file.png", PNG);
    for root in ["missing", "file.png"] {
        let normal = f.run(&[root], 2);
        let dimensions = f.run(&[root, "--dimensions"], 2);
        assert!(normal.stdout.is_empty() && !normal.stderr.is_empty());
        assert_eq!(normal.stdout, dimensions.stdout);
        assert_eq!(normal.stderr, dimensions.stderr);
    }
    for other in ["--json", "--html", "--summary"] {
        let forward = f.run(&["missing", "--dimensions", other], 2);
        let reverse = f.run(&["missing", other, "--dimensions"], 2);
        assert!(forward.stdout.is_empty() && reverse.stdout.is_empty());
        assert_eq!(forward.stderr, reverse.stderr);
        assert!(String::from_utf8(forward.stderr)
            .unwrap()
            .contains("Choose only one of --dimensions, --summary, --json or --html."));
    }
    let duplicate = f.run(&["missing", "--dimensions", "--dimensions"], 2);
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option."));
    // The dimensions report must not change policy argument validation.
    for policy in [
        &["--power-of-two", "--power-of-two"][..],
        &["--min-assets", "0"][..],
        &["--min-assets", "1", "--require-assets"][..],
        &["--min-assets", "2", "--max-entries", "1"][..],
        &["--max-assets", "0"][..],
        &["--max-assets", "+1"][..],
        &["--max-assets", "1", "--max-assets", "2"][..],
        &["--max-assets", "2", "--max-entries", "1"][..],
        &["--min-assets", "3", "--max-assets", "2"][..],
    ] {
        let control_args: Vec<_> = ["missing"]
            .into_iter()
            .chain(policy.iter().copied())
            .collect();
        let new_args: Vec<_> = control_args
            .iter()
            .copied()
            .chain(["--dimensions"])
            .collect();
        let control = f.run(&control_args, 2);
        let new_mode = f.run(&new_args, 2);
        assert!(control.stdout.is_empty() && new_mode.stdout.is_empty());
        assert_eq!(control.stderr, new_mode.stderr);
    }
    f.put("--dimensions/tile.png", PNG);
    let literal = f.report(&["--", "--dimensions"], 0);
    let report = f.report(&["--dimensions", "--", "--dimensions"], 0);
    assert!(!literal.contains("dimensions inventory"));
    assert!(report.contains("dimensions inventory"));
    assert_eq!(group_rows(&report), ["  PNG 16x16: 1"]);
}
