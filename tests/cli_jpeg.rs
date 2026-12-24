//! Actual native command tests independent of the Python release-contract
//! and browser tests. Header-only controls are not decodable images.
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
            let p = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-jpeg-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            match fs::create_dir(&p) {
                Ok(()) => return Self(p),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("fixture: {e}"),
            }
        }
    }
    fn put(&self, path: &str, bytes: &[u8]) {
        let path = self.0.join(path);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, bytes).unwrap();
    }
    fn run(&self, args: &[&str], code: i32) -> Output {
        let out = Command::new(BIN)
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
        out
    }
    fn report(&self, args: &[&str], code: i32) -> String {
        let out = self.run(args, code);
        assert!(out.stderr.is_empty(), "{:?}", out.stderr);
        let text = String::from_utf8(out.stdout).unwrap();
        assert!(!text.contains(&self.0.display().to_string()));
        text
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn jpeg_header(width: u16, height: u16) -> Vec<u8> {
    let mut data = vec![0xff, 0xd8, 0xff, 0xc0, 0, 11, 8];
    data.extend(height.to_be_bytes());
    data.extend(width.to_be_bytes());
    data.extend([1, 1, 0x11, 0]);
    data
}

fn png_header() -> Vec<u8> {
    let mut data = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    data.extend(2_u32.to_be_bytes());
    data.extend(3_u32.to_be_bytes());
    data.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    data
}

#[test]
fn real_orientation_controls_and_png_have_explicit_mixed_metadata_only_when_selected() {
    let f = Fixture::new();
    let fixtures = [
        (
            "assets/region1.JpG",
            include_bytes!("fixtures/jpeg/orientation-1.jpg").as_slice(),
        ),
        (
            "assets/region6.JPEG",
            include_bytes!("fixtures/jpeg/orientation-6.jpg").as_slice(),
        ),
    ];
    let mut stamps = Vec::new();
    for (path, bytes) in fixtures {
        f.put(path, bytes);
        stamps.push(fs::metadata(f.0.join(path)).unwrap().modified().unwrap());
    }
    let png = png_header();
    f.put("assets/tile.png", &png);
    f.put("assets/ignore.jpg.txt", b"bad");
    let old = f.report(&["scan", "assets", "--json"], 0);
    assert!(old.contains(r#""schema_version":1"#));
    assert!(!old.contains(r#""format""#));
    assert!(!old.contains("region1"));
    let mixed = f.report(&["scan", "assets", "--json", "--jpeg"], 0);
    assert!(mixed.contains(r#""schema_version":3"#));
    assert!(mixed.contains(r#"{"path":"tile.png","format":"png","width":2,"height":3,"bytes":33}"#));
    for (path, bytes) in fixtures {
        let name = path.strip_prefix("assets/").unwrap();
        let asset = format!(
            r#"{{"path":"{name}","format":"jpeg","width":1200,"height":800,"bytes":{}}}"#,
            bytes.len()
        );
        assert!(mixed.contains(&asset), "{asset}: {mixed}");
    }
    assert!(!mixed.contains("ignore.jpg.txt"));
    assert_eq!(mixed, f.report(&["--jpeg", "--json", "assets"], 0));
    let html = f.report(&["assets", "--jpeg", "--html"], 0);
    assert!(html.contains("PNG/JPEG metadata inventory"));
    assert!(html.contains("EXIF orientation is not applied"));
    assert_eq!(
        html.matches(r#"<span class="badge format">JPEG</span>"#)
            .count(),
        2
    );
    assert_eq!(
        html.matches(r#"<span class="badge format">PNG</span>"#)
            .count(),
        1
    );
    assert_eq!(html.matches("1200 × 800 px").count(), 2);
    let plain = f.report(&["assets", "--jpeg"], 0);
    assert!(plain.contains("PNG/JPEG metadata record(s)."));
    assert!(plain.contains("EXIF orientation is not applied"));
    for ((path, bytes), stamp) in fixtures.into_iter().zip(stamps) {
        let path = f.0.join(path);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(path).unwrap().modified().unwrap(), stamp);
    }
    assert_eq!(fs::read(f.0.join("assets/tile.png")).unwrap(), png);
}

#[test]
fn default_thresholds_and_unsupported_headers_are_distinct_from_limits() {
    let f = Fixture::new();
    f.put("assets/equal.jpg", &jpeg_header(4096, 4096));
    f.put("assets/big.jpeg", &jpeg_header(4097, 1));
    f.put("assets/truncated.jpg", b"\xff\xd8\xff\xc0");
    f.put("assets/deferred.jpg", &jpeg_header(1, 0));
    let mut exact = jpeg_header(1, 1);
    exact.resize(8 * 1024 * 1024, 0);
    f.put("assets/exact.jpg", &exact);
    exact.push(0);
    f.put("assets/over.jpg", &exact);
    let complete = f.report(&["assets", "--jpeg", "--json"], 1);
    assert!(complete.contains(r#""complete":true"#));
    for (name, code) in [
        ("big.jpeg", "JPEG_DIMENSION_LARGE"),
        ("truncated.jpg", "JPEG_HEADER_INVALID"),
        ("deferred.jpg", "JPEG_HEADER_UNSUPPORTED"),
        ("over.jpg", "JPEG_FILE_LARGE"),
    ] {
        assert!(complete.contains(&format!(r#""code":"{code}","path":"{name}""#)));
    }
    assert_eq!(complete.matches(r#""severity":"warning""#).count(), 4);
    let mut cap = vec![0xff, 0xd8];
    cap.resize(2 + 4097, 0xff);
    cap.extend(&jpeg_header(1, 1)[2..]);
    f.put("assets/capped.jpg", &cap);
    let incomplete = f.report(&["assets", "--jpeg", "--json"], 2);
    assert!(incomplete.contains(r#""complete":false"#));
    assert!(
        incomplete.contains(r#""severity":"error","code":"JPEG_HEADER_LIMIT","path":"capped.jpg""#)
    );
    assert!(!incomplete.contains(r#""path":"capped.jpg","format":"jpeg""#));
}

#[test]
fn empty_partial_and_missing_scans_keep_selected_schema_and_scope() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("empty")).unwrap();
    let empty = f.report(&["empty", "--json", "--jpeg"], 0);
    assert_eq!(
        empty,
        "{\"schema_version\":3,\"complete\":true,\"entries_seen\":0,\"assets\":[],\"issues\":[]}\n"
    );
    assert!(f
        .report(&["empty", "--html", "--jpeg"], 0)
        .contains("COMPLETE · no PNG/JPEG metadata records (exit 0)"));
    let missing = f.report(&["missing", "--json", "--jpeg"], 2);
    assert!(missing.contains(r#""schema_version":3,"complete":false,"entries_seen":0,"assets":[]"#));
    assert!(missing.contains(r#""code":"SCAN_FAILED""#));
    assert!(f
        .report(&["missing", "--html", "--jpeg"], 2)
        .contains("PNG/JPEG metadata below describe only the observed subset"));
    f.put("partial/a.jpg", &jpeg_header(1, 2));
    f.put("partial/z/b.jpg", &jpeg_header(3, 4));
    let partial = f.report(&["partial", "--jpeg", "--json", "--max-entries", "2"], 2);
    assert!(partial.contains(r#""schema_version":3,"complete":false"#));
    assert!(partial.contains(r#""path":"a.jpg","format":"jpeg","width":1,"height":2"#));
    assert!(partial.contains(r#""code":"SCAN_ENTRY_LIMIT""#));
    assert!(!partial.contains("z/b.jpg"));
}

#[test]
fn incompatible_flags_fail_before_scan_and_literal_terminator_remains_a_path() {
    let f = Fixture::new();
    for args in [
        &["missing", "--jpeg", "--duplicates", "--json"][..],
        &["missing", "--duplicates", "--jpeg", "--json"][..],
        &["missing", "--jpeg", "--jpeg", "--json"][..],
        &["missing", "--jpeg", "--json", "--html"][..],
        &["missing", "--jpeg", "--html", "--json"][..],
    ] {
        let out = f.run(args, 2);
        assert!(out.stdout.is_empty());
        assert!(!out.stderr.is_empty());
        assert!(!String::from_utf8(out.stderr)
            .unwrap()
            .contains("requested project"));
    }
    f.put("--jpeg/a.jpg", &jpeg_header(1, 2));
    let literal = f.report(&["--json", "--", "--jpeg"], 0);
    assert!(literal.contains(r#""schema_version":1"#));
    assert!(literal.contains(r#""assets":[]"#));
    let help = f.report(&["--help"], 0);
    assert!(
        help.contains("schema v3")
            && help.contains("not EXIF-oriented")
            && help.contains("docs/JPEG.md")
    );
}

#[cfg(unix)]
#[test]
fn jpeg_path_warnings_are_opt_in_and_html_stays_literal() {
    let f = Fixture::new();
    let name = "bad<svg onload=\"alert(1)\">&'.jpg";
    f.put(&format!("assets/{name}"), &jpeg_header(4097, 1));
    f.put("assets/CON.jpeg", &jpeg_header(1, 1));
    f.put("assets/trimmed.JPG.", b"not a literal extension");
    f.put("assets/b\u{feff}om.jpg", &jpeg_header(1, 1));
    let plain = f.report(&["assets", "--json"], 0);
    assert!(plain.contains(r#""assets":[],"issues":[]"#));
    let mixed = f.report(&["assets", "--jpeg", "--json"], 1);
    assert!(mixed.contains("JPEG_PATH_WINDOWS_INCOMPATIBLE"));
    assert!(!mixed.contains(r#""path":"trimmed.JPG.","format":"jpeg""#));
    let html = f.report(&["assets", "--jpeg", "--html"], 1);
    let escaped = "bad&lt;svg onload=&quot;alert(1)&quot;&gt;&amp;&#39;.jpg";
    assert_eq!(html.matches(escaped).count(), 3);
    assert!(!html.contains("<svg"));
    assert!(html.contains(r"b\u{feff}om.jpg"));
    assert!(!html.contains('\u{feff}'));
}
