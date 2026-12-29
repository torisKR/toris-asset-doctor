//! Actual CLI: potential slots in an explicitly declared uniform grid, not animation.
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
const TILE: &[u8] = include_bytes!("../examples/demo/clean/tile.png");
const JPEG: &[u8] = include_bytes!("fixtures/jpeg/orientation-6.jpg");
const WEBP: &[u8] = include_bytes!("fixtures/webp/aligned.webp");
const MIS_JPEG: &[u8] = include_bytes!("fixtures/jpeg/baseline-exif.jpg");
const FLAG: &str = "--max-grid-cells";
const CODE: &str = "ASSET_GRID_CELL_COUNT_LARGE";
const GRID_HINT: &str = " Grid cell counts describe potential uniform-grid slots in aligned encoded images, not actual frames.";
struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-grid-cells-{}-{}",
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
        let p = self.0.join(rel);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, bytes).unwrap();
    }
    fn run(&self, args: &[&str], code: i32) -> Output {
        let p = Command::new(BIN)
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(p.status.code(), Some(code), "{args:?}: {p:?}");
        p
    }
    fn report(&self, args: &[&str], code: i32) -> String {
        let out = self.run(args, code);
        assert!(out.stderr.is_empty(), "{args:?}: {out:?}");
        String::from_utf8(out.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
// Deliberately header-only for the representable metadata limit, not a claim
// to have decoded a massive image.
fn png_header(w: u32, h: u32) -> Vec<u8> {
    let mut v = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    v.extend(w.to_be_bytes());
    v.extend(h.to_be_bytes());
    v.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    v
}
#[test]
fn actual_png_jpeg_webp_selected_slots_equality_and_misalignment() {
    let f = Fixture::new();
    let paths = [
        ("a/equal.png", GEM),
        ("a/over.png", TILE),
        ("b/photo.jpg", JPEG),
        ("b/atlas.webp", WEBP),
        ("b/unaligned.jpg", MIS_JPEG),
    ];
    for (name, data) in paths {
        f.put(name, data);
    }
    let stamps: Vec<_> = paths
        .iter()
        .map(|(name, _)| {
            let p = f.0.join(name);
            (
                fs::read(&p).unwrap(),
                fs::metadata(p).unwrap().modified().unwrap(),
            )
        })
        .collect();
    for (scope, count, old_code) in [
        (&[][..], 1, 0),
        (&["--jpeg"][..], 2, 1),
        (&["--webp"][..], 2, 0),
        (&["--jpeg", "--webp"][..], 3, 1),
    ] {
        let mut args = vec!["scan", ".", "--dimension-multiple", "8x4", "--json"];
        args.extend_from_slice(scope);
        let old = f.report(&args, old_code);
        args.extend([FLAG, "8"]);
        let new = f.report(&args, 1);
        assert_eq!(new.matches(CODE).count(), count);
        assert_eq!(
            new.split_once("\"issues\"").unwrap().0,
            old.split_once("\"issues\"").unwrap().0
        );
        assert!(new.contains("32 potential grid slots"));
        if scope.contains(&"--jpeg") {
            assert!(
                new.contains("30000 potential grid slots")
                    && new.contains("JPEG_DIMENSION_MISALIGNED")
            );
        }
        if scope.contains(&"--webp") {
            assert!(new.contains("16 potential grid slots"));
        }
        assert!(!new.contains("\"code\":\"ASSET_GRID_CELL_COUNT_LARGE\",\"path\":\"a/equal.png\""));
        assert!(
            !new.contains("\"code\":\"ASSET_GRID_CELL_COUNT_LARGE\",\"path\":\"b/unaligned.jpg\"")
        );
        let mut reversed = vec![
            "scan",
            FLAG,
            "0008",
            "--json",
            "--dimension-multiple",
            "8x4",
            ".",
        ];
        reversed.extend_from_slice(scope);
        assert_eq!(new, f.report(&reversed, 1));
    }
    for ((name, _), stamp) in paths.iter().zip(stamps) {
        let p = f.0.join(name);
        assert_eq!(
            (
                fs::read(&p).unwrap(),
                fs::metadata(p).unwrap().modified().unwrap()
            ),
            stamp
        );
    }
}

#[test]
fn huge_metadata_exact_boundary_and_strict_usage_before_scan() {
    let f = Fixture::new();
    // PNG format's maximum supported dimensions, both aligned to 1x1.
    let side = 0x7fff_ffff_u32;
    let slots = u64::from(side) * u64::from(side);
    f.put("huge/sheet.png", &png_header(side, side));
    let exact = slots.to_string();
    let below = (slots - 1).to_string();
    let args = [
        "scan",
        "huge",
        "--dimension-multiple",
        "1x1",
        "--max-edge-pixels",
        "4294967295",
        "--json",
        FLAG,
    ];
    let mut equal = args.to_vec();
    equal.push(&exact);
    assert!(!f.report(&equal, 0).contains(CODE));
    let mut over = args.to_vec();
    over.push(&below);
    assert!(f
        .report(&over, 1)
        .contains(&format!("{slots} potential grid slots")));
    let mut high = args.to_vec();
    high.push("18446744073709551615");
    assert!(!f.report(&high, 0).contains(CODE));
    for value in [
        "0",
        "+1",
        "-1",
        "1.5",
        "18446744073709551616",
        "１",
        "1 ",
        "",
    ] {
        let p = f.run(
            &[
                "scan",
                "missing",
                "--json",
                "--dimension-multiple",
                "1x1",
                FLAG,
                value,
            ],
            2,
        );
        assert!(p.stdout.is_empty() && !p.stderr.is_empty());
    }
    for args in [
        vec!["--json", "missing", FLAG, "8"],
        vec!["--json", "missing", "--dimension-multiple", "1x1", FLAG],
        vec![
            "--json",
            "missing",
            "--dimension-multiple",
            "1x1",
            FLAG,
            "8",
            FLAG,
            "8",
        ],
    ] {
        let p = f.run(&args, 2);
        assert!(p.stdout.is_empty() && !p.stderr.is_empty());
    }
    fs::create_dir(f.0.join(FLAG)).unwrap();
    assert!(f
        .report(&["scan", "--json", "--", FLAG], 0)
        .contains("\"complete\":true"));
}

#[test]
fn partial_observed_aligned_records_warn_without_changing_exit_two() {
    let f = Fixture::new();
    f.put("partial/a-over.png", TILE);
    f.put("partial/z/deep/late.png", TILE);
    let args = [
        "scan",
        "partial",
        "--max-depth",
        "1",
        "--dimension-multiple",
        "8x4",
        "--json",
        FLAG,
        "8",
    ];
    let p = f.report(&args, 2);
    assert!(
        p.contains("\"complete\":false")
            && p.contains(CODE)
            && p.contains("32 potential grid slots")
    );
    assert!(!p.contains("\"path\":\"z/deep/late.png\""));
    f.put("broken/bad.png", b"bad");
    let old = f.report(
        &["scan", "broken", "--dimension-multiple", "8x4", "--json"],
        1,
    );
    assert_eq!(
        f.report(
            &[
                "scan",
                "broken",
                "--dimension-multiple",
                "8x4",
                "--json",
                FLAG,
                "8"
            ],
            1
        ),
        old
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(
            &[
                "scan",
                "empty",
                "--dimension-multiple",
                "8x4",
                "--json",
                FLAG,
                "8"
            ],
            0
        ),
        f.report(
            &["scan", "empty", "--dimension-multiple", "8x4", "--json"],
            0
        )
    );
}

#[test]
fn grid_clean_html_only_setting_and_hint_previous_modes_and_combined_policy() {
    let f = Fixture::new();
    f.put("equal/sheet.png", GEM);
    for mode in [
        None,
        Some("--summary"),
        Some("--dimensions"),
        Some("--totals"),
        Some("--json"),
    ] {
        let mut a = vec!["scan", "equal", "--dimension-multiple", "8x4"];
        if let Some(m) = mode {
            a.push(m);
        }
        let old = f.report(&a, 0);
        a.extend([FLAG, "8"]);
        assert_eq!(f.report(&a, 0), old);
    }
    let prior = f.report(
        &["scan", "equal", "--dimension-multiple", "8x4", "--html"],
        0,
    );
    let next = f.report(
        &[
            "scan",
            "equal",
            "--dimension-multiple",
            "8x4",
            FLAG,
            "8",
            "--html",
        ],
        0,
    );
    assert_eq!(next.matches(GRID_HINT).count(), 1);
    policy_settings::assert_only_setting_added(&prior, &next.replacen(GRID_HINT, "", 1), FLAG, "8");
    f.put("both/a/sheet.png", TILE);
    f.put("both/b/sheet.png", TILE);
    let old = f.report(
        &[
            "scan",
            "both",
            "--require-unique-filenames",
            "--max-format-total-file-bytes",
            "png:1",
            "--dimension-multiple",
            "8x4",
            "--json",
        ],
        1,
    );
    let new = f.report(
        &[
            "scan",
            "both",
            "--require-unique-filenames",
            "--max-format-total-file-bytes",
            "png:1",
            "--dimension-multiple",
            "8x4",
            FLAG,
            "8",
            "--json",
        ],
        1,
    );
    assert_eq!(new.matches(CODE).count(), 2);
    for code in [
        "ASSET_FILENAME_COLLISION",
        "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE",
    ] {
        assert_eq!(new.matches(code).count(), old.matches(code).count());
    }
    for mode in ["--totals", "--dimensions"] {
        let t = f.report(
            &[
                "scan",
                "both",
                "--dimension-multiple",
                "8x4",
                FLAG,
                "8",
                mode,
            ],
            1,
        );
        assert!(t.contains("0 error(s), 2 warning(s)") && !t.contains("sheet.png"));
    }
}

#[test]
fn actual_grid_and_relative_key_checks_compose_without_changing_prior_findings() {
    let f = Fixture::new();
    f.put("catalog/a/漢.png", GEM);
    f.put("catalog/b/🙂.png", TILE);
    f.put("catalog/c.jpg", MIS_JPEG);
    f.put("catalog/z/deep/late.png", TILE);
    let shared = [
        "scan",
        "catalog",
        "--jpeg",
        "--dimension-multiple",
        "8x4",
        "--json",
    ];
    for complete in [true, false] {
        let mut previous = shared.to_vec();
        if !complete {
            previous.extend(["--max-depth", "1"]);
        }
        previous.extend(["--max-relative-path-bytes", "9"]);
        let status = if complete { 1 } else { 2 };
        let prior = f.report(&previous, status);
        let mut both = previous.clone();
        both.extend([FLAG, "8"]);
        let actual = f.report(&both, status);
        assert_eq!(actual.matches(CODE).count(), if complete { 2 } else { 1 });
        assert_eq!(
            actual.matches("ASSET_RELATIVE_PATH_BYTES_LARGE").count(),
            if complete { 2 } else { 1 }
        );
        assert_eq!(
            actual.split_once("\"issues\"").unwrap().0,
            prior.split_once("\"issues\"").unwrap().0
        );
        assert!(actual.contains("JPEG_DIMENSION_MISALIGNED"));
        assert!(actual.contains("10 UTF-8 bytes"));
        assert!(actual.contains("32 potential grid slots"));
        let mut reordered = vec![
            "scan",
            FLAG,
            "0008",
            "--max-relative-path-bytes",
            "0009",
            "--json",
            "--dimension-multiple",
            "8x4",
            "--jpeg",
            "catalog",
        ];
        if !complete {
            reordered.extend(["--max-depth", "1"]);
        }
        assert_eq!(f.report(&reordered, status), actual);
    }
}
