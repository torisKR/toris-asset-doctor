//! Actual CLI checks for the optional selected-format byte budget.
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
const FLAG: &str = "--max-format-total-file-bytes";
const CODE: &str = "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-format-bytes-{}-{}",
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
        assert!(output.stderr.is_empty(), "{args:?}: {:?}", output.stderr);
        String::from_utf8(output.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
fn settings_without_summary(
    html: &str,
    format: &str,
    label: &str,
    total: usize,
    maximum: usize,
    complete: bool,
) -> String {
    let (kind, result) = if !complete {
        (
            "subtotal",
            "Observed subset only — scan incomplete; no final selected-format budget result.",
        )
    } else if total > maximum {
        ("total", "Above the configured maximum for this rule.")
    } else if total == maximum {
        (
            "total",
            "At the configured maximum (equality allowed for this rule).",
        )
    } else {
        ("total", "Below the configured maximum for this rule.")
    };
    let p = format!(
        r#"<p class="hint" id="format-total-file-bytes-summary"><strong>Observed {label} file-byte {kind}:</strong> <code class="number observed-format-total-file-bytes">{total}</code> bytes. <strong>Configured {label} maximum:</strong> <code class="number configured-format-total-file-bytes">{maximum}</code> bytes. {result} Sum of file lengths for successfully inventoried paths of this format, not unique disk storage or installed size.</p>"#
    );
    assert_eq!(html.matches(&p).count(), 1, "{format}:{maximum}");
    html.replacen(&p, "", 1)
}

#[test]
fn each_scope_and_selected_format_counts_exact_copies_and_keeps_prior_output() {
    let f = Fixture::new();
    let assets = [
        ("assets/a.png", PNG),
        ("assets/second.png", PNG),
        ("assets/photo.jpg", JPEG),
        ("assets/sheet.webp", WEBP),
    ];
    for (p, data) in assets {
        f.put(p, data);
    }
    f.put("assets/build/pruned.png", PNG);
    f.put("assets/notes.txt", &[0; 4096]);
    let stamps: Vec<_> = assets
        .iter()
        .map(|(p, _)| fs::metadata(f.0.join(p)).unwrap().modified().unwrap())
        .collect();
    for (selection, selected) in [
        (&[][..], &["png"][..]),
        (&["--jpeg"][..], &["png", "jpeg"][..]),
        (&["--webp"][..], &["png", "webp"][..]),
        (&["--jpeg", "--webp"][..], &["png", "jpeg", "webp"][..]),
    ] {
        for (format, label, total) in [
            ("png", "PNG", 2 * PNG.len()),
            ("jpeg", "JPEG", JPEG.len()),
            ("webp", "WebP", WEBP.len()),
        ] {
            if !selected.contains(&format) {
                continue;
            }
            for mode in [
                &[][..],
                &["--json"][..],
                &["--summary"][..],
                &["--dimensions"][..],
                &["--html"][..],
            ] {
                let args: Vec<_> = ["assets"]
                    .into_iter()
                    .chain(selection.iter().copied())
                    .chain(mode.iter().copied())
                    .collect();
                let prior = f.report(&args, 0);
                for maximum in [total, total + 1] {
                    let value = format!("{format}:{maximum}");
                    let with: Vec<_> = args.iter().copied().chain([FLAG, &value]).collect();
                    let after = f.report(&with, 0);
                    if mode == ["--html"] {
                        policy_settings::assert_only_setting_added(
                            &prior,
                            &settings_without_summary(&after, format, label, total, maximum, true),
                            FLAG,
                            &value,
                        );
                    } else {
                        assert_eq!(prior, after);
                    }
                }
                let maximum = total - 1;
                let value = format!("{format}:{maximum}");
                let with: Vec<_> = args.iter().copied().chain([FLAG, &value]).collect();
                let after = f.report(&with, 1);
                let reordered: Vec<_> = ["assets", FLAG, &value]
                    .into_iter()
                    .chain(mode.iter().copied())
                    .chain(selection.iter().rev().copied())
                    .collect();
                assert_eq!(after, f.report(&reordered, 1));
                if mode == ["--summary"] {
                    assert!(after.contains(&format!("  {CODE}: 1\n")));
                } else if mode == ["--dimensions"] {
                    assert!(after.contains("0 error(s), 1 warning(s)"));
                } else {
                    assert!(after.contains(&format!("Inventoried {label} file sizes total {total} bytes on disk, above the selected-format project budget of {maximum} bytes.")));
                    if mode == ["--json"] {
                        assert_eq!(after.matches(CODE).count(), 1);
                        assert!(after.contains(&format!(r#""code":"{CODE}","path":"""#)));
                        assert_eq!(
                            prior.split_once(r#"],"issues":["#).unwrap().0,
                            after.split_once(r#"],"issues":["#).unwrap().0
                        );
                    } else if mode == ["--html"] {
                        let _ =
                            settings_without_summary(&after, format, label, total, maximum, true);
                        assert_eq!(
                            after
                                .matches(&format!(r#"<code class="issue-code">{CODE}</code>"#))
                                .count(),
                            1
                        );
                    }
                }
            }
        }
    }
    for ((p, bytes), stamp) in assets.into_iter().zip(stamps) {
        assert_eq!(fs::read(f.0.join(p)).unwrap(), bytes);
        assert_eq!(
            fs::metadata(f.0.join(p)).unwrap().modified().unwrap(),
            stamp
        );
    }
}

#[test]
fn zero_selected_bytes_is_valid_and_global_presence_and_total_rules_stay_independent() {
    let f = Fixture::new();
    f.put("mixed/tile.png", PNG);
    f.put("mixed/photo.jpg", JPEG);
    f.put("bad/tile.png", PNG);
    f.put("bad/bad.webp", b"ordinary text");
    f.put("bad/build/pruned.webp", WEBP);
    fs::create_dir(f.0.join("empty")).unwrap();
    let zero = f.report(&["mixed", "--jpeg", "--webp", FLAG, "webp:1", "--json"], 0);
    assert!(!zero.contains(CODE));
    let required = f.report(
        &[
            "mixed",
            "--webp",
            FLAG,
            "webp:1",
            "--require-format",
            "webp",
            "--json",
        ],
        1,
    );
    assert!(required.contains("ASSET_REQUIRED_FORMAT_MISSING") && !required.contains(CODE));
    let global = f.report(
        &[
            "mixed",
            "--jpeg",
            FLAG,
            &format!("jpeg:{}", JPEG.len()),
            "--max-total-file-bytes",
            "1",
            "--json",
        ],
        1,
    );
    assert!(global.contains("ASSET_TOTAL_FILE_BYTES_LARGE") && !global.contains(CODE));
    let format = f.report(
        &[
            "mixed",
            "--jpeg",
            FLAG,
            "jpeg:1",
            "--max-total-file-bytes",
            &(PNG.len() + JPEG.len()).to_string(),
            "--json",
        ],
        1,
    );
    assert!(format.contains(CODE) && !format.contains("ASSET_TOTAL_FILE_BYTES_LARGE"));
    let both = f.report(
        &[
            "mixed",
            "--jpeg",
            FLAG,
            "jpeg:1",
            "--max-total-file-bytes",
            "1",
            "--json",
        ],
        1,
    );
    assert!(both.contains(CODE) && both.contains("ASSET_TOTAL_FILE_BYTES_LARGE"));
    let old = f.report(&["bad", "--webp", "--json"], 1);
    assert_eq!(
        old,
        f.report(&["bad", "--webp", FLAG, "webp:1", "--json"], 1)
    );
    for root in ["empty", "mixed"] {
        let html = f.report(&[root, "--webp", FLAG, "webp:1", "--html"], 0);
        let _ = settings_without_summary(&html, "webp", "WebP", 0, 1, true);
    }
}
#[test]
fn incomplete_observed_subtotal_and_fatal_outputs_have_no_aggregate_verdict() {
    let f = Fixture::new();
    f.put("partial/a.png", PNG);
    f.put("partial/z-child/late.jpg", JPEG);
    for mode in ["--json", "--summary", "--dimensions", "--html"] {
        let args = ["partial", "--jpeg", "--max-entries", "2", mode];
        let prior = f.report(&args, 2);
        let with: Vec<_> = args.into_iter().chain([FLAG, "png:1"]).collect();
        let after = f.report(&with, 2);
        assert!(!after.contains(CODE));
        if mode == "--html" {
            let _ = settings_without_summary(&after, "png", "PNG", PNG.len(), 1, false);
            assert!(after
                .contains("The selected-format file-byte finding also requires a completed scan."));
        } else {
            assert_eq!(prior, after);
        }
    }
    let missing = f.report(&["missing", "--webp", FLAG, "webp:1", "--json"], 2);
    assert!(!missing.contains(CODE));
    let html = f.report(&["missing", "--webp", FLAG, "webp:1", "--html"], 2);
    let _ = settings_without_summary(&html, "webp", "WebP", 0, 1, false);
    let result = f.run(&["missing", FLAG, "png:1"], 2);
    assert!(result.stdout.is_empty() && !result.stderr.is_empty());
}
#[test]
fn usage_rejects_invalid_and_repeated_values_before_scanning() {
    let f = Fixture::new();
    for value in [
        "",
        "png",
        "png:",
        "png:0",
        "png:00",
        "png:+1",
        "png:-1",
        "png:1.0",
        "png:１",
        "png:1:2",
        "PNG:1",
        "jpg:1",
        "webp:1,2",
        "png:18446744073709551616",
        " png:1",
        "png:1 ",
    ] {
        let result = f.run(&["missing", "--jpeg", "--webp", FLAG, value, "--json"], 2);
        assert!(
            result.stdout.is_empty() && String::from_utf8_lossy(&result.stderr).contains(FLAG),
            "{value:?}"
        );
    }
    for args in [
        vec!["missing", "--json", FLAG],
        vec!["missing", FLAG, "jpeg:1", "--json"],
        vec!["missing", FLAG, "webp:1", "--json"],
        vec!["missing", "--jpeg", FLAG, "png:1", FLAG, "jpeg:1", "--json"],
    ] {
        let result = f.run(&args, 2);
        assert!(result.stdout.is_empty() && !result.stderr.is_empty());
    }
    fs::create_dir(f.0.join("empty")).unwrap();
    let prior = f.report(&["empty", "--json"], 0);
    for value in ["png:0001", "png:18446744073709551615"] {
        assert_eq!(prior, f.report(&["empty", FLAG, value, "--json"], 0));
    }
    let html = f.report(&["empty", FLAG, "png:0001", "--html"], 0);
    assert!(html.contains(r#"<code>png:1</code>"#));
}
