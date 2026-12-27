//! Actual CLI tests for optional exact encoded image aspect-ratio advice.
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
                "asset-doctor-ratio-{}-{}",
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

// Ordinary metadata-only envelopes: the product is not a pixel decoder.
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
fn ratio_is_exact_independent_of_divisibility_scale_and_term_reduction() {
    let f = Fixture::new();
    let cases = [
        ("base", 16, 9, true),
        ("double", 32, 18, true),
        ("wide", 32, 9, false),
        ("tall", 16, 18, false),
        ("portrait", 9, 16, false),
        ("square", 16, 16, false),
        ("large", 1280, 720, true),
    ];
    for (name, w, h, _) in cases {
        f.put(&format!("ratio/{name}.png"), &png_header(w, h));
        f.put(
            &format!("ratio/{name}.jpg"),
            &jpeg_header(w as u16, h as u16),
        );
    }
    for scope in [&[][..], &["--jpeg"][..]] {
        let mut args = vec!["ratio", "--json"];
        args.extend_from_slice(scope);
        let prior = f.report(&args, 0);
        assert!(!prior.contains("ASPECT_RATIO_MISMATCH"));
        args.extend(["--aspect-ratio", "32:18"]);
        let report = f.report(&args, 1);
        assert_eq!(
            report.matches("ASPECT_RATIO_MISMATCH").count(),
            if scope.is_empty() { 4 } else { 8 }
        );
        for (name, w, h, matching) in cases {
            for (label, ext, selected) in [("PNG", "png", true), ("JPEG", "jpg", !scope.is_empty())]
            {
                let issue =
                    format!(r#""code":"{label}_ASPECT_RATIO_MISMATCH","path":"{name}.{ext}""#);
                assert_eq!(report.contains(&issue), selected && !matching);
            }
            if !matching {
                assert!(report.contains(&format!("{w} x {h} px encoded dimensions, which do not match the requested 32:18 aspect ratio.")));
            }
        }
        args.extend(["--dimension-multiple", "16x9"]);
        let combined = f.report(&args, 1);
        assert!(combined.contains(r#""code":"PNG_ASPECT_RATIO_MISMATCH","path":"wide.png""#));
        assert!(!combined.contains(r#""code":"PNG_DIMENSION_MISALIGNED","path":"wide.png""#));
        assert!(combined.contains(r#""code":"PNG_ASPECT_RATIO_MISMATCH","path":"tall.png""#));
        assert!(!combined.contains(r#""code":"PNG_DIMENSION_MISALIGNED","path":"tall.png""#));
    }
    let other = f.report(
        &[
            "ratio",
            "--aspect-ratio",
            "16:9",
            "--dimension-multiple",
            "32x18",
            "--json",
        ],
        1,
    );
    assert!(!other.contains(r#""code":"PNG_ASPECT_RATIO_MISMATCH","path":"base.png""#));
    assert!(other.contains(r#""code":"PNG_DIMENSION_MISALIGNED","path":"base.png""#));
    let text = f.report(&["ratio", "--aspect-ratio", "16:9"], 1);
    assert!(text.contains("warning [PNG_ASPECT_RATIO_MISMATCH] wide.png:"));
    let html = f.report(&["ratio", "--aspect-ratio", "16:9", "--html"], 1);
    assert!(html.contains("FINDINGS · review required (exit 1)"));
    assert_eq!(
        html.matches(r#"<code class="issue-code">PNG_ASPECT_RATIO_MISMATCH</code>"#)
            .count(),
        4
    );
    assert_eq!(html.matches(r#"<div class="finding-code-row"><dt><code>PNG_ASPECT_RATIO_MISMATCH</code></dt><dd class="number finding-code-count">4</dd></div>"#).count(), 1);
}

#[test]
fn selected_static_webp_metadata_uses_same_ratio_rule_without_schema_changes() {
    let f = Fixture::new();
    let files = [
        ("a.WEBP", LOSSY, false),
        ("b.webp", LOSSLESS, false),
        ("c.webp", ALPHA, true),
        ("d.webp", METADATA, false),
        ("e.webp", ALIGNED, true),
    ];
    for (name, data, _) in files {
        f.put(&format!("mixed/{name}"), data);
    }
    f.put("mixed/gem.png", &png_header(4, 2));
    f.put("mixed/photo.jpg", &jpeg_header(3, 2));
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
        let mut args = vec!["mixed", "--json", "--webp"];
        args.extend_from_slice(scope);
        let normal = f.report(&args, 0);
        assert!(normal.contains(r#""schema_version":4"#));
        args.extend(["--aspect-ratio", "2:1"]);
        let ratio = f.report(&args, 1);
        assert!(ratio.contains(r#""schema_version":4"#));
        assert!(ratio.contains(if scope.is_empty() {
            r#""selected_formats":["png","webp"]"#
        } else {
            r#""selected_formats":["png","jpeg","webp"]"#
        }));
        assert_eq!(ratio.matches("WEBP_ASPECT_RATIO_MISMATCH").count(), 3);
        assert_eq!(
            ratio.matches("JPEG_ASPECT_RATIO_MISMATCH").count(),
            usize::from(!scope.is_empty())
        );
        assert!(!ratio.contains("PNG_ASPECT_RATIO_MISMATCH"));
        for (name, _, matching) in files {
            assert_eq!(
                ratio.contains(&format!(
                    r#""code":"WEBP_ASPECT_RATIO_MISMATCH","path":"{name}""#
                )),
                !matching
            );
        }
    }
    for ((name, data, _), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join("mixed").join(name);
        assert_eq!(fs::read(&path).unwrap(), data);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn u32_ratio_terms_and_large_dimensions_match_without_rounding() {
    let f = Fixture::new();
    f.put("max/huge.png", &png_header(2147483647, 2147483646));
    let original = f.report(&["max", "--max-edge-pixels", "4294967295", "--json"], 0);
    for ratio in ["2147483647:2147483646", "4294967294:4294967292"] {
        assert_eq!(
            original,
            f.report(
                &[
                    "max",
                    "--max-edge-pixels",
                    "4294967295",
                    "--aspect-ratio",
                    ratio,
                    "--json"
                ],
                0
            )
        );
    }
    let near = f.report(
        &[
            "max",
            "--max-edge-pixels",
            "4294967295",
            "--aspect-ratio",
            "4294967295:4294967293",
            "--json",
        ],
        1,
    );
    assert_eq!(near.matches("PNG_ASPECT_RATIO_MISMATCH").count(), 1);
    f.put("square/icon.png", &png_header(64, 64));
    assert_eq!(
        f.report(&["square", "--json"], 0),
        f.report(
            &[
                "square",
                "--aspect-ratio",
                "4294967295:4294967295",
                "--json"
            ],
            0
        )
    );
}

#[test]
fn ratio_composes_with_every_budget_and_keeps_incomplete_precedence() {
    let f = Fixture::new();
    f.put("mixed/a.png", &png_header(17, 9));
    f.put("mixed/b.jpg", &jpeg_header(15, 9));
    f.put("mixed/c.webp", LOSSY);
    let args = [
        "mixed",
        "--webp",
        "--jpeg",
        "--require-assets",
        "--max-edge-pixels",
        "1",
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
        "--json",
    ];
    let report = f.report(&args, 1);
    for format in ["PNG", "JPEG", "WEBP"] {
        for suffix in [
            "DIMENSION_LARGE",
            "FILE_LARGE",
            "PIXEL_COUNT_LARGE",
            "DIMENSION_MISALIGNED",
            "ASPECT_RATIO_MISMATCH",
        ] {
            assert_eq!(report.matches(&format!("{format}_{suffix}")).count(), 1);
        }
    }
    assert_eq!(report.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(), 1);
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
    let reordered = f.report(
        &[
            "--aspect-ratio",
            "1:1",
            "--dimension-multiple",
            "16x8",
            "--max-image-pixels",
            "1",
            "--max-total-file-bytes",
            "1",
            "--require-assets",
            "--max-edge-pixels",
            "1",
            "--jpeg",
            "--max-file-bytes",
            "1",
            "--webp",
            "mixed",
            "--json",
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
            "--require-assets",
            "--aspect-ratio",
            "1:1",
            "--json",
        ],
        1,
    );
    assert!(
        bad.contains("PNG_HEADER_INVALID")
            && bad.contains("WEBP_HEADER_UNSUPPORTED")
            && bad.contains("ASSET_INVENTORY_EMPTY")
    );
    assert!(!bad.contains("ASPECT_RATIO_MISMATCH"));
    f.put("partial/a.png", &png_header(17, 9));
    f.put("partial/z-child/b.png", &png_header(16, 16));
    let partial = f.report(
        &[
            "partial",
            "--max-entries",
            "2",
            "--aspect-ratio",
            "1:1",
            "--require-assets",
            "--max-total-file-bytes",
            "1",
            "--json",
        ],
        2,
    );
    assert!(
        partial.contains(r#""complete":false"#)
            && partial.contains(r#""code":"PNG_ASPECT_RATIO_MISMATCH","path":"a.png""#)
    );
    assert!(
        !partial.contains("ASSET_INVENTORY_EMPTY")
            && !partial.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["empty", "--webp", "--json"], 0),
        f.report(&["empty", "--webp", "--aspect-ratio", "1:1", "--json"], 0)
    );
}

#[test]
fn strict_ratio_pairs_and_repeated_options_are_rejected_before_scan() {
    let f = Fixture::new();
    for value in [
        "",
        "16",
        "16x9",
        "16／9",
        "16：9",
        "１６:９",
        ":9",
        "16:",
        "16::9",
        "16:9:1",
        "0:9",
        "16:0",
        "-16:9",
        "16:+9",
        "+16:9",
        "1.6:9",
        "16:9.0",
        "16:9e1",
        "16px:9",
        "16:9px",
        "16 :9",
        "16: 9",
        " 16:9",
        "16:9 ",
        "4294967296:1",
        "1:4294967296",
        "18446744073709551616:1",
        "--json",
    ] {
        let bad = f.run(&["missing", "--json", "--aspect-ratio", value], 2);
        assert!(bad.stdout.is_empty(), "{value:?}");
        assert!(String::from_utf8(bad.stderr)
            .unwrap()
            .contains("--aspect-ratio needs WIDTH:HEIGHT"));
    }
    let absent = f.run(&["missing", "--json", "--aspect-ratio"], 2);
    assert!(absent.stdout.is_empty());
    assert!(String::from_utf8(absent.stderr)
        .unwrap()
        .contains("needs WIDTH:HEIGHT"));
    let duplicate = f.run(
        &[
            "missing",
            "--json",
            "--aspect-ratio",
            "1:1",
            "--aspect-ratio",
            "2:3",
        ],
        2,
    );
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--aspect-ratio/tile.png", &png_header(16, 9));
    let literal = f.report(&["--json", "--", "--aspect-ratio"], 0);
    assert_eq!(
        literal,
        f.report(
            &[
                "--aspect-ratio",
                "0016:0009",
                "--json",
                "--",
                "--aspect-ratio"
            ],
            0
        )
    );
}
