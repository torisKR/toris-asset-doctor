//! Actual CLI tests for optional exact encoded image dimensions.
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
                "asset-doctor-exact-dimensions-{}-{}",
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
fn exact_size_is_ordered_and_distinct_from_ratio_or_alignment() {
    let f = Fixture::new();
    let cases = [
        ("equal", 32, 16, false),
        ("width", 31, 16, true),
        ("height", 32, 17, true),
        ("scaled", 64, 32, true),
        ("swapped", 16, 32, true),
    ];
    for (name, w, h, _) in cases {
        f.put(&format!("sizes/{name}.png"), &png_header(w, h));
        f.put(
            &format!("sizes/{name}.jpg"),
            &jpeg_header(w as u16, h as u16),
        );
    }
    for scope in [&[][..], &["--jpeg"][..]] {
        let args: Vec<_> = ["sizes", "--exact-dimensions", "32x16", "--json"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let report = f.report(&args, 1);
        assert_eq!(
            report.matches("DIMENSION_MISMATCH").count(),
            if scope.is_empty() { 4 } else { 8 }
        );
        for (name, w, h, mismatch) in cases {
            for (label, ext, selected) in [("PNG", "png", true), ("JPEG", "jpg", !scope.is_empty())]
            {
                assert_eq!(
                    report.contains(&format!(
                        r#""code":"{label}_DIMENSION_MISMATCH","path":"{name}.{ext}""#
                    )),
                    selected && mismatch,
                );
            }
            if mismatch {
                assert!(report.contains(&format!("{w} x {h} px encoded dimensions, which do not match the requested 32 x 16 px size.")));
            }
        }
        assert!(!report.contains("ASPECT_RATIO_MISMATCH"));
        assert!(!report.contains("DIMENSION_MISALIGNED"));
    }
    let text = f.report(&["sizes", "--exact-dimensions", "32x16"], 1);
    assert!(text.contains("warning [PNG_DIMENSION_MISMATCH] scaled.png:"));
    let html = f.report(&["sizes", "--exact-dimensions", "32x16", "--html"], 1);
    assert_eq!(
        html.matches(r#"<code class="issue-code">PNG_DIMENSION_MISMATCH</code>"#)
            .count(),
        4
    );
    assert_eq!(html.matches(r#"<div class="finding-code-row"><dt><code>PNG_DIMENSION_MISMATCH</code></dt><dd class="number finding-code-count">4</dd></div>"#).count(), 1);

    f.put("scaled/large.png", &png_header(64, 32));
    let report = f.report(
        &[
            "scaled",
            "--aspect-ratio",
            "2:1",
            "--dimension-multiple",
            "32x16",
            "--exact-dimensions",
            "32x16",
            "--json",
        ],
        1,
    );
    assert!(report.contains("PNG_DIMENSION_MISMATCH"));
    assert!(!report.contains("ASPECT_RATIO_MISMATCH") && !report.contains("DIMENSION_MISALIGNED"));

    // With no observed mismatch, opt-in reports are identical to the old command.
    f.put("one/tile.png", &png_header(32, 16));
    f.put("one/tile.jpg", &jpeg_header(32, 16));
    f.put("one/tile.webp", ALIGNED);
    for scope in [
        &[][..],
        &["--jpeg"][..],
        &["--webp"][..],
        &["--jpeg", "--webp"][..],
    ] {
        for fmt in [&[][..], &["--json"][..], &["--html"][..]] {
            let args: Vec<_> = ["one"]
                .into_iter()
                .chain(scope.iter().copied())
                .chain(fmt.iter().copied())
                .collect();
            let chosen: Vec<_> = args
                .iter()
                .copied()
                .chain(["--exact-dimensions", "32x16"])
                .collect();
            let prior = f.report(&args, 0);
            let chosen = f.report(&chosen, 0);
            if fmt == ["--html"] {
                policy_settings::assert_only_setting_added(
                    &prior,
                    &chosen,
                    "--exact-dimensions",
                    "32x16",
                );
            } else {
                assert_eq!(prior, chosen);
            }
        }
    }
}

#[test]
fn exact_policy_inventories_only_selected_formats_and_preserves_assets() {
    let f = Fixture::new();
    let files = [
        ("a.WEBP", LOSSY, true),
        ("b.webp", LOSSLESS, true),
        ("c.webp", ALPHA, true),
        ("d.webp", METADATA, true),
        ("e.webp", ALIGNED, false),
        ("f.webp.txt", ALIGNED, false),
    ];
    for (name, data, _) in files {
        f.put(&format!("mixed/{name}"), data);
    }
    f.put("mixed/tile.png", &png_header(32, 16));
    f.put("mixed/rotated.JPG", &jpeg_header(16, 32));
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
        let args: Vec<_> = ["mixed", "--webp", "--exact-dimensions", "32x16", "--json"]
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
        assert_eq!(report.matches("WEBP_DIMENSION_MISMATCH").count(), 4);
        assert_eq!(
            report.matches("JPEG_DIMENSION_MISMATCH").count(),
            usize::from(!scope.is_empty())
        );
        assert!(!report.contains("PNG_DIMENSION_MISMATCH"));
        for (name, _, mismatch) in files {
            assert_eq!(
                report.contains(&format!(
                    r#""code":"WEBP_DIMENSION_MISMATCH","path":"{name}""#
                )),
                mismatch
            );
        }
    }
    let jpeg = f.report(
        &["mixed", "--jpeg", "--exact-dimensions", "32x16", "--json"],
        1,
    );
    assert!(jpeg.contains(r#""schema_version":3"#));
    assert!(jpeg.contains("JPEG_DIMENSION_MISMATCH") && !jpeg.contains("WEBP_DIMENSION_MISMATCH"));
    let png = f.report(&["mixed", "--exact-dimensions", "32x16", "--json"], 0);
    assert!(png.contains(r#""schema_version":1"#) && !png.contains("DIMENSION_MISMATCH"));
    for ((name, data, _), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join("mixed").join(name);
        assert_eq!(fs::read(&path).unwrap(), data);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn exact_targets_and_prior_policies_remain_independent_and_order_invariant() {
    let f = Fixture::new();
    f.put("mixed/a.png", &png_header(8, 64));
    f.put("mixed/b.jpg", &jpeg_header(9, 48));
    f.put("mixed/c.webp", LOSSY);
    let report = f.report(
        &[
            "mixed",
            "--webp",
            "--jpeg",
            "--exact-dimensions",
            "64x32",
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
            "DIMENSION_MISMATCH",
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

    // Exact size may pass while the selected independent thresholds fail.
    f.put("target/tile.png", &png_header(64, 32));
    let target = f.report(
        &[
            "target",
            "--exact-dimensions",
            "64x32",
            "--max-edge-pixels",
            "32",
            "--aspect-ratio",
            "1:1",
            "--dimension-multiple",
            "3x3",
            "--json",
        ],
        1,
    );
    assert!(!target.contains("DIMENSION_MISMATCH"));
    assert_eq!(target.matches("PNG_DIMENSION_LARGE").count(), 1);
    assert_eq!(target.matches("PNG_ASPECT_RATIO_MISMATCH").count(), 1);
    assert_eq!(target.matches("PNG_DIMENSION_MISALIGNED").count(), 1);

    // Prior reversed minimum/maximum range remains invalid regardless of exact size.
    let bad = f.run(
        &[
            "missing",
            "--min-edge-pixels",
            "33",
            "--exact-dimensions",
            "32x32",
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
fn exact_size_never_turns_invalid_or_incomplete_data_into_a_metadata_finding() {
    let f = Fixture::new();
    f.put("bad/x.png", b"ordinary text");
    f.put("bad/y.webp", ANIMATED);
    let bad = f.report(
        &[
            "bad",
            "--webp",
            "--exact-dimensions",
            "32x16",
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
    assert!(!bad.contains("DIMENSION_MISMATCH"));
    f.put("partial/a.webp", LOSSY);
    f.put("partial/z-child/b.webp", ALIGNED);
    let partial = f.report(
        &[
            "partial",
            "--webp",
            "--max-entries",
            "2",
            "--exact-dimensions",
            "32x16",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
            "--json",
        ],
        2,
    );
    assert!(
        partial.contains(r#""complete":false"#)
            && partial.contains(r#""code":"WEBP_DIMENSION_MISMATCH","path":"a.webp""#)
    );
    assert!(
        !partial.contains("ASSET_INVENTORY_EMPTY")
            && !partial.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["empty", "--json"], 0),
        f.report(&["empty", "--exact-dimensions", "32x16", "--json"], 0)
    );
    assert_eq!(
        f.report(&["missing", "--webp", "--json"], 2),
        f.report(
            &["missing", "--webp", "--exact-dimensions", "32x16", "--json"],
            2
        )
    );
}

#[test]
fn strict_positive_pairs_accept_u32_boundary_and_literal_root_paths() {
    let f = Fixture::new();
    for value in [
        "",
        "32",
        "32:16",
        "32X16",
        "32×16",
        "３２x１６",
        "0x16",
        "32x0",
        "x16",
        "32x",
        "32xx16",
        "32x16x1",
        "-32x16",
        "32x+16",
        "+32x16",
        "3.2x16",
        "32x1.6",
        "32x1e2",
        "32pxx16",
        "32x16px",
        "32 x16",
        "32x 16",
        " 32x16",
        "32x16 ",
        "4294967296x1",
        "1x4294967296",
        "18446744073709551616x1",
        "--json",
    ] {
        let out = f.run(&["missing", "--json", "--exact-dimensions", value], 2);
        assert!(out.stdout.is_empty(), "{value:?}");
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("--exact-dimensions needs WIDTHxHEIGHT"));
    }
    let absent = f.run(&["missing", "--json", "--exact-dimensions"], 2);
    assert!(absent.stdout.is_empty());
    assert!(String::from_utf8(absent.stderr)
        .unwrap()
        .contains("needs WIDTHxHEIGHT"));
    let duplicate = f.run(
        &[
            "missing",
            "--json",
            "--exact-dimensions",
            "1x1",
            "--exact-dimensions",
            "2x3",
        ],
        2,
    );
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option"));

    f.put("--exact-dimensions/tile.png", &png_header(32, 16));
    let normal = f.report(&["--json", "--", "--exact-dimensions"], 0);
    assert_eq!(
        normal,
        f.report(
            &[
                "--exact-dimensions",
                "0032x0016",
                "--json",
                "--",
                "--exact-dimensions"
            ],
            0
        )
    );

    f.put("max/large.png", &png_header(2147483647, 2147483646));
    let normal = f.report(&["max", "--max-edge-pixels", "4294967295", "--json"], 0);
    assert_eq!(
        normal,
        f.report(
            &[
                "max",
                "--max-edge-pixels",
                "4294967295",
                "--exact-dimensions",
                "2147483647x2147483646",
                "--json"
            ],
            0
        )
    );
    let maximum = f.report(
        &[
            "max",
            "--max-edge-pixels",
            "4294967295",
            "--exact-dimensions",
            "4294967295x4294967295",
            "--json",
        ],
        1,
    );
    assert_eq!(maximum.matches("PNG_DIMENSION_MISMATCH").count(), 1);
    assert!(maximum.contains("requested 4294967295 x 4294967295 px size"));
}
