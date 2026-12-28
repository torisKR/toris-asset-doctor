//! Actual CLI tests of the bounded opt-in observed metadata totals report.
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

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-totals-{}-{}",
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

// These intentionally small header-only inputs exercise encoded dimensions,
// not decompression or integrity of full pixel payloads.
fn png_header(width: u32, height: u32) -> Vec<u8> {
    let mut data = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    data.extend(width.to_be_bytes());
    data.extend(height.to_be_bytes());
    data.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    data
}

fn row(label: &str, count: usize, bytes: u128, pixels: u128) -> String {
    format!("{label}: {count} record(s); {bytes} file bytes; {pixels} encoded pixels.")
}

fn total_rows(report: &str) -> Vec<&str> {
    report
        .lines()
        .skip_while(|line| *line != "Observed metadata totals by selected format:")
        .skip(1)
        .take_while(|line| line.starts_with("  ") || line.starts_with("Total observed:"))
        .collect()
}

#[test]
fn mixed_actual_records_and_invalid_headers_are_accounted_exactly() {
    let f = Fixture::new();
    let extra = png_header(5, 7);
    f.put("mixed/secret-png-a.PNG", PNG);
    f.put("mixed/secret-png-b.png", &extra);
    f.put("mixed/secret-photo.JPG", JPEG);
    f.put("mixed/secret-atlas.WeBp", WEBP);
    f.put("mixed/secret-broken.png", b"not a PNG");
    f.put("mixed/secret-broken.jpg", b"not a JPEG");
    f.put("mixed/secret-animated.webp", ANIMATED);
    let p_bytes = (PNG.len() + extra.len()) as u128;
    let p_pixels = 16 * 16 + 5 * 7;
    for (flags, warnings) in [
        (&[][..], 1),
        (&["--jpeg"][..], 2),
        (&["--webp"][..], 2),
        (&["--jpeg", "--webp"][..], 3),
    ] {
        let args: Vec<_> = ["mixed", "--totals"]
            .into_iter()
            .chain(flags.iter().copied())
            .collect();
        let report = f.report(&args, 1);
        let mut expected = vec![row("  PNG", 2, p_bytes, p_pixels)];
        let (mut count, mut bytes, mut pixels) = (2, p_bytes, p_pixels);
        if flags.contains(&"--jpeg") {
            expected.push(row("  JPEG", 1, JPEG.len() as u128, 1200 * 800));
            count += 1;
            bytes += JPEG.len() as u128;
            pixels += 1200 * 800;
            assert!(report.contains("EXIF orientation is not applied."));
        }
        if flags.contains(&"--webp") {
            expected.push(row("  WebP", 1, WEBP.len() as u128, 32 * 16));
            count += 1;
            bytes += WEBP.len() as u128;
            pixels += 32 * 16;
            assert!(report.contains("animation is not inventoried"));
        }
        expected.push(row("Total observed", count, bytes, pixels));
        assert_eq!(total_rows(&report), expected);
        assert!(report.contains("Status: complete."));
        assert!(report.contains(&format!("0 error(s), {warnings} warning(s)")));
        assert!(!report.contains("secret-"));
        let reversed: Vec<_> = ["--totals"]
            .into_iter()
            .chain(flags.iter().rev().copied())
            .chain(["mixed"])
            .collect();
        assert_eq!(f.report(&reversed, 1), report);
    }
}

#[test]
fn empty_and_incomplete_scans_keep_zero_formats_and_no_final_verdict() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    let empty = f.report(
        &["empty", "--totals", "--jpeg", "--webp", "--require-assets"],
        1,
    );
    assert_eq!(
        total_rows(&empty),
        [
            row("  PNG", 0, 0, 0),
            row("  JPEG", 0, 0, 0),
            row("  WebP", 0, 0, 0),
            row("Total observed", 0, 0, 0),
        ]
    );
    assert!(empty.contains("Status: complete."));
    assert!(empty.contains("0 error(s), 1 warning(s)"));
    assert!(!empty.contains("ASSET_INVENTORY_EMPTY"));

    f.put("partial/a.png", PNG);
    f.put("partial/z-child/hidden.png", PNG);
    let partial = f.report(
        &[
            "partial",
            "--totals",
            "--jpeg",
            "--webp",
            "--max-entries",
            "2",
            "--max-total-file-bytes",
            "1",
            "--max-total-image-pixels",
            "1",
            "--max-assets",
            "1",
            "--require-format",
            "webp",
        ],
        2,
    );
    assert!(partial.contains("Status: incomplete (observed subset only; not exhaustive)."));
    let bytes = PNG.len() as u128;
    assert_eq!(
        total_rows(&partial),
        [
            row("  PNG", 1, bytes, 256),
            row("  JPEG", 0, 0, 0),
            row("  WebP", 0, 0, 0),
            row("Total observed", 1, bytes, 256),
        ]
    );
    assert!(partial.contains("1 error(s), 0 warning(s)"));
    assert!(!partial.contains("hidden.png") && !partial.contains("a.png"));
}

#[test]
fn large_observed_pixel_sum_and_compact_output_keep_inputs_unchanged() {
    let f = Fixture::new();
    let big = png_header(2_147_483_647, 2_147_483_647);
    let small = png_header(32, 16);
    for n in 0..1000 {
        f.put(&format!("large/tile-{n:04}.png"), &small);
    }
    for n in 0..5 {
        f.put(&format!("large/large-{n}.png"), &big);
    }
    let sample = f.0.join("large/large-0.png");
    let stamp = fs::metadata(&sample).unwrap().modified().unwrap();
    let value = 5 * (2_147_483_647_u128 * 2_147_483_647_u128) + 1000 * 32 * 16;
    assert!(value > u128::from(u64::MAX));
    let bytes = (1000 * small.len() + 5 * big.len()) as u128;
    let json = f.report(&["large", "--json"], 1);
    let report = f.report(&["large", "--totals"], 1);
    assert_eq!(
        total_rows(&report),
        [
            row("  PNG", 1005, bytes, value),
            row("Total observed", 1005, bytes, value)
        ]
    );
    assert!(report.contains("0 error(s), 5 warning(s)"));
    assert!(!report.contains("tile-") && !report.contains("large-0"));
    assert!(report.len() * 50 < json.len());
    assert_eq!(fs::read(&sample).unwrap(), big);
    assert_eq!(fs::metadata(&sample).unwrap().modified().unwrap(), stamp);
    assert_eq!(fs::read_dir(f.0.join("large")).unwrap().count(), 1005);
}

#[test]
fn option_conflicts_and_fatal_roots_preserve_terminal_conventions() {
    let f = Fixture::new();
    f.put("file.png", PNG);
    for root in ["missing", "file.png"] {
        let text = f.run(&[root], 2);
        let totals = f.run(&[root, "--totals"], 2);
        assert!(text.stdout.is_empty() && !text.stderr.is_empty());
        assert_eq!(text.stdout, totals.stdout);
        assert_eq!(text.stderr, totals.stderr);
    }
    for other in ["--json", "--html", "--summary", "--dimensions"] {
        let forward = f.run(&["missing", "--totals", other], 2);
        let reverse = f.run(&["missing", other, "--totals"], 2);
        assert!(forward.stdout.is_empty() && reverse.stdout.is_empty());
        assert_eq!(forward.stderr, reverse.stderr);
        assert!(String::from_utf8(forward.stderr)
            .unwrap()
            .contains("Choose only one of --totals, --dimensions, --summary, --json or --html."));
    }
    let duplicate = f.run(&["missing", "--totals", "--totals"], 2);
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option."));
    for policy in [
        &["--min-assets", "0"][..],
        &["--min-assets", "1", "--require-assets"][..],
        &["--max-assets", "2", "--max-entries", "1"][..],
        &["--require-format", "webp"][..],
    ] {
        let old: Vec<_> = ["missing"]
            .into_iter()
            .chain(policy.iter().copied())
            .collect();
        let new: Vec<_> = old.iter().copied().chain(["--totals"]).collect();
        let text = f.run(&old, 2);
        let totals = f.run(&new, 2);
        assert!(text.stdout.is_empty() && totals.stdout.is_empty());
        assert_eq!(text.stderr, totals.stderr);
    }
    f.put("--totals/sample.png", PNG);
    assert!(!f
        .report(&["--", "--totals"], 0)
        .contains("inventory totals"));
    let totals = f.report(&["--totals", "--", "--totals"], 0);
    assert_eq!(
        total_rows(&totals),
        [
            row("  PNG", 1, PNG.len() as u128, 256),
            row("Total observed", 1, PNG.len() as u128, 256)
        ]
    );
}
