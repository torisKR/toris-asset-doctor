//! Actual CLI tests for optional minimum encoded image side budgets.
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
                "asset-doctor-min-edge-{}-{}",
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

#[test]
fn minimum_applies_once_per_selected_image_and_equality_passes() {
    let f = Fixture::new();
    let cases = [
        ("equal", 16, 16, false),
        ("wide", 32, 16, false),
        ("tall", 16, 32, false),
        ("narrow", 15, 32, true),
        ("short", 32, 15, true),
        ("tiny", 15, 15, true),
    ];
    for (name, w, h, _) in cases {
        f.put(&format!("sizes/{name}.png"), &png_header(w, h));
        f.put(
            &format!("sizes/{name}.jpg"),
            &jpeg_header(w as u16, h as u16),
        );
    }
    for scope in [&[][..], &["--jpeg"][..]] {
        for fmt in [&[][..], &["--json"][..], &["--html"][..]] {
            let args: Vec<_> = ["sizes"]
                .into_iter()
                .chain(scope.iter().copied())
                .chain(fmt.iter().copied())
                .collect();
            let prior = f.report(&args, 0);
            assert!(!prior.contains("DIMENSION_SMALL"));
            let one: Vec<_> = args
                .iter()
                .copied()
                .chain(["--min-edge-pixels", "1"])
                .collect();
            let one = f.report(&one, 0);
            if fmt == ["--html"] {
                policy_settings::assert_only_setting_added(&prior, &one, "--min-edge-pixels", "1");
            } else {
                assert_eq!(prior, one);
            }
        }
        let args: Vec<_> = ["sizes", "--json", "--min-edge-pixels", "16"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let report = f.report(&args, 1);
        assert_eq!(
            report.matches("DIMENSION_SMALL").count(),
            if scope.is_empty() { 3 } else { 6 }
        );
        assert!(!report.contains("DIMENSION_LARGE"));
        for (name, w, h, small) in cases {
            for (label, ext, selected) in [("PNG", "png", true), ("JPEG", "jpg", !scope.is_empty())]
            {
                assert_eq!(
                    report.contains(&format!(
                        r#""code":"{label}_DIMENSION_SMALL","path":"{name}.{ext}""#
                    )),
                    selected && small
                );
            }
            if small {
                assert!(report.contains(&format!(
                    "{w} x {h} px. Review encoded sides under 16 px for your project."
                )));
            }
        }
    }
    let text = f.report(&["sizes", "--min-edge-pixels", "16"], 1);
    assert!(text.contains("warning [PNG_DIMENSION_SMALL] narrow.png:"));
    let html = f.report(&["sizes", "--min-edge-pixels", "16", "--html"], 1);
    assert_eq!(
        html.matches(r#"<code class="issue-code">PNG_DIMENSION_SMALL</code>"#)
            .count(),
        3
    );
    assert_eq!(html.matches(r#"<div class="finding-code-row"><dt><code>PNG_DIMENSION_SMALL</code></dt><dd class="number finding-code-count">3</dd></div>"#).count(),1);
}

#[test]
fn lower_and_upper_ranges_are_inclusive_and_reversed_ranges_fail_before_scan() {
    let f = Fixture::new();
    f.put("range/a.png", &png_header(8, 64));
    f.put("range/b.png", &png_header(16, 32));
    let report = f.report(
        &[
            "range",
            "--min-edge-pixels",
            "16",
            "--max-edge-pixels",
            "32",
            "--json",
        ],
        1,
    );
    assert!(report.contains(r#""code":"PNG_DIMENSION_SMALL","path":"a.png""#));
    assert!(report.contains(r#""code":"PNG_DIMENSION_LARGE","path":"a.png""#));
    assert!(!report.contains(r#""code":"PNG_DIMENSION_SMALL","path":"b.png""#));
    assert!(!report.contains(r#""code":"PNG_DIMENSION_LARGE","path":"b.png""#));
    f.put("equal/icon.png", &png_header(16, 16));
    assert_eq!(
        f.report(&["equal", "--json"], 0),
        f.report(
            &[
                "equal",
                "--min-edge-pixels",
                "16",
                "--max-edge-pixels",
                "16",
                "--json"
            ],
            0
        )
    );
    for args in [
        &[
            "missing",
            "--min-edge-pixels",
            "33",
            "--max-edge-pixels",
            "32",
            "--json",
        ][..],
        &[
            "missing",
            "--max-edge-pixels",
            "32",
            "--min-edge-pixels",
            "33",
            "--json",
        ][..],
        &["missing", "--min-edge-pixels", "4097", "--json"][..],
    ] {
        let out = f.run(args, 2);
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("cannot exceed the effective --max-edge-pixels"));
    }
    let allowed = f.report(
        &[
            "equal",
            "--min-edge-pixels",
            "4097",
            "--max-edge-pixels",
            "8192",
            "--json",
        ],
        1,
    );
    assert!(allowed.contains("PNG_DIMENSION_SMALL") && !allowed.contains("PNG_DIMENSION_LARGE"));
    let maximum = f.report(
        &[
            "equal",
            "--min-edge-pixels",
            "4294967295",
            "--max-edge-pixels",
            "4294967295",
            "--json",
        ],
        1,
    );
    assert!(maximum.contains("encoded sides under 4294967295 px"));
}

#[test]
fn selected_webp_and_jpeg_records_retain_schema_and_encoded_dimensions() {
    let f = Fixture::new();
    let files = [
        ("a.WEBP", LOSSY, true),
        ("b.webp", LOSSLESS, true),
        ("c.webp", ALPHA, true),
        ("d.webp", METADATA, true),
        ("e.webp", ALIGNED, false),
    ];
    for (name, data, _) in files {
        f.put(&format!("mixed/{name}"), data);
    }
    f.put("mixed/gem.png", &png_header(16, 32));
    f.put("mixed/photo.JPG", &jpeg_header(32, 12));
    let stamps: Vec<_> = files
        .iter()
        .map(|(name, _, _)| {
            fs::metadata(f.0.join("mixed").join(name))
                .unwrap()
                .modified()
                .unwrap()
        })
        .collect();
    for scope in [&[][..], &["--jpeg"][..]] {
        let args: Vec<_> = ["mixed", "--webp", "--min-edge-pixels", "16", "--json"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let report = f.report(&args, 1);
        assert!(report.contains(r#""schema_version":4"#));
        assert!(report.contains(if scope.is_empty() {
            r#""selected_formats":["png","webp"]"#
        } else {
            r#""selected_formats":["png","jpeg","webp"]"#
        }));
        assert_eq!(report.matches("WEBP_DIMENSION_SMALL").count(), 4);
        assert_eq!(
            report.matches("JPEG_DIMENSION_SMALL").count(),
            usize::from(!scope.is_empty())
        );
        assert!(!report.contains("PNG_DIMENSION_SMALL"));
        for (name, _, small) in files {
            assert_eq!(
                report.contains(&format!(r#""code":"WEBP_DIMENSION_SMALL","path":"{name}""#)),
                small
            );
        }
    }
    for ((name, data, _), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join("mixed").join(name);
        assert_eq!(fs::read(&path).unwrap(), data);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
    // An unselected WebP never contributes to an old-schema JPEG-only scan.
    let jpeg = f.report(&["mixed", "--jpeg", "--min-edge-pixels", "16", "--json"], 1);
    assert!(jpeg.contains(r#""schema_version":3"#));
    assert!(jpeg.contains("JPEG_DIMENSION_SMALL") && !jpeg.contains("WEBP_DIMENSION_SMALL"));
}

#[test]
fn minimum_composes_with_other_policies_and_keeps_incomplete_precedence() {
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
            "--dimension-multiple",
            "16x8",
            "--aspect-ratio",
            "1:1",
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
        ] {
            assert_eq!(report.matches(&format!("{format}_{suffix}")).count(), 1);
        }
    }
    for format in ["PNG", "JPEG"] {
        assert_eq!(
            report.matches(&format!("{format}_DIMENSION_LARGE")).count(),
            1
        );
    }
    assert!(!report.contains("WEBP_DIMENSION_LARGE"));
    assert_eq!(report.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(), 1);
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
    let reordered = f.report(
        &[
            "--max-edge-pixels",
            "32",
            "--aspect-ratio",
            "1:1",
            "--max-total-file-bytes",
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
        1,
    );
    assert_eq!(report, reordered);
    f.put("bad/x.png", b"not an image");
    f.put("bad/y.webp", ANIMATED);
    let bad = f.report(
        &[
            "bad",
            "--webp",
            "--min-edge-pixels",
            "16",
            "--require-assets",
            "--json",
        ],
        1,
    );
    assert!(
        bad.contains("PNG_HEADER_INVALID")
            && bad.contains("WEBP_HEADER_UNSUPPORTED")
            && bad.contains("ASSET_INVENTORY_EMPTY")
    );
    assert!(!bad.contains("DIMENSION_SMALL"));
    f.put("partial/a.webp", LOSSY);
    f.put("partial/z-child/b.webp", ALIGNED);
    let partial = f.report(
        &[
            "partial",
            "--webp",
            "--max-entries",
            "2",
            "--min-edge-pixels",
            "16",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
            "--json",
        ],
        2,
    );
    assert!(
        partial.contains(r#""complete":false"#)
            && partial.contains(r#""code":"WEBP_DIMENSION_SMALL","path":"a.webp""#)
    );
    assert!(
        !partial.contains("ASSET_INVENTORY_EMPTY")
            && !partial.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["empty", "--json"], 0),
        f.report(&["empty", "--min-edge-pixels", "16", "--json"], 0)
    );
}

#[test]
fn positive_decimal_u32_repeat_and_literal_root_rules() {
    let f = Fixture::new();
    for value in [
        "",
        "0",
        "-1",
        "+1",
        "1.5",
        "1e3",
        "1,000",
        "1_000",
        "16px",
        " 16",
        "16 ",
        "１６",
        "4294967296",
        "18446744073709551616",
        "--json",
    ] {
        let out = f.run(&["missing", "--json", "--min-edge-pixels", value], 2);
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("--min-edge-pixels needs an integer from 1 to 4294967295."));
    }
    let absent = f.run(&["missing", "--json", "--min-edge-pixels"], 2);
    assert!(absent.stdout.is_empty());
    assert!(String::from_utf8(absent.stderr)
        .unwrap()
        .contains("needs an integer"));
    let duplicate = f.run(
        &[
            "missing",
            "--json",
            "--min-edge-pixels",
            "1",
            "--min-edge-pixels",
            "2",
        ],
        2,
    );
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--min-edge-pixels/icon.png", &png_header(16, 16));
    let normal = f.report(&["--json", "--", "--min-edge-pixels"], 0);
    assert_eq!(
        normal,
        f.report(
            &[
                "--min-edge-pixels",
                "0016",
                "--json",
                "--",
                "--min-edge-pixels"
            ],
            0
        )
    );
}
