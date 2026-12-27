//! Actual CLI tests for the optional ASCII lowercase relative path policy.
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
const FLAG: &str = "--lowercase-paths";
const CODE: &str = "PATH_ASCII_UPPERCASE";

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        loop {
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-lowercase-paths-{}-{}",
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
fn selected_paths_check_directory_filename_extension_once_and_ignore_root_name() {
    let f = Fixture::new();
    let files = [
        ("Root UPPER/UI/item.png", PNG),
        ("Root UPPER/icon.PNG", PNG),
        ("Root UPPER/Hero.png", PNG),
        ("Root UPPER/lower.png", PNG),
        ("Root UPPER/Ω/Ж.png", PNG),
        ("Root UPPER/photo.JPG", JPEG),
        ("Root UPPER/photo-lower.jpg", JPEG),
        ("Root UPPER/Sprites/atlas.webp", WEBP),
        ("Root UPPER/atlas-lower.webp", WEBP),
        ("Root UPPER/build/PRUNED.PNG", PNG),
        ("Root UPPER/NOTES.TXT", PNG),
    ];
    for (path, bytes) in files {
        f.put(path, bytes);
    }
    let stamps: Vec<_> = files
        .iter()
        .map(|(path, _)| fs::metadata(f.0.join(path)).unwrap().modified().unwrap())
        .collect();
    for (scope, jpeg, webp, schema) in [
        (&[][..], false, false, 1),
        (&["--jpeg"][..], true, false, 3),
        (&["--webp"][..], false, true, 4),
        (&["--jpeg", "--webp"][..], true, true, 4),
    ] {
        let args: Vec<_> = ["Root UPPER", "--json"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let before = f.report(&args, 0);
        let chosen: Vec<_> = args.iter().copied().chain([FLAG]).collect();
        let json = f.report(&chosen, 1);
        assert!(json.contains(&format!(r#""schema_version":{schema},"complete":true"#)));
        assert_eq!(
            json.split_once(r#"],"issues":["#).unwrap().0,
            before.split_once(r#"],"issues":["#).unwrap().0
        );
        assert_eq!(
            json.matches(CODE).count(),
            3 + usize::from(jpeg) + usize::from(webp)
        );
        for path in ["UI/item.png", "icon.PNG", "Hero.png"] {
            assert!(json.contains(&format!(r#""code":"PNG_{CODE}","path":"{path}""#)));
        }
        assert_eq!(
            json.contains(&format!(r#""code":"JPEG_{CODE}","path":"photo.JPG""#)),
            jpeg
        );
        assert_eq!(
            json.contains(&format!(
                r#""code":"WEBP_{CODE}","path":"Sprites/atlas.webp""#
            )),
            webp
        );
        assert!(!json.contains("Root UPPER") && !json.contains("PATH_CASE_COLLISION"));
        assert!(!before.contains(CODE));
    }
    let text = f.report(&["Root UPPER", FLAG, "--jpeg", "--webp"], 1);
    assert!(text.contains("warning [PNG_PATH_ASCII_UPPERCASE] UI/item.png: Relative PNG path"));
    let summary = f.report(&["Root UPPER", FLAG, "--jpeg", "--webp", "--summary"], 1);
    for (format, count) in [("PNG", 3), ("JPEG", 1), ("WEBP", 1)] {
        assert!(summary.contains(&format!("{format}_{CODE}: {count}\n")));
    }
    let html = f.report(&["Root UPPER", FLAG, "--jpeg", "--webp", "--html"], 1);
    assert_eq!(
        html.matches(r#"<code class="issue-code">PNG_PATH_ASCII_UPPERCASE</code>"#)
            .count(),
        3
    );
    assert!(html.contains(r#"<dt><code>WEBP_PATH_ASCII_UPPERCASE</code></dt><dd class="number finding-code-count">1</dd>"#));
    assert!(html.contains(
        r#"<code>--lowercase-paths</code></th><td class="metadata-value"><code>Enabled</code>"#
    ));
    for ((path, bytes), stamp) in files.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(&path).unwrap().modified().unwrap(), stamp);
    }
}

#[test]
fn passing_relative_paths_keep_previous_outputs_except_optional_html_row() {
    let f = Fixture::new();
    f.put("UPPER/hero.png", PNG);
    f.put("UPPER/Ω/Ж.png", PNG);
    f.put("UPPER/foo.jpg", JPEG);
    f.put("UPPER/foo.webp", WEBP);
    for format in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--html"][..],
    ] {
        for extras in [
            &[][..],
            &["--jpeg"][..],
            &["--webp"][..],
            &["--jpeg", "--webp", "--max-assets", "4"][..],
        ] {
            let args: Vec<_> = ["UPPER"]
                .into_iter()
                .chain(format.iter().copied())
                .chain(extras.iter().copied())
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

#[test]
fn case_collisions_are_independent_and_respect_actual_filesystem_names() {
    let f = Fixture::new();
    f.put("case/A.png", PNG);
    f.put("case/a.png", PNG);
    let paths: Vec<_> = fs::read_dir(f.0.join("case"))
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    let uppercase = paths
        .iter()
        .filter(|s| s.bytes().any(|b| b.is_ascii_uppercase()))
        .count();
    let collisions = if paths.len() == 2 { 2 } else { 0 };
    let before = f.report(&["case", "--json"], i32::from(collisions > 0));
    let after = f.report(
        &["case", FLAG, "--json"],
        i32::from(uppercase + collisions > 0),
    );
    assert_eq!(after.matches(CODE).count(), uppercase);
    assert_eq!(after.matches("PNG_PATH_CASE_COLLISION").count(), collisions);
    assert_eq!(
        before.matches("PNG_PATH_CASE_COLLISION").count(),
        collisions
    );
    assert_eq!(
        before.split_once(r#"],"issues":["#).unwrap().0,
        after.split_once(r#"],"issues":["#).unwrap().0
    );
}

#[test]
fn invalid_unselected_skipped_and_incomplete_records_obey_existing_scope() {
    let f = Fixture::new();
    f.put("broken/INVALID.PNG", b"not PNG");
    f.put("broken/INVALID.JPG", b"not JPEG");
    f.put("broken/ANIMATED.WEBP", ANIMATED);
    for scope in [&[][..], &["--jpeg", "--webp"][..]] {
        let args: Vec<_> = ["broken", "--json", "--require-assets"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let chosen: Vec<_> = args.iter().copied().chain([FLAG]).collect();
        assert_eq!(f.report(&args, 1), f.report(&chosen, 1));
    }
    f.put("partial/A.png", PNG);
    f.put("partial/z-child/B.png", PNG);
    let report = f.report(
        &[
            "partial",
            "--max-entries",
            "2",
            FLAG,
            "--min-assets",
            "2",
            "--max-total-image-pixels",
            "1",
            "--json",
        ],
        2,
    );
    assert!(
        report.contains(r#""complete":false"#)
            && report.contains(r#""code":"PNG_PATH_ASCII_UPPERCASE","path":"A.png""#)
    );
    assert_eq!(report.matches(CODE).count(), 1);
    assert!(
        !report.contains("ASSET_INVENTORY_SMALL")
            && !report.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE")
    );
    let empty_subset = f.report(&["partial", "--max-entries", "1", FLAG, "--json"], 2);
    assert!(!empty_subset.contains(CODE));
    assert_eq!(
        f.report(&["missing", FLAG, "--json"], 2),
        f.report(&["missing", "--json"], 2)
    );
    fs::create_dir(f.0.join("empty")).unwrap();
    assert_eq!(
        f.report(&["empty", FLAG, "--json"], 0),
        f.report(&["empty", "--json"], 0)
    );
}

#[test]
fn flag_value_free_duplicate_rejected_and_literal_root_preserved() {
    let f = Fixture::new();
    for (args, message) in [
        (&["missing", FLAG, FLAG, "--json"][..], "Duplicate option"),
        (
            &["missing", "--lowercase-paths=true", "--json"][..],
            "Unknown option",
        ),
        (
            &[FLAG, "true", "missing", "--json"][..],
            "Choose one root folder",
        ),
    ] {
        let bad = f.run(args, 2);
        assert!(bad.stdout.is_empty() && String::from_utf8(bad.stderr).unwrap().contains(message));
    }
    f.put("--lowercase-paths/A.png", PNG);
    assert!(!f.report(&["--json", "--", FLAG], 0).contains(CODE));
    let report = f.report(&[FLAG, "--max-edge-pixels", "1", "--json", "--", FLAG], 1);
    assert_eq!(report.matches(CODE).count(), 1);
    assert_eq!(report.matches("PNG_DIMENSION_LARGE").count(), 1);
}

#[test]
fn dimensions_groups_preserved_while_naming_changes_finding_totals_and_exit_status() {
    let f = Fixture::new();
    f.put("mixed/A.png", PNG);
    f.put("mixed/b.png", PNG);
    f.put("mixed/C.JPG", JPEG);
    f.put("mixed/Atlas.webp", WEBP);
    for (scope, count) in [
        (&[][..], 1),
        (&["--jpeg"][..], 2),
        (&["--webp"][..], 2),
        (&["--jpeg", "--webp"][..], 3),
    ] {
        let args: Vec<_> = ["mixed", "--dimensions"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        let old = f.report(&args, 0);
        let chosen: Vec<_> = args.iter().copied().chain([FLAG]).collect();
        let report = f.report(&chosen, 1);
        assert_eq!(
            report,
            old.replace(
                "0 error(s), 0 warning(s)",
                &format!("0 error(s), {count} warning(s)")
            )
        );
        assert!(report.contains("Encoded dimensions by format"));
        assert!(!report.contains("A.png") && !report.contains("C.JPG") && !report.contains(CODE));
        let reordered: Vec<_> = [FLAG, "--dimensions", "mixed"]
            .into_iter()
            .chain(scope.iter().copied())
            .collect();
        assert_eq!(report, f.report(&reordered, 1));
    }
    f.put("partial/A.png", PNG);
    f.put("partial/z-child/B.png", PNG);
    let args = ["partial", "--max-entries", "2", "--dimensions"];
    let old = f.report(&args, 2);
    let chosen: Vec<_> = args.into_iter().chain([FLAG]).collect();
    let report = f.report(&chosen, 2);
    assert!(report.contains("Status: incomplete"));
    assert_eq!(
        report,
        old.replace("1 error(s), 0 warning(s)", "1 error(s), 1 warning(s)")
    );
}
