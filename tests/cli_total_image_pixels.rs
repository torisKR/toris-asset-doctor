//! Actual CLI tests for optional complete-inventory encoded image pixel budget.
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
const LOSSY: &[u8] = include_bytes!("fixtures/webp/simple-lossy.webp");
const ALIGNED: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-total-image-pixels-{}-{}",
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
fn jpeg_header(width: u16, height: u16) -> Vec<u8> {
    let mut data = vec![0xff, 0xd8, 0xff, 0xc0, 0, 11, 8];
    data.extend(height.to_be_bytes());
    data.extend(width.to_be_bytes());
    data.extend([1, 1, 0x11, 0]);
    data
}

const TOTAL: &str = "ASSET_TOTAL_IMAGE_PIXELS_LARGE";
const FLAG: &str = "--max-total-image-pixels";
const INCOMPLETE_HINT: &str = " The total encoded-pixel finding also requires a completed scan.";

fn without_observed_summary(html: &str, total: u128, maximum: u64, complete: bool) -> String {
    let (label, result) = if !complete {
        (
            "subtotal",
            "Observed subset only — scan incomplete; no final total-budget result.",
        )
    } else if total > u128::from(maximum) {
        ("total", "Above the configured maximum for this rule.")
    } else if total == u128::from(maximum) {
        (
            "total",
            "At the configured maximum (equality allowed for this rule).",
        )
    } else {
        ("total", "Below the configured maximum for this rule.")
    };
    let paragraph = format!(
        r#"<p class="hint" id="total-image-pixels-summary"><strong>Observed encoded-pixel {label}:</strong> <code class="number observed-total-image-pixels">{total}</code>. <strong>Configured maximum:</strong> <code class="number configured-total-image-pixels">{maximum}</code>. {result} Sum of encoded width × height for each successfully inventoried selected path, not decoded or GPU memory.</p>"#
    );
    assert_eq!(
        html.matches(r#"id="total-image-pixels-summary""#).count(),
        1
    );
    assert_eq!(html.matches(&paragraph).count(), 1, "{html}");
    html.replacen(&paragraph, "", 1)
}

#[test]
fn total_counts_selected_encoded_areas_per_path_and_equality_passes() {
    let f = Fixture::new();
    // Equal areas, different dimensions and file formats; an exact copy is
    // still a separate metadata path. Pruned and non-image paths contribute zero.
    let png = png_header(32, 16);
    let jpeg = jpeg_header(64, 8);
    let files = [
        ("assets/first.png", png.as_slice()),
        ("assets/copy.PNG", png.as_slice()),
        ("assets/photo.JPG", jpeg.as_slice()),
        ("assets/sprite.WEBP", ALIGNED),
    ];
    for (name, data) in files {
        f.put(name, data);
    }
    f.put("assets/build/ignored.png", &png_header(32, 16));
    f.put("assets/notes.webp.txt", ALIGNED);
    let stamps: Vec<_> = files
        .iter()
        .map(|(path, _)| fs::metadata(f.0.join(path)).unwrap().modified().unwrap())
        .collect();
    for (scope, label, total) in [
        (&[][..], "PNG", 1024_u64),
        (&["--jpeg"][..], "PNG/JPEG", 1536),
        (&["--webp"][..], "PNG/WebP", 1536),
        (&["--jpeg", "--webp"][..], "PNG/JPEG/WebP", 2048),
    ] {
        for fmt in [&[][..], &["--json"][..], &["--html"][..]] {
            let base: Vec<_> = ["assets"]
                .into_iter()
                .chain(scope.iter().copied())
                .chain(fmt.iter().copied())
                .collect();
            let normal = f.report(&base, 0);
            for budget in [total, total + 1] {
                let value = budget.to_string();
                let args: Vec<_> = base.iter().copied().chain([FLAG, &value]).collect();
                let chosen = f.report(&args, 0);
                if fmt == ["--html"] {
                    assert!(!normal.contains(r#"id="total-image-pixels-summary""#));
                    policy_settings::assert_only_setting_added(
                        &normal,
                        &without_observed_summary(&chosen, u128::from(total), budget, true),
                        FLAG,
                        &value,
                    );
                } else {
                    assert_eq!(chosen, normal);
                }
            }
            let lower = (total - 1).to_string();
            let args: Vec<_> = base.iter().copied().chain([FLAG, &lower]).collect();
            let output = f.report(&args, 1);
            assert!(output.contains(&format!("Inventoried {label} dimensions total {total} encoded pixels, above the project budget of {lower} encoded pixels.")));
            if fmt == ["--html"] {
                let _ = without_observed_summary(&output, u128::from(total), total - 1, true);
                assert_eq!(
                    output
                        .matches(
                            r#"<code class="issue-code">ASSET_TOTAL_IMAGE_PIXELS_LARGE</code>"#
                        )
                        .count(),
                    1
                );
                assert_eq!(output.matches(r#"<dt><code>ASSET_TOTAL_IMAGE_PIXELS_LARGE</code></dt><dd class="number finding-code-count">1</dd>"#).count(), 1);
                assert_eq!(output.matches(TOTAL).count(), 2);
            } else {
                assert_eq!(output.matches(TOTAL).count(), 1);
            }
            if fmt == ["--json"] {
                assert!(output.contains(r#""code":"ASSET_TOTAL_IMAGE_PIXELS_LARGE","path":"""#));
                assert!(output.contains(r#""complete":true"#));
            } else {
                assert!(output.contains("(scan root)"));
            }
        }
    }
    for ((path, data), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), data);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
#[cfg(unix)]
fn separate_hard_link_paths_count_as_separate_observed_metadata() {
    let f = Fixture::new();
    f.put("assets/tile.png", &png_header(32, 16));
    fs::hard_link(f.0.join("assets/tile.png"), f.0.join("assets/copy.png")).unwrap();
    let equality = f.report(&["assets", FLAG, "1024", "--json"], 0);
    assert_eq!(equality.matches(r#""width":32,"height":16"#).count(), 2);
    let below = f.report(&["assets", FLAG, "1023", "--json"], 1);
    assert_eq!(below.matches(TOTAL).count(), 1);
    assert!(below.contains("1024 encoded pixels"));
}

#[test]
fn exclusion_and_incomplete_precedence_match_existing_aggregate_rules() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("pruned/build/gem.png", &png_header(32, 16));
    f.put("bad/a.png", b"ordinary text");
    f.put("bad/b.jpg", b"ordinary text");
    f.put("bad/c.webp", ANIMATED);
    f.put("mixed/a.png", &png_header(32, 16));
    f.put("mixed/b.webp", ANIMATED);
    f.put("partial/a.webp", ALIGNED);
    f.put("partial/z-child/b.webp", LOSSY);
    for (root, extra, code, empty) in [
        ("empty", &[][..], 1, true),
        ("pruned", &[][..], 1, true),
        ("bad", &[][..], 1, true),
        ("mixed", &[][..], 1, false),
        ("partial", &["--max-entries", "2"][..], 2, false),
        ("partial", &["--max-entries", "1"][..], 2, false),
        ("missing", &[][..], 2, false),
    ] {
        let args: Vec<_> = [root, "--json", "--jpeg", "--webp", "--require-assets"]
            .into_iter()
            .chain(extra.iter().copied())
            .collect();
        let prior = f.report(&args, code);
        assert_eq!(prior.contains("ASSET_INVENTORY_EMPTY"), empty);
        let chosen: Vec<_> = args
            .into_iter()
            .chain([FLAG, if root == "mixed" { "512" } else { "1" }])
            .collect();
        let actual = f.report(&chosen, code);
        assert_eq!(prior, actual);
        assert!(!actual.contains(TOTAL));
    }
    let mixed = f.report(&["mixed", "--webp", "--json", FLAG, "511"], 1);
    assert!(mixed.contains("WEBP_HEADER_UNSUPPORTED") && mixed.contains(TOTAL));
    let empty = f.report(&["empty", FLAG, "1", "--json"], 0);
    assert!(!empty.contains(TOTAL));

    // A known retained record is already over the requested total, but no
    // whole-inventory finding is emitted. Only the selected setting and its
    // incomplete-specific disclosure may change otherwise identical HTML.
    let args = [
        "partial",
        "--webp",
        "--max-entries",
        "2",
        "--require-assets",
        "--html",
    ];
    let previous = f.report(&args, 2);
    assert!(!previous.contains(INCOMPLETE_HINT));
    let chosen: Vec<_> = args.into_iter().chain([FLAG, "0001"]).collect();
    let html = f.report(&chosen, 2);
    assert_eq!(html.matches(INCOMPLETE_HINT).count(), 1);
    assert!(!html.contains(TOTAL));
    policy_settings::assert_only_setting_added(
        &previous,
        &without_observed_summary(&html, 512, 1, false).replacen(INCOMPLETE_HINT, "", 1),
        FLAG,
        "1",
    );
}

#[test]
fn total_is_independent_of_prior_aggregate_and_per_record_rules() {
    let f = Fixture::new();
    f.put("mixed/a.png", &png_header(8, 64));
    f.put("mixed/b.jpg", &jpeg_header(9, 48));
    f.put("mixed/c.webp", LOSSY);
    let report = f.report(
        &[
            "mixed",
            "--webp",
            "--jpeg",
            "--min-edge-pixels",
            "16",
            "--max-edge-pixels",
            "32",
            "--max-file-bytes",
            "1",
            "--max-image-pixels",
            "1",
            "--max-total-file-bytes",
            "1",
            FLAG,
            "1",
            "--dimension-multiple",
            "16x8",
            "--aspect-ratio",
            "1:1",
            "--exact-dimensions",
            "64x32",
            "--require-assets",
            "--json",
        ],
        1,
    );
    for format in ["PNG", "JPEG", "WEBP"] {
        for suffix in [
            "DIMENSION_SMALL",
            "FILE_LARGE",
            "PIXEL_COUNT_LARGE",
            "DIMENSION_MISALIGNED",
            "ASPECT_RATIO_MISMATCH",
            "DIMENSION_MISMATCH",
        ] {
            assert_eq!(report.matches(&format!("{format}_{suffix}")).count(), 1);
        }
    }
    assert_eq!(report.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(), 1);
    assert_eq!(report.matches(TOTAL).count(), 1);
    assert!(report.contains("1061 encoded pixels")); // 512 + 432 + 117
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
    assert_eq!(
        report,
        f.report(
            &[
                "--max-edge-pixels",
                "32",
                "--aspect-ratio",
                "1:1",
                "--exact-dimensions",
                "64x32",
                "--max-total-file-bytes",
                "1",
                FLAG,
                "1",
                "--min-edge-pixels",
                "16",
                "--require-assets",
                "--dimension-multiple",
                "16x8",
                "--jpeg",
                "--webp",
                "--max-image-pixels",
                "1",
                "--max-file-bytes",
                "1",
                "--json",
                "mixed",
            ],
            1
        )
    );
    let bad = f.run(
        &[
            "missing",
            "--min-edge-pixels",
            "33",
            FLAG,
            "1",
            "--max-edge-pixels",
            "32",
            "--json",
        ],
        2,
    );
    assert!(bad.stdout.is_empty());
    assert!(String::from_utf8(bad.stderr)
        .unwrap()
        .contains("cannot exceed the effective --max-edge-pixels"));
}

#[test]
fn exact_total_above_u64_uses_only_tiny_header_metadata() {
    let f = Fixture::new();
    let header = png_header(2147483647, 2147483647);
    for index in 0..4 {
        f.put(&format!("near/{index}.png"), &header);
    }
    let args = [
        "near",
        "--max-edge-pixels",
        "4294967295",
        "--json",
        FLAG,
        "18446744056529682436",
    ];
    assert!(!f.report(&args, 0).contains(TOTAL));
    let below = f.report(
        &[
            "near",
            "--max-edge-pixels",
            "4294967295",
            "--json",
            FLAG,
            "18446744056529682435",
        ],
        1,
    );
    assert!(below.contains("18446744056529682436 encoded pixels"));
    f.put("near/4.png", &header);
    let over = f.report(
        &[
            "near",
            "--max-edge-pixels",
            "4294967295",
            "--json",
            FLAG,
            "18446744073709551615",
        ],
        1,
    );
    assert_eq!(over.matches(TOTAL).count(), 1);
    assert!(over.contains("23058430070662103045 encoded pixels"));
    assert!(over.contains("18446744073709551615 encoded pixels"));
}

#[test]
fn invalid_and_repeated_u64_values_fail_before_scan_and_literal_root_is_preserved() {
    let f = Fixture::new();
    for value in [
        "",
        "0",
        "-1",
        "+1",
        "1.5",
        "1e3",
        "1_000",
        "1,000",
        "1px",
        " 1",
        "1 ",
        "１",
        "18446744073709551616",
        "--json",
    ] {
        let out = f.run(&["missing", "--json", FLAG, value], 2);
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("--max-total-image-pixels needs an integer from 1 to 18446744073709551615."));
    }
    let absent = f.run(&["missing", "--json", FLAG], 2);
    assert!(absent.stdout.is_empty());
    assert!(String::from_utf8(absent.stderr)
        .unwrap()
        .contains("needs an integer"));
    let twice = f.run(&["missing", "--json", FLAG, "1", FLAG, "2"], 2);
    assert!(twice.stdout.is_empty());
    assert!(String::from_utf8(twice.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--max-total-image-pixels/tile.png", &png_header(32, 16));
    let normal = f.report(&["--json", "--", FLAG], 0);
    assert_eq!(normal, f.report(&[FLAG, "000512", "--json", "--", FLAG], 0));
}
