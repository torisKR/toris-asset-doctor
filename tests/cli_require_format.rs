//! Actual CLI checks for selected-format presence (not image decoding).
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
const PNG: &[u8] = include_bytes!("../examples/demo/clean/gem.png");
const JPEG: &[u8] = include_bytes!("fixtures/jpeg/orientation-6.jpg");
const WEBP: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const ANIMATED: &[u8] = include_bytes!("fixtures/webp/animated.webp");
const FLAG: &str = "--require-format";
const CODE: &str = "ASSET_REQUIRED_FORMAT_MISSING";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-required-format-{}-{}",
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

#[test]
fn selected_format_requirement_does_not_change_inventory_or_schema() {
    let f = Fixture::new();
    let files = [
        ("png", "png/UI.PNG", PNG),
        ("jpeg", "jpeg/photo.JpEg", JPEG),
        ("webp", "webp/atlas.WEBP", WEBP),
    ];
    for (_, path, bytes) in files {
        f.put(path, bytes);
    }
    f.put("all/UI.PNG", PNG);
    f.put("all/photo.JPG", JPEG);
    f.put("all/atlas.WebP", WEBP);
    fs::create_dir(f.0.join("empty")).unwrap();
    let stamps: Vec<_> = files
        .iter()
        .map(|(_, name, _)| fs::metadata(f.0.join(name)).unwrap().modified().unwrap())
        .collect();

    for (select, scope) in [
        (&[][..], "PNG"),
        (&["--jpeg"][..], "PNG/JPEG"),
        (&["--webp"][..], "PNG/WebP"),
        (&["--jpeg", "--webp"][..], "PNG/JPEG/WebP"),
    ] {
        for (required, label) in [("png", "PNG"), ("jpeg", "JPEG"), ("webp", "WebP")] {
            if required == "jpeg" && !select.contains(&"--jpeg")
                || required == "webp" && !select.contains(&"--webp")
            {
                continue;
            }
            for root in ["png", "jpeg", "webp", "all", "empty"] {
                let present = root == required || root == "all";
                let args: Vec<_> = [root, "--json"]
                    .into_iter()
                    .chain(select.iter().copied())
                    .collect();
                let prior = f.report(&args, 0);
                let chosen: Vec<_> = args.iter().copied().chain([FLAG, required]).collect();
                let after = f.report(&chosen, i32::from(!present));
                assert_eq!(
                    prior.split_once(r#"],"issues":["#).unwrap().0,
                    after.split_once(r#"],"issues":["#).unwrap().0
                );
                if present {
                    assert_eq!(after, prior);
                } else {
                    assert_eq!(after.matches(CODE).count(), 1);
                    assert!(after.contains(&format!(
                        r#""code":"{CODE}","path":"","message":"No {label} metadata records were read successfully in the completed {scope} inventory;"#
                    )));
                }
                // Selection may appear before or after the requirement.
                let reordered: Vec<_> = [root, FLAG, required, "--json"]
                    .into_iter()
                    .chain(select.iter().rev().copied())
                    .collect();
                assert_eq!(f.report(&reordered, i32::from(!present)), after);
            }
        }
    }
    for ((_, name, bytes), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(name);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn absence_is_counted_once_even_with_other_images_and_ignored_or_bad_headers() {
    let f = Fixture::new();
    f.put("need-png/other.JPG", JPEG);
    f.put("need-png/bad.PNG", b"ordinary text");
    f.put("need-png/build/pruned.png", PNG);
    f.put("need-jpeg/other.png", PNG);
    f.put("need-jpeg/bad.jpeg", b"ordinary text");
    f.put("need-webp/other.png", PNG);
    f.put("need-webp/animated.webp", ANIMATED);
    f.put("need-webp/bad.webp", b"ordinary text");
    for (root, format, prior_codes) in [
        ("need-png", "png", &["PNG_HEADER_INVALID"][..]),
        ("need-jpeg", "jpeg", &["JPEG_HEADER_INVALID"][..]),
        (
            "need-webp",
            "webp",
            &["WEBP_HEADER_INVALID", "WEBP_HEADER_UNSUPPORTED"][..],
        ),
    ] {
        let args = [root, "--jpeg", "--webp", FLAG, format];
        let json_args: Vec<_> = args.into_iter().chain(["--json"]).collect();
        let json = f.report(&json_args, 1);
        assert!(json.contains(r#""schema_version":4,"complete":true"#));
        assert_eq!(json.matches(r#""width":"#).count(), 1);
        assert_eq!(json.matches(CODE).count(), 1);
        assert_eq!(
            json.matches(r#""severity":"warning""#).count(),
            prior_codes.len() + 1
        );
        for code in prior_codes {
            assert_eq!(json.matches(code).count(), 1);
        }
        assert!(!json.contains("pruned.png"));
        let text = f.report(&args, 1);
        assert!(text.contains(&format!("warning [{CODE}] (scan root):")));
        let summary: Vec<_> = args.into_iter().chain(["--summary"]).collect();
        assert!(f.report(&summary, 1).contains(&format!("  {CODE}: 1\n")));
        let dims: Vec<_> = args.into_iter().chain(["--dimensions"]).collect();
        let compact = f.report(&dims, 1);
        assert!(compact.contains(&format!("0 error(s), {} warning(s)", prior_codes.len() + 1)));
        assert!(!compact.contains("bad.") && !compact.contains("animated.webp"));
        let html: Vec<_> = args.into_iter().chain(["--html"]).collect();
        let html = f.report(&html, 1);
        assert!(html.contains(&format!(
            r#"<code>--require-format</code></th><td class="metadata-value"><code>{format}</code>"#
        )));
        assert!(html.contains(&format!(r#"<code class="issue-code">{CODE}</code>"#)));
        assert!(html.contains(&format!(
            r#"<dt><code>{CODE}</code></dt><dd class="number finding-code-count">1</dd>"#
        )));
    }
}

#[test]
fn successful_presence_preserves_existing_findings_and_other_output_bytes() {
    let f = Fixture::new();
    f.put("mixed/a.png", PNG);
    f.put("mixed/b.jpg", JPEG);
    f.put("mixed/c.webp", WEBP);
    fs::create_dir(f.0.join("empty")).unwrap();
    for (format, select) in [
        ("png", &[][..]),
        ("jpeg", &["--jpeg"][..]),
        ("webp", &["--webp"][..]),
    ] {
        for extras in [
            &[][..],
            &["--max-edge-pixels", "1"][..],
            &["--max-assets", "1"][..],
        ] {
            for mode in [
                &[][..],
                &["--json"][..],
                &["--summary"][..],
                &["--dimensions"][..],
                &["--html"][..],
            ] {
                let args: Vec<_> = ["mixed"]
                    .into_iter()
                    .chain(select.iter().copied())
                    .chain(extras.iter().copied())
                    .chain(mode.iter().copied())
                    .collect();
                let code = i32::from(
                    extras.contains(&"--max-edge-pixels")
                        || (extras.contains(&"--max-assets") && format != "png"),
                );
                let prior = f.report(&args, code);
                let chosen: Vec<_> = args.iter().copied().chain([FLAG, format]).collect();
                let after = f.report(&chosen, code);
                if mode == ["--html"] {
                    policy_settings::assert_only_setting_added(&prior, &after, FLAG, format);
                } else {
                    assert_eq!(prior, after);
                }
                assert!(!after.contains(CODE));
            }
        }
    }
    let both = f.report(&["empty", "--require-assets", FLAG, "png", "--json"], 1);
    assert!(both.contains("ASSET_INVENTORY_EMPTY") && both.contains(CODE));
    assert_eq!(both.matches(r#""severity":"warning""#).count(), 2);

    // Counts concern all selected metadata records; a missing format is
    // independent of an inclusive expected range or other image budgets.
    let f2 = Fixture::new();
    f2.put("count/a.png", PNG);
    f2.put("count/b.png", PNG);
    let exact = f2.report(
        &[
            "count",
            "--jpeg",
            FLAG,
            "jpeg",
            "--min-assets",
            "2",
            "--max-assets",
            "2",
            "--json",
        ],
        1,
    );
    assert!(
        exact.contains(CODE)
            && !exact.contains("ASSET_INVENTORY_SMALL")
            && !exact.contains("ASSET_INVENTORY_LARGE")
    );
    let below = f2.report(
        &[
            "count",
            "--jpeg",
            FLAG,
            "jpeg",
            "--min-assets",
            "3",
            "--json",
        ],
        1,
    );
    assert!(below.contains(CODE) && below.contains("ASSET_INVENTORY_SMALL"));
    let above = f2.report(
        &[
            "count",
            "--webp",
            FLAG,
            "webp",
            "--max-assets",
            "1",
            "--json",
        ],
        1,
    );
    assert!(above.contains(CODE) && above.contains("ASSET_INVENTORY_LARGE"));
}

#[test]
fn incomplete_and_failed_scans_never_assert_the_required_format_is_absent() {
    let f = Fixture::new();
    f.put("partial/a.png", PNG);
    f.put("partial/z-child/b.jpg", JPEG);
    for mode in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--dimensions"][..],
    ] {
        let args: Vec<_> = [
            "partial",
            "--jpeg",
            "--max-entries",
            "2",
            "--max-image-pixels",
            "1",
            "--min-assets",
            "1",
            "--max-assets",
            "2",
        ]
        .into_iter()
        .chain(mode.iter().copied())
        .collect();
        let prior = f.report(&args, 2);
        let chosen: Vec<_> = args.iter().copied().chain([FLAG, "jpeg"]).collect();
        assert_eq!(f.report(&chosen, 2), prior);
        assert!(!prior.contains(CODE));
    }
    let html = f.report(
        &[
            "partial",
            "--jpeg",
            "--max-entries",
            "2",
            FLAG,
            "jpeg",
            "--html",
        ],
        2,
    );
    assert!(html.contains("The selected-format requirement also requires a completed scan."));
    assert!(html.contains(
        r#"<code>--require-format</code></th><td class="metadata-value"><code>jpeg</code>"#
    ));
    assert!(!html.contains(CODE));
    let prior = f.run(&["missing"], 2);
    for mode in [&[][..], &["--summary"][..], &["--dimensions"][..]] {
        let args: Vec<_> = ["missing", FLAG, "png"]
            .into_iter()
            .chain(mode.iter().copied())
            .collect();
        let result = f.run(&args, 2);
        assert_eq!(result.stdout, prior.stdout);
        assert_eq!(result.stderr, prior.stderr);
    }
    let failed = f.report(&["missing", "--webp", FLAG, "webp", "--json"], 2);
    assert!(failed.contains("SCAN_FAILED") && !failed.contains(CODE));
}

#[test]
fn strict_values_selection_order_duplicates_and_literal_paths_are_unambiguous() {
    let f = Fixture::new();
    for value in [
        "",
        "PNG",
        "jpg",
        "WebP",
        "jpeg ",
        " png",
        "png,jpeg",
        "png/webp",
        "--jpeg",
        "ＰＮＧ",
    ] {
        let out = f.run(&["nonexistent", FLAG, value], 2);
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("--require-format needs exactly one of png, jpeg or webp."));
    }
    let missing = f.run(&["nonexistent", FLAG], 2);
    assert!(missing.stdout.is_empty());
    assert!(String::from_utf8(missing.stderr)
        .unwrap()
        .contains("--require-format needs exactly one"));
    for (format, other) in [("jpeg", "--webp"), ("webp", "--jpeg")] {
        for args in [
            vec!["nonexistent", FLAG, format],
            vec!["nonexistent", other, FLAG, format],
        ] {
            let out = f.run(&args, 2);
            assert!(out.stdout.is_empty());
            assert!(String::from_utf8(out.stderr)
                .unwrap()
                .contains(&format!("--require-format {format} needs --{format}")));
        }
    }
    for second in ["png", "jpeg", "webp"] {
        let out = f.run(
            &["nonexistent", "--jpeg", "--webp", FLAG, "png", FLAG, second],
            2,
        );
        assert!(out.stdout.is_empty());
        assert!(String::from_utf8(out.stderr)
            .unwrap()
            .contains("Duplicate option."));
    }
    f.put("--require-format/a.png", PNG);
    let literal = f.report(&["--", "--require-format"], 0);
    assert_eq!(
        f.report(&[FLAG, "png", "--", "--require-format"], 0),
        literal
    );
    assert!(f.report(&["--help"], 0).contains(FLAG));
}

#[test]
fn format_presence_and_lowercase_paths_remain_independent_in_complete_and_partial_reports() {
    let f = Fixture::new();
    f.put("Upper Root/UI/Tile.PNG", PNG);
    f.put("Upper Root/normal.png", PNG);
    f.put("Upper Root/build/pruned.jpg", JPEG);
    let complete = [
        "Upper Root",
        "--jpeg",
        "--lowercase-paths",
        "--min-assets",
        "2",
        "--max-assets",
        "2",
        "--power-of-two",
    ];
    let json_args: Vec<_> = complete
        .into_iter()
        .chain(["--json", FLAG, "jpeg"])
        .collect();
    let missing = f.report(&json_args, 1);
    assert!(missing.contains(r#""complete":true"#));
    assert_eq!(missing.matches(CODE).count(), 1);
    assert_eq!(missing.matches("PNG_PATH_ASCII_UPPERCASE").count(), 1);
    assert_eq!(missing.matches(r#""severity":"warning""#).count(), 2);
    assert!(
        !missing.contains("ASSET_INVENTORY_SMALL") && !missing.contains("ASSET_INVENTORY_LARGE")
    );
    for mode in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--dimensions"][..],
        &["--html"][..],
    ] {
        let args: Vec<_> = complete.into_iter().chain(mode.iter().copied()).collect();
        let before = f.report(&args, 1);
        let after_args: Vec<_> = args.iter().copied().chain([FLAG, "png"]).collect();
        let after = f.report(&after_args, 1);
        if mode == ["--html"] {
            policy_settings::assert_only_setting_added(&before, &after, FLAG, "png");
        } else {
            assert_eq!(before, after);
        }
        assert!(!after.contains(CODE));
    }
    f.put("naming-partial/A.png", PNG);
    f.put("naming-partial/z-child/b.jpg", JPEG);
    let partial = [
        "naming-partial",
        "--jpeg",
        "--lowercase-paths",
        "--max-entries",
        "2",
    ];
    for mode in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--dimensions"][..],
    ] {
        let args: Vec<_> = partial.into_iter().chain(mode.iter().copied()).collect();
        let before = f.report(&args, 2);
        let after_args: Vec<_> = args.iter().copied().chain([FLAG, "jpeg"]).collect();
        assert_eq!(f.report(&after_args, 2), before);
        assert!(!before.contains(CODE));
        if mode == ["--json"] {
            assert!(before.contains(r#""complete":false"#));
            assert_eq!(before.matches("PNG_PATH_ASCII_UPPERCASE").count(), 1);
            assert_eq!(before.matches("SCAN_ENTRY_LIMIT").count(), 1);
        }
    }
    let html_args: Vec<_> = partial
        .into_iter()
        .chain([FLAG, "jpeg", "--html"])
        .collect();
    let html = f.report(&html_args, 2);
    assert!(html.contains("The selected-format requirement also requires a completed scan."));
    assert!(html.contains("PNG_PATH_ASCII_UPPERCASE"));
    assert!(html.contains(
        r#"<code>--lowercase-paths</code></th><td class="metadata-value"><code>Enabled</code>"#
    ));
    assert!(html.contains(
        r#"<code>--require-format</code></th><td class="metadata-value"><code>jpeg</code>"#
    ));
    assert!(!html.contains(CODE));
}

#[test]
fn required_format_warning_never_changes_observed_format_pixels_or_inventory() {
    let f = Fixture::new();
    f.put("png-only/a.png", PNG);
    f.put("webp-only/a.webp", WEBP);
    f.put("partial/A.png", PNG);
    f.put("partial/z-child/b.webp", WEBP);
    fs::create_dir(f.0.join("zero")).unwrap();

    fn section(html: &str) -> &str {
        let start = html.find(r#"<section class="format-summary""#).unwrap();
        let end = start + html[start..].find("</section>\n").unwrap() + "</section>\n".len();
        &html[start..end]
    }
    fn card(label: &str, count: usize, bytes: usize, pixels: usize) -> String {
        format!(
            r#"<div class="format-card"><dt>{label}</dt><dd>Metadata records: <span class="number format-count">{count}</span></dd><dd>File bytes: <span class="number format-bytes">{bytes}</span></dd><dd>Encoded pixels: <span class="number format-pixels">{pixels}</span></dd></div>"#
        )
    }
    for (root, extras, required, prior_code, code, png_count, webp_count) in [
        ("png-only", &[][..], "webp", 0, 1, 1, 0),
        ("webp-only", &[][..], "png", 0, 1, 0, 1),
        ("zero", &[][..], "jpeg", 0, 1, 0, 0),
        (
            "partial",
            &["--max-entries", "2", "--lowercase-paths"][..],
            "webp",
            2,
            2,
            1,
            0,
        ),
    ] {
        let common: Vec<_> = [root, "--jpeg", "--webp", "--max-total-image-pixels", "1024"]
            .into_iter()
            .chain(extras.iter().copied())
            .collect();
        let old_html: Vec<_> = common.iter().copied().chain(["--html"]).collect();
        let new_html: Vec<_> = old_html.iter().copied().chain([FLAG, required]).collect();
        let prior = f.report(&old_html, prior_code);
        let chosen = f.report(&new_html, code);
        assert_eq!(section(&prior), section(&chosen));
        assert!(section(&chosen).contains(&card(
            "PNG",
            png_count,
            png_count * PNG.len(),
            png_count * 16 * 16
        )));
        assert!(section(&chosen).contains(&card("JPEG", 0, 0, 0)));
        assert!(section(&chosen).contains(&card(
            "WebP",
            webp_count,
            webp_count * WEBP.len(),
            webp_count * 32 * 16
        )));
        assert_eq!(section(&chosen).contains("Observed subset only"), code == 2);
        assert_eq!(chosen.contains(CODE), code == 1);
        let observed = png_count * 16 * 16 + webp_count * 32 * 16;
        assert!(chosen.contains(&format!(
            r#"class="number observed-total-image-pixels">{observed}</code>"#
        )));
        assert!(!chosen.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE"));
        let old_json: Vec<_> = common.iter().copied().chain(["--json"]).collect();
        let new_json: Vec<_> = old_json.iter().copied().chain([FLAG, required]).collect();
        let before = f.report(&old_json, prior_code);
        let after = f.report(&new_json, code);
        assert_eq!(
            before.split_once(r#"],"issues":["#).unwrap().0,
            after.split_once(r#"],"issues":["#).unwrap().0
        );
        if code == 2 {
            assert_eq!(before, after);
        }
        let old_dims: Vec<_> = common.iter().copied().chain(["--dimensions"]).collect();
        let new_dims: Vec<_> = old_dims.iter().copied().chain([FLAG, required]).collect();
        let before = f.report(&old_dims, prior_code);
        let after = f.report(&new_dims, code);
        let groups = |report: &str| {
            report
                .lines()
                .skip_while(|line| !line.starts_with("Metadata records by selected format:"))
                .take_while(|line| !line.contains("error(s)"))
                .collect::<Vec<_>>()
                .join("\n")
        };
        assert_eq!(groups(&before), groups(&after));
        assert!(!after.contains("format-pixels") && !after.contains("Encoded pixels:"));
    }
}
