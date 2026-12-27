//! Actual CLI checks for the optional nonempty-inventory CI gate.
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

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-required-{}-{}",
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
    fn unchanged_when_required(&self, args: &[&str], code: i32) {
        let normal = self.run(args, code);
        let with_flag: Vec<_> = args.iter().copied().chain(["--require-assets"]).collect();
        let required = self.run(&with_flag, code);
        if args.contains(&"--html") {
            policy_settings::assert_only_setting_added(
                std::str::from_utf8(&normal.stdout).unwrap(),
                std::str::from_utf8(&required.stdout).unwrap(),
                "--require-assets",
                "Enabled",
            );
        } else {
            assert_eq!(normal.stdout, required.stdout, "{args:?}");
        }
        assert_eq!(normal.stderr, required.stderr, "{args:?}");
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

const GEM: &[u8] = include_bytes!("../examples/demo/clean/gem.png");
const PHOTO: &[u8] = include_bytes!("fixtures/jpeg/orientation-6.jpg");

#[test]
fn completed_empty_inventory_has_only_the_opt_in_root_warning() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    f.put("unrelated/audio.txt", b"not an image");
    f.put("pruned/build/gem.png", GEM);
    f.put("jpeg-only/photo.jpg", PHOTO);
    for root in ["empty", "unrelated", "pruned", "jpeg-only"] {
        let default = f.report(&[root, "--json"], 0);
        assert!(default.contains(r#""assets":[],"issues":[]"#), "{default}");
        let json = f.report(&["scan", "--require-assets", root, "--json"], 1);
        assert!(json.contains(r#""schema_version":1,"complete":true"#));
        assert!(json.contains(r#""assets":[]"#));
        assert_eq!(json.matches(r#""severity":"warning""#).count(), 1);
        assert!(json.contains(r#""code":"ASSET_INVENTORY_EMPTY","path":"","message":"No PNG metadata records were read successfully."#));
        let html = f.report(&[root, "--require-assets", "--html"], 1);
        assert!(html.contains("FINDINGS · review required (exit 1)"));
        assert!(html.contains("ASSET_INVENTORY_EMPTY"));
        assert!(html.contains("(scan root)"));
        let text = f.report(&[root, "--require-assets"], 1);
        assert!(text.contains("warning [ASSET_INVENTORY_EMPTY] (scan root): No PNG metadata records were read successfully."));
        assert!(!text.contains("Incomplete scan."));
    }
    for root in ["empty", "unrelated", "pruned"] {
        let json = f.report(&[root, "--jpeg", "--require-assets", "--json"], 1);
        assert!(json.contains(r#""schema_version":3,"complete":true"#));
        assert_eq!(json.matches("ASSET_INVENTORY_EMPTY").count(), 1);
        assert!(json.contains("No PNG/JPEG metadata records were read successfully."));
    }
}

#[test]
fn valid_metadata_in_selected_scope_makes_the_presence_gate_inert() {
    let f = Fixture::new();
    f.put("png-only/gem.png", GEM);
    f.put("jpeg-only/photo.jpg", PHOTO);
    f.put("mixed/gem.png", GEM);
    f.put("mixed/photo.jpg", PHOTO);
    let files = [
        ("png-only/gem.png", GEM),
        ("jpeg-only/photo.jpg", PHOTO),
        ("mixed/gem.png", GEM),
        ("mixed/photo.jpg", PHOTO),
    ];
    let stamps: Vec<_> = files
        .iter()
        .map(|(path, _)| fs::metadata(f.0.join(path)).unwrap().modified().unwrap())
        .collect();
    for fmt in [&[][..], &["--json"][..], &["--html"][..]] {
        for (root, selection) in [
            ("png-only", &[][..]),
            ("png-only", &["--jpeg"][..]),
            ("jpeg-only", &["--jpeg"][..]),
            ("mixed", &[][..]),
            ("mixed", &["--jpeg"][..]),
        ] {
            let args: Vec<_> = ["scan", root]
                .into_iter()
                .chain(selection.iter().copied())
                .chain(fmt.iter().copied())
                .collect();
            f.unchanged_when_required(&args, 0);
        }
    }
    // A satisfied presence gate does not suppress project-budget findings.
    f.unchanged_when_required(&["mixed", "--jpeg", "--max-image-pixels", "1", "--json"], 1);
    for ((path, bytes), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn malformed_only_inventory_keeps_header_findings_and_adds_presence_warning() {
    let f = Fixture::new();
    f.put("broken/a.png", b"not a PNG");
    f.put("broken/b.jpg", b"not a JPEG");
    for flags in [&[][..], &["--jpeg"][..]] {
        let mut args = vec!["broken", "--json"];
        args.extend_from_slice(flags);
        let normal = f.report(&args, 1);
        assert!(normal.contains("PNG_HEADER_INVALID"));
        assert!(!normal.contains("ASSET_INVENTORY_EMPTY"));
        args.push("--require-assets");
        let req = f.report(&args, 1);
        assert!(req.contains(r#""complete":true"#));
        assert!(req.contains(r#""assets":[]"#));
        assert!(req.contains(r#""code":"PNG_HEADER_INVALID","path":"a.png""#));
        assert_eq!(req.contains("JPEG_HEADER_INVALID"), !flags.is_empty());
        assert_eq!(req.matches("ASSET_INVENTORY_EMPTY").count(), 1);
        assert_eq!(
            req.matches(r#""severity":"warning""#).count(),
            2 + usize::from(!flags.is_empty())
        );
    }
    f.put("broken/gem.png", GEM);
    f.unchanged_when_required(&["broken", "--json", "--jpeg"], 1);
}

#[test]
fn incomplete_or_unreadable_scan_never_asserts_empty_even_with_no_assets_observed() {
    let f = Fixture::new();
    f.put("truncated-root/a.txt", b"one");
    f.put("truncated-root/b.txt", b"two");
    f.put("partial/a.png", GEM);
    f.put("partial/z-child/gem.png", GEM);
    for fmt in [&[][..], &["--json"][..], &["--html"][..]] {
        for scope in [&[][..], &["--jpeg"][..]] {
            for case in [
                &["missing"][..],
                &["truncated-root", "--max-entries", "1"][..],
                &["partial", "--max-entries", "2"][..],
            ] {
                let args: Vec<_> = case
                    .iter()
                    .copied()
                    .chain(scope.iter().copied())
                    .chain(fmt.iter().copied())
                    .collect();
                f.unchanged_when_required(&args, 2);
            }
        }
    }
    let report = f.report(
        &[
            "truncated-root",
            "--max-entries",
            "1",
            "--require-assets",
            "--json",
        ],
        2,
    );
    assert!(report.contains(r#""complete":false"#));
    assert!(report.contains(r#""assets":[]"#));
    assert!(report.contains("SCAN_ENTRY_LIMIT"));
    assert!(!report.contains("ASSET_INVENTORY_EMPTY"));
}

#[test]
fn repeated_flag_rejected_before_scan_and_literal_root_is_preserved() {
    let f = Fixture::new();
    let duplicate = f.run(
        &["missing", "--json", "--require-assets", "--require-assets"],
        2,
    );
    assert!(duplicate.stdout.is_empty());
    assert!(String::from_utf8(duplicate.stderr)
        .unwrap()
        .contains("Duplicate option"));
    f.put("--require-assets/gem.png", GEM);
    let literal = f.report(&["--json", "--", "--require-assets"], 0);
    assert!(literal.contains(r#""path":"gem.png""#));
    assert_eq!(
        literal,
        f.report(&["--require-assets", "--json", "--", "--require-assets"], 0)
    );
}
