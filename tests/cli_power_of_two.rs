//! Actual CLI checks of the opt-in power-of-two encoded texture policy.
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
const WEBP_POT: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const WEBP_NPOT: &[u8] = include_bytes!("fixtures/webp/simple-lossy.webp");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");
const FLAG: &str = "--power-of-two";
const SUFFIX: &str = "DIMENSION_NOT_POWER_OF_TWO";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-power-of-two-{}-{}",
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

// Header-only examples, consistent with the scanner's documented scope.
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
fn selected_formats_and_rectangles_produce_one_finding_per_nonmatching_path() {
    let f = Fixture::new();
    let cases = [
        ("one", 1, 1, false),
        ("rectangle", 16, 32, false),
        ("width", 15, 32, true),
        ("height", 16, 33, true),
        ("both", 15, 33, true),
    ];
    for (name, w, h, _) in cases {
        f.put(&format!("catalog/{name}.png"), &png_header(w, h));
        f.put(
            &format!("catalog/{name}.jpg"),
            &jpeg_header(w as u16, h as u16),
        );
    }
    f.put("catalog/pot.WEBP", WEBP_POT);
    f.put("catalog/npot.webp", WEBP_NPOT);
    for (scope, jpeg, webp, schema) in [
        (&[][..], false, false, 1),
        (&["--jpeg"][..], true, false, 3),
        (&["--webp"][..], false, true, 4),
        (&["--jpeg", "--webp"][..], true, true, 4),
    ] {
        let args: Vec<_> = ["catalog", "--json"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let chosen: Vec<_> = args.iter().copied().chain([FLAG]).collect();
        let before = f.report(&args, 0);
        let after = f.report(&chosen, 1);
        assert!(after.contains(&format!(r#""schema_version":{schema}"#)));
        // Policy does not change the existing asset-inventory bytes.
        assert_eq!(
            before.split_once(r#"],"issues":["#).unwrap().0,
            after.split_once(r#"],"issues":["#).unwrap().0
        );
        assert_eq!(
            after.matches(SUFFIX).count(),
            3 + 3 * usize::from(jpeg) + usize::from(webp)
        );
        for (name, _, _, mismatch) in cases {
            for (ext, label, selected) in [("png", "PNG", true), ("jpg", "JPEG", jpeg)] {
                assert_eq!(
                    after.contains(&format!(
                        r#""code":"{label}_{SUFFIX}","path":"{name}.{ext}""#
                    )),
                    selected && mismatch
                );
            }
        }
        assert_eq!(
            after.contains(&format!(r#""code":"WEBP_{SUFFIX}","path":"npot.webp""#)),
            webp
        );
        assert!(!after.contains(&format!(r#""code":"WEBP_{SUFFIX}","path":"pot.WEBP""#)));
        assert!(!before.contains(SUFFIX));
    }
    let text = f.report(&["catalog", FLAG, "--jpeg", "--webp"], 1);
    assert!(
        text.contains("warning [WEBP_DIMENSION_NOT_POWER_OF_TWO] npot.webp: WebP has 13 x 9 px")
    );
    let compact = f.report(&["catalog", FLAG, "--jpeg", "--webp", "--summary"], 1);
    assert!(compact.contains("JPEG_DIMENSION_NOT_POWER_OF_TWO: 3\n"));
    assert!(compact.contains("PNG_DIMENSION_NOT_POWER_OF_TWO: 3\n"));
    assert!(compact.contains("WEBP_DIMENSION_NOT_POWER_OF_TWO: 1\n"));
    assert!(!compact.contains("npot.webp"));
    let html = f.report(&["catalog", FLAG, "--jpeg", "--webp", "--html"], 1);
    assert_eq!(
        html.matches(r#"<code class="issue-code">PNG_DIMENSION_NOT_POWER_OF_TWO</code>"#)
            .count(),
        3
    );
    assert!(html.contains(r#"<dt><code>WEBP_DIMENSION_NOT_POWER_OF_TWO</code></dt><dd class="number finding-code-count">1</dd>"#));
    assert!(html.contains(
        r#"<code>--power-of-two</code></th><td class="metadata-value"><code>Enabled</code>"#
    ));
}

#[test]
fn passing_policy_preserves_existing_text_json_summary_and_html_except_configuration() {
    let f = Fixture::new();
    f.put("clean/texture.png", &png_header(16, 32));
    f.put("clean/texture.jpg", &jpeg_header(16, 32));
    f.put("clean/texture.webp", WEBP_POT);
    for scope in [
        &[][..],
        &["--jpeg"][..],
        &["--webp"][..],
        &["--jpeg", "--webp"][..],
    ] {
        for format in [
            &[][..],
            &["--json"][..],
            &["--summary"][..],
            &["--html"][..],
        ] {
            for other in [
                &[][..],
                &["--max-edge-pixels", "64", "--min-edge-pixels", "16"][..],
            ] {
                let args: Vec<_> = ["clean"]
                    .into_iter()
                    .chain(scope.iter().copied())
                    .chain(format.iter().copied())
                    .chain(other.iter().copied())
                    .collect();
                let chosen: Vec<_> = args.iter().copied().chain([FLAG]).collect();
                let before = f.report(&args, 0);
                let after = f.report(&chosen, 0);
                if format == ["--html"] {
                    policy_settings::assert_only_setting_added(&before, &after, FLAG, "Enabled");
                } else {
                    assert_eq!(before, after);
                }
            }
        }
    }
}

#[test]
fn powers_of_two_and_prior_policies_are_independent_with_boundary_values() {
    let f = Fixture::new();
    f.put("large/pot.png", &png_header(1 << 30, 1));
    f.put("large/npot.png", &png_header((1 << 31) - 1, 1));
    f.put("large/pot.jpg", &jpeg_header(1 << 15, 1));
    f.put("large/npot.jpg", &jpeg_header(u16::MAX, 1));
    let json = f.report(
        &[
            "large",
            FLAG,
            "--jpeg",
            "--max-edge-pixels",
            "4294967295",
            "--json",
        ],
        1,
    );
    assert_eq!(json.matches(SUFFIX).count(), 2);
    assert!(!json.contains("DIMENSION_LARGE"));
    assert!(json.contains("2147483647 x 1 px") && json.contains("65535 x 1 px"));
    f.put("grid/wide.png", &png_header(96, 64));
    let args = [
        "grid",
        FLAG,
        "--dimension-multiple",
        "16x16",
        "--aspect-ratio",
        "3:2",
        "--exact-dimensions",
        "96x64",
        "--json",
    ];
    let json = f.report(&args, 1);
    assert_eq!(json.matches(SUFFIX).count(), 1);
    assert!(!json.contains("MISALIGNED") && !json.contains("MISMATCH"));
    let reordered = f.report(
        &[
            "--json",
            "--exact-dimensions",
            "96x64",
            "--aspect-ratio",
            "3:2",
            FLAG,
            "--dimension-multiple",
            "16x16",
            "grid",
        ],
        1,
    );
    assert_eq!(json, reordered);
    f.put("grid/pot.png", &png_header(32, 16));
    let json = f.report(
        &[
            "grid",
            FLAG,
            "--max-edge-pixels",
            "16",
            "--dimension-multiple",
            "16x16",
            "--json",
        ],
        1,
    );
    assert_eq!(json.matches(SUFFIX).count(), 1);
    assert_eq!(json.matches("PNG_DIMENSION_LARGE").count(), 2);
}

#[test]
fn incomplete_invalid_empty_and_missing_scans_keep_original_verdicts() {
    let f = Fixture::new();
    f.put("bad/ordinary.png", b"not a png");
    f.put("bad/animated.webp", ANIMATED);
    let bad = f.report(&["bad", "--webp", FLAG, "--require-assets", "--json"], 1);
    assert!(
        bad.contains("PNG_HEADER_INVALID")
            && bad.contains("WEBP_HEADER_UNSUPPORTED")
            && bad.contains("ASSET_INVENTORY_EMPTY")
    );
    assert!(!bad.contains(SUFFIX));
    f.put("partial/a.png", &png_header(15, 32));
    f.put("partial/z-child/b.png", &png_header(16, 32));
    let args = [
        "partial",
        FLAG,
        "--max-entries",
        "2",
        "--max-total-image-pixels",
        "1",
        "--max-total-file-bytes",
        "1",
        "--require-assets",
        "--json",
    ];
    let partial = f.report(&args, 2);
    assert!(
        partial.contains(r#""complete":false"#)
            && partial.contains(r#""code":"PNG_DIMENSION_NOT_POWER_OF_TWO","path":"a.png""#)
    );
    assert!(
        !partial.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
            && !partial.contains("ASSET_TOTAL_FILE_BYTES_LARGE")
            && !partial.contains("ASSET_INVENTORY_EMPTY")
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["empty", FLAG, "--json"], 0),
        f.report(&["empty", "--json"], 0)
    );
    assert_eq!(
        f.report(&["empty", FLAG, "--require-assets", "--json"], 1),
        f.report(&["empty", "--require-assets", "--json"], 1)
    );
    assert_eq!(
        f.report(&["missing", FLAG, "--json"], 2),
        f.report(&["missing", "--json"], 2)
    );
}

#[test]
fn flag_is_value_free_duplicate_rejected_and_literal_root_preserved() {
    let f = Fixture::new();
    let bad = f.run(&["missing", FLAG, FLAG, "--json"], 2);
    assert!(
        bad.stdout.is_empty()
            && String::from_utf8(bad.stderr)
                .unwrap()
                .contains("Duplicate option")
    );
    let bad = f.run(&["missing", "--power-of-two=true", "--json"], 2);
    assert!(
        bad.stdout.is_empty()
            && String::from_utf8(bad.stderr)
                .unwrap()
                .contains("Unknown option")
    );
    let bad = f.run(&[FLAG, "true", "missing", "--json"], 2);
    assert!(
        bad.stdout.is_empty()
            && String::from_utf8(bad.stderr)
                .unwrap()
                .contains("Choose one root folder")
    );
    let bad = f.run(
        &[
            "missing",
            FLAG,
            "--max-edge-pixels",
            "32",
            "--min-edge-pixels",
            "33",
            "--json",
        ],
        2,
    );
    assert!(
        bad.stdout.is_empty()
            && String::from_utf8(bad.stderr)
                .unwrap()
                .contains("cannot exceed the effective --max-edge-pixels")
    );
    f.put("--power-of-two/a.png", &png_header(31, 32));
    let literal = f.report(&["--json", "--", FLAG], 0);
    assert!(!literal.contains(SUFFIX));
    let chosen = f.report(&[FLAG, "--json", "--", FLAG], 1);
    assert!(chosen.contains(SUFFIX));
}
