//! Actual CLI checks for the optional complete-inventory file-byte budget.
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
const GEM: &[u8] = include_bytes!("../examples/demo/clean/gem.png");
const PHOTO: &[u8] = include_bytes!("fixtures/jpeg/orientation-6.jpg");
const WEBP: &[u8] = include_bytes!("fixtures/webp/aligned.webp");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-total-bytes-{}-{}",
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
        r#"<p class="hint" id="total-file-bytes-summary"><strong>Observed file-byte {label}:</strong> <code class="number observed-total-file-bytes">{total}</code> bytes. <strong>Configured maximum:</strong> <code class="number configured-total-file-bytes">{maximum}</code> bytes. {result} Sum of file lengths for each successfully inventoried selected path, not unique disk storage or installed size.</p>"#
    );
    assert_eq!(html.matches(r#"id="total-file-bytes-summary""#).count(), 1);
    assert_eq!(html.matches(&paragraph).count(), 1, "{html}");
    html.replacen(&paragraph, "", 1)
}

#[test]
fn selected_inventory_total_is_strict_and_counts_each_path_including_exact_copies() {
    let f = Fixture::new();
    f.put("assets/first.png", GEM);
    f.put("assets/second.png", GEM);
    f.put("assets/photo.JPG", PHOTO);
    f.put("assets/sprite.WEBP", WEBP);
    f.put("assets/notes.txt", &[0; 4096]);
    f.put("assets/build/excluded.png", GEM);
    let files = [
        ("assets/first.png", GEM),
        ("assets/second.png", GEM),
        ("assets/photo.JPG", PHOTO),
        ("assets/sprite.WEBP", WEBP),
    ];
    let stamps: Vec<_> = files
        .iter()
        .map(|(path, _)| fs::metadata(f.0.join(path)).unwrap().modified().unwrap())
        .collect();
    let png_total = 2 * GEM.len();
    for (scope, label, total) in [
        (&[][..], "PNG", png_total),
        (&["--jpeg"][..], "PNG/JPEG", png_total + PHOTO.len()),
        (&["--webp"][..], "PNG/WebP", png_total + WEBP.len()),
        (
            &["--jpeg", "--webp"][..],
            "PNG/JPEG/WebP",
            png_total + PHOTO.len() + WEBP.len(),
        ),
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
                let args: Vec<_> = base
                    .iter()
                    .copied()
                    .chain(["--max-total-file-bytes", &value])
                    .collect();
                let chosen = f.report(&args, 0);
                if fmt == ["--html"] {
                    assert!(!normal.contains(r#"id="total-file-bytes-summary""#));
                    policy_settings::assert_only_setting_added(
                        &normal,
                        &without_observed_summary(&chosen, total as u128, budget as u64, true),
                        "--max-total-file-bytes",
                        &value,
                    );
                } else {
                    assert_eq!(chosen, normal);
                }
            }
            let lower = (total - 1).to_string();
            let args: Vec<_> = base
                .iter()
                .copied()
                .chain(["--max-total-file-bytes", &lower])
                .collect();
            let output = f.report(&args, 1);
            if fmt == ["--html"] {
                let _ = without_observed_summary(&output, total as u128, (total - 1) as u64, true);
                // One original root finding and one separately labelled
                // summary count of one, not two finding records.
                assert_eq!(
                    output
                        .matches(r#"<code class="issue-code">ASSET_TOTAL_FILE_BYTES_LARGE</code>"#)
                        .count(),
                    1,
                    "{output}"
                );
                assert_eq!(
                    output.matches(r#"<dt><code>ASSET_TOTAL_FILE_BYTES_LARGE</code></dt><dd class="number finding-code-count">1</dd>"#).count(),
                    1,
                    "{output}"
                );
                assert_eq!(output.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(), 2);
            } else {
                assert_eq!(
                    output.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(),
                    1,
                    "{output}"
                );
            }
            assert!(output.contains(&format!("Inventoried {label} file sizes total {total} bytes on disk, above the project budget of {lower} bytes.")), "{output}");
            if fmt == ["--json"] {
                assert!(output.contains(r#""code":"ASSET_TOTAL_FILE_BYTES_LARGE","path":"""#));
                assert!(output.contains(r#""complete":true"#));
            } else {
                assert!(output.contains("(scan root)"));
            }
        }
    }
    for ((path, bytes), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn exclusion_and_incomplete_precedence_do_not_count_uninventoried_assets() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("broken/bad.png", b"not an image");
    f.put("broken/bad.jpg", b"not a photo");
    f.put("mixed/gem.png", GEM);
    f.put("mixed/bad.jpg", b"not a photo");
    f.put("pruned/build/gem.png", GEM);
    f.put("partial/a.png", GEM);
    f.put("partial/z-child/b.png", GEM);
    let equality = GEM.len().to_string();
    for (root, tail, code, empty) in [
        ("empty", &[][..], 1, true),
        ("broken", &[][..], 1, true),
        ("pruned", &[][..], 1, true),
        ("mixed", &[][..], 1, false),
        ("partial", &["--max-entries", "2"][..], 2, false),
        ("partial", &["--max-entries", "1"][..], 2, false),
        ("missing", &[][..], 2, false),
    ] {
        let args: Vec<_> = [root, "--json", "--jpeg", "--require-assets"]
            .into_iter()
            .chain(tail.iter().copied())
            .collect();
        let prior = f.report(&args, code);
        assert_eq!(prior.contains("ASSET_INVENTORY_EMPTY"), empty);
        // A known partial asset is larger than this limit, but no new
        // whole-inventory reasoning is allowed for incomplete scans.
        let budget = if root == "mixed" {
            equality.as_str()
        } else {
            "1"
        };
        let with_budget: Vec<_> = args
            .iter()
            .copied()
            .chain(["--max-total-file-bytes", budget])
            .collect();
        let actual = f.report(&with_budget, code);
        assert_eq!(prior, actual);
        assert!(!actual.contains("ASSET_TOTAL_FILE_BYTES_LARGE"));
    }
    let mixed = f.report(
        &["mixed", "--jpeg", "--json", "--max-total-file-bytes", "1"],
        1,
    );
    assert!(mixed.contains("JPEG_HEADER_INVALID"));
    assert!(mixed.contains("ASSET_TOTAL_FILE_BYTES_LARGE"));
}

#[test]
fn html_observed_bytes_are_scoped_even_when_empty_or_incomplete() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("bad/bad.webp", b"ordinary text");
    f.put("mixed/gem.png", GEM);
    f.put("mixed/bad.jpg", b"not a photo");
    f.put("partial/a.png", GEM);
    f.put("partial/z-child/b.png", GEM);
    let equality = GEM.len().to_string();
    for (root, extra, code, total, budget, complete) in [
        ("empty", &[][..], 0, 0, "1", true),
        ("bad", &[][..], 1, 0, "1", true),
        ("mixed", &[][..], 1, GEM.len(), equality.as_str(), true),
        (
            "partial",
            &["--max-entries", "2"][..],
            2,
            GEM.len(),
            "1",
            false,
        ),
        ("partial", &["--max-entries", "1"][..], 2, 0, "1", false),
        ("missing", &[][..], 2, 0, "1", false),
    ] {
        // A non-aggregate setting also exercises panel-preserving exact
        // comparisons, including incomplete and malformed inventories.
        let args: Vec<_> = [root, "--html", "--jpeg", "--webp", "--max-depth", "1"]
            .into_iter()
            .chain(extra.iter().copied())
            .collect();
        let prior = f.report(&args, code);
        assert!(!prior.contains(r#"id="total-file-bytes-summary""#));
        let selected: Vec<_> = args
            .into_iter()
            .chain(["--max-total-file-bytes", budget])
            .collect();
        let chosen = f.report(&selected, code);
        assert!(!chosen.contains("ASSET_TOTAL_FILE_BYTES_LARGE"));
        policy_settings::assert_only_setting_added(
            &prior,
            &without_observed_summary(&chosen, total as u128, budget.parse().unwrap(), complete),
            "--max-total-file-bytes",
            budget,
        );
    }
}

#[test]
fn total_budget_is_independent_of_alignment_presence_and_per_image_budgets() {
    let f = Fixture::new();
    f.put("mixed/gem.png", GEM);
    f.put("mixed/photo.jpg", PHOTO);
    let flags = [
        "--require-assets",
        "--jpeg",
        "--max-edge-pixels",
        "1",
        "--max-file-bytes",
        "1",
        "--max-image-pixels",
        "1",
        "--dimension-multiple",
        "4294967295x4294967295",
        "--max-total-file-bytes",
        "1",
    ];
    let args: Vec<_> = ["mixed", "--json"].into_iter().chain(flags).collect();
    let report = f.report(&args, 1);
    for label in ["PNG", "JPEG"] {
        for suffix in [
            "DIMENSION_LARGE",
            "FILE_LARGE",
            "PIXEL_COUNT_LARGE",
            "DIMENSION_MISALIGNED",
        ] {
            assert!(report.contains(&format!("{label}_{suffix}")), "{report}");
        }
    }
    assert_eq!(report.matches("ASSET_TOTAL_FILE_BYTES_LARGE").count(), 1);
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
    let reordered = f.report(
        &[
            "--max-total-file-bytes",
            "1",
            "--max-image-pixels",
            "1",
            "--dimension-multiple",
            "4294967295x4294967295",
            "--require-assets",
            "--max-file-bytes",
            "1",
            "--jpeg",
            "--max-edge-pixels",
            "1",
            "mixed",
            "--json",
        ],
        1,
    );
    assert_eq!(report, reordered);
}

#[test]
fn rejects_invalid_values_before_scan_and_keeps_literal_dash_leading_root() {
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
        "1KiB",
        " 1",
        "1 ",
        "１",
        "18446744073709551616",
        "--json",
    ] {
        let bad = f.run(&["missing", "--json", "--max-total-file-bytes", value], 2);
        assert!(bad.stdout.is_empty());
        assert!(String::from_utf8(bad.stderr)
            .unwrap()
            .contains("--max-total-file-bytes needs an integer from 1 to 18446744073709551615."));
    }
    let absent = f.run(&["missing", "--json", "--max-total-file-bytes"], 2);
    assert!(absent.stdout.is_empty());
    assert!(String::from_utf8(absent.stderr)
        .unwrap()
        .contains("needs an integer"));
    let twice = f.run(
        &[
            "missing",
            "--json",
            "--max-total-file-bytes",
            "1",
            "--max-total-file-bytes",
            "2",
        ],
        2,
    );
    assert!(twice.stdout.is_empty());
    assert!(String::from_utf8(twice.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--max-total-file-bytes/gem.png", GEM);
    let normal = f.report(&["--json", "--", "--max-total-file-bytes"], 0);
    let huge = f.report(
        &[
            "--max-total-file-bytes",
            "18446744073709551615",
            "--json",
            "--",
            "--max-total-file-bytes",
        ],
        0,
    );
    assert_eq!(normal, huge);
    let zero_padded = f.report(
        &[
            "--max-total-file-bytes",
            "00018446744073709551615",
            "--json",
            "--",
            "--max-total-file-bytes",
        ],
        0,
    );
    assert_eq!(normal, zero_padded);
}
