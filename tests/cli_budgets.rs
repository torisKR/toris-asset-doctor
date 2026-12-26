//! Exercise the new project budgets through the real native CLI.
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
                "asset-doctor-budgets-{}-{}",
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

// Header-only fixtures with synthetic trailing bytes. The command checks
// metadata, not full image streams, so no large pixel allocation is needed.
fn png_header(width: u32, height: u32, bytes: usize) -> Vec<u8> {
    let mut data = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    data.extend(width.to_be_bytes());
    data.extend(height.to_be_bytes());
    data.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    data.resize(bytes.max(data.len()), 0);
    data
}
fn jpeg_header(width: u16, height: u16, bytes: usize) -> Vec<u8> {
    let mut data = vec![0xff, 0xd8, 0xff, 0xc0, 0, 11, 8];
    data.extend(height.to_be_bytes());
    data.extend(width.to_be_bytes());
    data.extend([1, 1, 0x11, 0]);
    data.resize(bytes.max(data.len()), 0);
    data
}

#[test]
fn project_budgets_are_independent_strict_and_apply_to_both_selected_formats() {
    let f = Fixture::new();
    for (name, w, h, bytes) in [
        ("equal", 3, 2, 40),
        ("over-edge", 4, 1, 40),
        ("over-file", 1, 1, 41),
        ("over-pixels", 3, 3, 40),
    ] {
        f.put(&format!("assets/{name}.png"), &png_header(w, h, bytes));
        f.put(
            &format!("assets/{name}.jpg"),
            &jpeg_header(w as u16, h as u16, bytes),
        );
    }
    for (extra, schema, count) in [(&[][..], 1, 3), (&["--jpeg"][..], 3, 6)] {
        let mut args = vec![
            "--max-edge-pixels",
            "3",
            "assets",
            "--json",
            "--max-file-bytes",
            "40",
            "--max-image-pixels",
            "6",
        ];
        args.extend_from_slice(extra);
        let json = f.report(&args, 1);
        assert!(json.contains(&format!(r#""schema_version":{schema}"#)));
        assert!(json.contains(r#""complete":true"#));
        assert_eq!(
            json.matches(r#""severity":"warning""#).count(),
            count,
            "{json}"
        );
        for (ext, label) in [("png", "PNG"), ("jpg", "JPEG")] {
            let include = ext == "png" || schema == 3;
            for (name, code) in [
                ("over-edge", "DIMENSION_LARGE"),
                ("over-file", "FILE_LARGE"),
                ("over-pixels", "PIXEL_COUNT_LARGE"),
            ] {
                assert_eq!(
                    json.contains(&format!(r#""code":"{label}_{code}","path":"{name}.{ext}""#)),
                    include,
                    "{json}"
                );
            }
        }
        assert!(json.contains("sides over 3 px"));
        assert!(json.contains("over 40 bytes"));
        assert!(json.contains("9 encoded pixels (3 x 3 px)"));
        assert!(json.contains("over 6 encoded pixels"));
        assert!(!json.contains(r#""severity":"error""#));
    }
    let html = f.report(
        &["assets", "--jpeg", "--max-image-pixels", "6", "--html"],
        1,
    );
    assert!(html.contains("FINDINGS · review required (exit 1)"));
    assert!(html.contains("PNG_PIXEL_COUNT_LARGE"));
    assert!(html.contains("JPEG_PIXEL_COUNT_LARGE"));
    assert!(html.contains("9 encoded pixels (3 x 3 px)"));
    let plain = f.report(&["assets", "--max-image-pixels", "6"], 1);
    assert!(plain.contains("warning [PNG_PIXEL_COUNT_LARGE] over-pixels.png:"));
    assert!(!plain.contains("JPEG_PIXEL_COUNT_LARGE"));
    assert_eq!(
        fs::read(f.0.join("assets/equal.png")).unwrap(),
        png_header(3, 2, 40)
    );
    assert_eq!(
        fs::read(f.0.join("assets/equal.jpg")).unwrap(),
        jpeg_header(3, 2, 40)
    );
}

#[test]
fn absent_budgets_and_explicit_defaults_match_and_raising_them_can_clear_warnings() {
    let f = Fixture::new();
    // Actual decodable project image plus header-only fixtures that exceed
    // the old independent per-image defaults.
    f.put(
        "assets/gem.png",
        include_bytes!("../examples/demo/clean/gem.png"),
    );
    f.put("assets/wide.png", &png_header(4097, 1, 33));
    f.put("assets/wide.jpg", &jpeg_header(4097, 1, 15));
    f.put("assets/big.png", &png_header(1, 1, 8 * 1024 * 1024 + 1));
    f.put("assets/big.jpg", &jpeg_header(1, 1, 8 * 1024 * 1024 + 1));
    for flags in [&[][..], &["--json"][..], &["--html"][..]] {
        for scope in [&[][..], &["--jpeg"][..]] {
            let args: Vec<_> = ["assets"]
                .into_iter()
                .chain(flags.iter().copied())
                .chain(scope.iter().copied())
                .collect();
            let defaults = f.report(&args, 1);
            assert!(!defaults.contains("PIXEL_COUNT_LARGE"));
            let explicit: Vec<_> = args
                .iter()
                .copied()
                .chain(["--max-edge-pixels", "4096", "--max-file-bytes", "8388608"])
                .collect();
            assert_eq!(defaults, f.report(&explicit, 1));
            let relaxed: Vec<_> = args
                .iter()
                .copied()
                .chain(["--max-edge-pixels", "4097", "--max-file-bytes", "8388609"])
                .collect();
            assert!(!f.report(&relaxed, 0).contains("DIMENSION_LARGE"));
        }
    }
}

#[test]
fn area_math_exact_at_large_metadata_width_height_boundaries() {
    let f = Fixture::new();
    f.put(
        "assets/large.png",
        &png_header(2_147_483_647, 2_147_483_647, 33),
    );
    let args = [
        "assets",
        "--json",
        "--max-edge-pixels",
        "4294967295",
        "--max-file-bytes",
        "18446744073709551615",
        "--max-image-pixels",
    ];
    let area = 2_147_483_647_u64 * 2_147_483_647;
    let exact = area.to_string();
    let lower = (area - 1).to_string();
    let mut call = args.to_vec();
    call.push(&exact);
    assert!(f.report(&call, 0).contains(r#""issues":[]"#));
    call.pop();
    call.push(&lower);
    let report = f.report(&call, 1);
    assert_eq!(report.matches(r#""severity":"warning""#).count(), 1);
    assert!(report.contains(&format!("{area} encoded pixels")));
    assert!(report.contains(&format!("over {} encoded pixels", area - 1)));
    call.pop();
    call.push("18446744073709551615");
    assert!(f.report(&call, 0).contains(r#""issues":[]"#));
}

#[test]
fn orientation_does_not_change_encoded_area_and_incomplete_scans_stay_exit_two() {
    let f = Fixture::new();
    f.put(
        "assets/orientation1.jpg",
        include_bytes!("fixtures/jpeg/orientation-1.jpg"),
    );
    f.put(
        "assets/orientation6.jpg",
        include_bytes!("fixtures/jpeg/orientation-6.jpg"),
    );
    let mut args = vec!["assets", "--json", "--jpeg", "--max-image-pixels", "960000"];
    assert!(f.report(&args, 0).contains(r#""issues":[]"#));
    args[4] = "959999";
    let over = f.report(&args, 1);
    assert_eq!(over.matches("JPEG_PIXEL_COUNT_LARGE").count(), 2);
    assert_eq!(
        over.matches("960000 encoded pixels (1200 x 800 px)")
            .count(),
        2
    );
    f.put("partial/a.png", &png_header(3, 3, 33));
    f.put("partial/z-child/b.png", &png_header(3, 3, 33));
    let partial = f.report(
        &[
            "partial",
            "--json",
            "--max-entries",
            "2",
            "--max-image-pixels",
            "8",
        ],
        2,
    );
    assert!(partial.contains(r#""complete":false"#));
    assert!(partial.contains("SCAN_ENTRY_LIMIT"));
    assert!(partial.contains(r#""code":"PNG_PIXEL_COUNT_LARGE","path":"a.png""#));
}

#[test]
fn invalid_decimal_budgets_fail_before_any_scan_and_literal_paths_still_work() {
    let f = Fixture::new();
    for flag in [
        "--max-edge-pixels",
        "--max-file-bytes",
        "--max-image-pixels",
    ] {
        for value in [
            "0",
            "-1",
            "+1",
            "1e2",
            "1.0",
            "0x10",
            "8MiB",
            "1,000",
            " 1",
            "1 ",
            "",
            "１",
            "18446744073709551616",
            "--html",
        ] {
            let result = f.run(&["missing", "--json", flag, value], 2);
            assert!(result.stdout.is_empty(), "{flag} {value:?}");
            let err = String::from_utf8(result.stderr).unwrap();
            assert!(
                err.contains(flag) && err.contains("needs an integer"),
                "{err}"
            );
        }
        let missing = f.run(&["missing", "--json", flag], 2);
        assert!(missing.stdout.is_empty());
        assert!(String::from_utf8(missing.stderr).unwrap().contains(flag));
        let duplicate = f.run(&["missing", "--json", flag, "1", flag, "2"], 2);
        assert!(duplicate.stdout.is_empty());
        assert!(String::from_utf8(duplicate.stderr)
            .unwrap()
            .contains("Duplicate option"));
    }
    let too_wide = f.run(&["missing", "--json", "--max-edge-pixels", "4294967296"], 2);
    assert!(too_wide.stdout.is_empty());
    assert!(String::from_utf8(too_wide.stderr)
        .unwrap()
        .contains("4294967295"));
    f.put("--max-image-pixels/one.png", &png_header(3, 3, 33));
    assert!(f
        .report(&["--json", "--", "--max-image-pixels"], 0)
        .contains(r#""path":"one.png""#));
    assert!(f
        .report(
            &[
                "--max-image-pixels",
                "0009",
                "--json",
                "--",
                "--max-image-pixels"
            ],
            0
        )
        .contains(r#""issues":[]"#));
}
