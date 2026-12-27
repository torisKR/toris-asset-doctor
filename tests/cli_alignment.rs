//! Actual CLI checks for opt-in project-specific encoded dimension alignment.
use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
    sync::atomic::{AtomicUsize, Ordering},
};

static NEXT: AtomicUsize = AtomicUsize::new(0);
const BIN: &str = env!("CARGO_BIN_EXE_toris-asset-doctor");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-alignment-{}-{}",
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
        let out = Command::new(BIN)
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
        out
    }
    fn report(&self, args: &[&str], code: i32) -> String {
        let out = self.run(args, code);
        assert!(out.stderr.is_empty(), "{args:?}: {:?}", out.stderr);
        String::from_utf8(out.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

// Metadata-only fixtures: the scanner does not validate or decode image pixels.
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
fn rectangular_alignment_warns_once_per_selected_asset_only_when_enabled() {
    let f = Fixture::new();
    let fixtures = [
        ("equal", 16, 8),
        ("non-power-of-two", 48, 24),
        ("aligned", 64, 32),
        ("bad-width", 65, 32),
        ("bad-height", 64, 33),
        ("bad-both", 17, 9),
        ("smaller-than-cell", 8, 8),
    ];
    for (name, w, h) in fixtures {
        f.put(&format!("assets/{name}.png"), &png_header(w, h));
        f.put(
            &format!("assets/{name}.jpg"),
            &jpeg_header(w as u16, h as u16),
        );
    }
    for (scope, version, count) in [(&[][..], 1, 4), (&["--jpeg"][..], 3, 8)] {
        let mut args = vec!["scan", "assets", "--json"];
        args.extend_from_slice(scope);
        let normal = f.report(&args, 0);
        assert!(normal.contains(r#""issues":[]"#));
        args.extend(["--dimension-multiple", "16x8"]);
        let json = f.report(&args, 1);
        assert!(json.contains(&format!(r#""schema_version":{version}"#)));
        assert!(json.contains(r#""complete":true"#));
        assert_eq!(json.matches(r#""severity":"warning""#).count(), count);
        for (ext, label) in [("png", "PNG"), ("jpg", "JPEG")] {
            let include = ext == "png" || version == 3;
            for name in ["bad-width", "bad-height", "bad-both", "smaller-than-cell"] {
                assert_eq!(
                    json.contains(&format!(
                        r#""code":"{label}_DIMENSION_MISALIGNED","path":"{name}.{ext}""#
                    )),
                    include,
                    "{json}"
                );
            }
            for name in ["equal", "non-power-of-two", "aligned"] {
                assert!(!json.contains(&format!(
                    r#""code":"{label}_DIMENSION_MISALIGNED","path":"{name}.{ext}""#
                )));
            }
        }
        for rem in [
            "width remainder 1 px, height remainder 0 px",
            "width remainder 0 px, height remainder 1 px",
            "width remainder 1 px, height remainder 1 px",
            "width remainder 8 px, height remainder 0 px",
        ] {
            assert!(json.contains(rem), "{json}");
        }
        assert!(json.contains("Review alignment to 16 x 8 px"));
    }
    let text = f.report(&["assets", "--dimension-multiple", "16x8"], 1);
    assert!(text.contains("warning [PNG_DIMENSION_MISALIGNED] bad-width.png:"));
    assert!(!text.contains("JPEG_DIMENSION_MISALIGNED"));
    let html = f.report(
        &["assets", "--jpeg", "--dimension-multiple", "16x8", "--html"],
        1,
    );
    assert!(html.contains("FINDINGS · review required (exit 1)"));
    // The additive code summary repeats each distinct code once. Preserve
    // the exact detail count and verify the independently displayed totals.
    for code in ["PNG_DIMENSION_MISALIGNED", "JPEG_DIMENSION_MISALIGNED"] {
        assert_eq!(
            html.matches(&format!(r#"<code class="issue-code">{code}</code>"#))
                .count(),
            4
        );
        assert_eq!(
            html.matches(&format!(
                r#"<dt><code>{code}</code></dt><dd class="number finding-code-count">4</dd>"#
            ))
            .count(),
            1
        );
    }
    assert_eq!(html.matches("DIMENSION_MISALIGNED").count(), 10);
    assert!(html.contains("width remainder 1 px, height remainder 1 px"));
    for (name, w, h) in fixtures {
        assert_eq!(
            fs::read(f.0.join(format!("assets/{name}.png"))).unwrap(),
            png_header(w, h)
        );
        assert_eq!(
            fs::read(f.0.join(format!("assets/{name}.jpg"))).unwrap(),
            jpeg_header(w as u16, h as u16)
        );
    }
}

#[test]
fn encoded_jpeg_orientation_does_not_change_rectangular_rule_and_files_stay_unchanged() {
    let f = Fixture::new();
    let first = include_bytes!("fixtures/jpeg/orientation-1.jpg");
    let sixth = include_bytes!("fixtures/jpeg/orientation-6.jpg");
    f.put("assets/first.jpg", first);
    f.put("assets/sixth.jpg", sixth);
    let stamp = fs::metadata(f.0.join("assets/sixth.jpg"))
        .unwrap()
        .modified()
        .unwrap();
    // Both real JPEGs are encoded as 1200 × 800; EXIF orientation 6 could
    // display 800 × 1200, which does not satisfy the same rectangular rule.
    let pass = f.report(
        &[
            "assets",
            "--jpeg",
            "--json",
            "--dimension-multiple",
            "48x25",
        ],
        0,
    );
    assert!(pass.contains(r#""issues":[]"#));
    assert_eq!(pass.matches(r#""width":1200,"height":800"#).count(), 2);
    let fail = f.report(
        &[
            "assets",
            "--jpeg",
            "--json",
            "--dimension-multiple",
            "25x48",
        ],
        1,
    );
    assert_eq!(fail.matches("JPEG_DIMENSION_MISALIGNED").count(), 2);
    assert_eq!(
        fail.matches("width remainder 0 px, height remainder 32 px")
            .count(),
        2
    );
    assert_eq!(fs::read(f.0.join("assets/first.jpg")).unwrap(), first);
    assert_eq!(fs::read(f.0.join("assets/sixth.jpg")).unwrap(), sixth);
    assert_eq!(
        fs::metadata(f.0.join("assets/sixth.jpg"))
            .unwrap()
            .modified()
            .unwrap(),
        stamp
    );
}

#[test]
fn maximum_exact_and_one_axis_boundaries_do_not_overflow() {
    let f = Fixture::new();
    f.put(
        "assets/maximum.png",
        &png_header(2_147_483_647, 2_147_483_647),
    );
    let args = [
        "assets",
        "--json",
        "--max-edge-pixels",
        "4294967295",
        "--dimension-multiple",
    ];
    let mut call = args.to_vec();
    call.push("2147483647x2147483647");
    assert!(f.report(&call, 0).contains(r#""issues":[]"#));
    call.pop();
    call.push("4294967295x4294967295");
    let too_large = f.report(&call, 1);
    assert_eq!(too_large.matches("PNG_DIMENSION_MISALIGNED").count(), 1);
    assert!(too_large.contains("width remainder 2147483647 px, height remainder 2147483647 px"));
    call.pop();
    call.push("1x1");
    assert!(f.report(&call, 0).contains(r#""issues":[]"#));
}

#[test]
fn alignment_keeps_other_policy_findings_and_incomplete_precedence() {
    let f = Fixture::new();
    f.put("assets/not-padded.png", &png_header(65, 33));
    f.put("assets/invalid.png", b"not an image");
    let all = f.report(
        &[
            "assets",
            "--json",
            "--dimension-multiple",
            "16x8",
            "--max-edge-pixels",
            "64",
            "--max-file-bytes",
            "32",
            "--max-image-pixels",
            "1024",
        ],
        1,
    );
    assert_eq!(all.matches(r#""severity":"warning""#).count(), 5);
    for code in [
        "PNG_DIMENSION_MISALIGNED",
        "PNG_DIMENSION_LARGE",
        "PNG_FILE_LARGE",
        "PNG_PIXEL_COUNT_LARGE",
        "PNG_HEADER_INVALID",
    ] {
        assert_eq!(all.matches(code).count(), 1);
    }
    assert!(all.contains(r#""code":"PNG_HEADER_INVALID","path":"invalid.png""#));
    assert!(!all.contains(r#""code":"PNG_DIMENSION_MISALIGNED","path":"invalid.png""#));
    f.put("partial/a.png", &png_header(65, 33));
    f.put("partial/z-child/b.png", &png_header(64, 32));
    let incomplete = f.report(
        &[
            "partial",
            "--max-entries",
            "2",
            "--dimension-multiple",
            "16x8",
            "--json",
        ],
        2,
    );
    assert!(incomplete.contains(r#""complete":false"#));
    assert!(incomplete.contains("SCAN_ENTRY_LIMIT"));
    assert!(incomplete.contains(r#""code":"PNG_DIMENSION_MISALIGNED","path":"a.png""#));
    fs::create_dir(f.0.join("empty")).unwrap();
    assert!(f
        .report(&["empty", "--dimension-multiple", "16x8", "--json"], 0)
        .contains(r#""assets":[],"issues":[]"#));
}

#[test]
fn invalid_pairs_are_rejected_before_scan_and_literal_option_path_is_not_an_option() {
    let f = Fixture::new();
    for invalid in [
        "",
        "16",
        "16X8",
        "x8",
        "16x",
        "16xx8",
        "16x8x4",
        "0x8",
        "16x0",
        "-16x8",
        "16x+8",
        "+16x8",
        "1.5x8",
        "16x1e2",
        "16pxx8",
        "16x8px",
        "16 x8",
        "16x 8",
        " 16x8",
        "16x8 ",
        "１６x８",
        "16×8",
        "4294967296x1",
        "1x4294967296",
        "18446744073709551616x1",
        "--json",
    ] {
        let out = f.run(&["missing", "--json", "--dimension-multiple", invalid], 2);
        assert!(out.stdout.is_empty(), "{invalid:?}");
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("--dimension-multiple needs WIDTHxHEIGHT"));
    }
    let missing = f.run(&["missing", "--json", "--dimension-multiple"], 2);
    assert!(missing.stdout.is_empty());
    assert!(String::from_utf8(missing.stderr)
        .unwrap()
        .contains("needs WIDTHxHEIGHT"));
    let dup = f.run(
        &[
            "missing",
            "--json",
            "--dimension-multiple",
            "1x1",
            "--dimension-multiple",
            "2x2",
        ],
        2,
    );
    assert!(dup.stdout.is_empty());
    assert!(String::from_utf8(dup.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--dimension-multiple/tile.png", &png_header(48, 24));
    let literal = f.report(&["--json", "--", "--dimension-multiple"], 0);
    assert_eq!(
        literal,
        f.report(
            &[
                "--dimension-multiple",
                "0016x0008",
                "--json",
                "--",
                "--dimension-multiple"
            ],
            0
        )
    );
}

#[test]
fn requirement_alignment_and_size_budgets_are_independent_in_all_scan_states() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("broken/a.png", b"not an image");
    f.put("jpeg-only/tile.jpg", &jpeg_header(65, 33));
    f.put("assets/tile.png", &png_header(65, 33));
    f.put("partial/a.png", &png_header(65, 33));
    f.put("partial/z-child/b.png", &png_header(64, 32));
    let common = [
        "--require-assets",
        "--dimension-multiple",
        "16x8",
        "--max-edge-pixels",
        "64",
        "--max-file-bytes",
        "1",
        "--max-image-pixels",
        "1024",
        "--json",
    ];
    for (root, tail, code, empty, misaligned) in [
        ("empty", &[][..], 1, true, false),
        ("broken", &[][..], 1, true, false),
        ("jpeg-only", &[][..], 1, true, false),
        ("jpeg-only", &["--jpeg"][..], 1, false, true),
        ("assets", &[][..], 1, false, true),
        ("partial", &["--max-entries", "2"][..], 2, false, true),
        ("missing", &[][..], 2, false, false),
    ] {
        let args: Vec<&str> = [root]
            .into_iter()
            .chain(common)
            .chain(tail.iter().copied())
            .collect();
        let report = f.report(&args, code);
        assert_eq!(report.contains("ASSET_INVENTORY_EMPTY"), empty, "{report}");
        assert_eq!(
            report.contains("DIMENSION_MISALIGNED"),
            misaligned,
            "{report}"
        );
        for suffix in ["DIMENSION_LARGE", "FILE_LARGE", "PIXEL_COUNT_LARGE"] {
            assert_eq!(report.contains(suffix), misaligned, "{report}");
        }
        let reversed = [root]
            .into_iter()
            .chain(tail.iter().copied())
            .chain([
                "--dimension-multiple",
                "16x8",
                "--max-image-pixels",
                "1024",
                "--require-assets",
                "--max-file-bytes",
                "1",
                "--max-edge-pixels",
                "64",
                "--json",
            ])
            .collect::<Vec<_>>();
        assert_eq!(f.report(&reversed, code), report);
    }
    for tail in [
        &["--require-assets"][..],
        &["--dimension-multiple", "32x32"][..],
    ] {
        let args: Vec<_> = ["missing"]
            .into_iter()
            .chain(common)
            .chain(tail.iter().copied())
            .collect();
        let invalid = f.run(&args, 2);
        assert!(invalid.stdout.is_empty());
        assert!(String::from_utf8(invalid.stderr)
            .unwrap()
            .contains("Duplicate option"));
    }
}
