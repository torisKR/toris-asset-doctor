//! Exercise the real command-line binary on disposable, synthetic assets.
//! No external image, third-party crate, global install or elevated rights needed.
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
    sync::atomic::{AtomicUsize, Ordering},
    time::SystemTime,
};

static NEXT: AtomicUsize = AtomicUsize::new(0);
const BIN: &str = env!("CARGO_BIN_EXE_toris-asset-doctor");

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        let parent = std::env::temp_dir();
        assert!(
            parent.is_absolute(),
            "a user-owned absolute temp directory is required"
        );
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = parent.join(format!("toris-asset-doctor-qa-{}-{id}", std::process::id()));
            match fs::create_dir(&path) {
                Ok(()) => return Self(path),
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(e) => panic!("create isolated test root: {e}"),
            }
        }
    }
    fn write(&self, rel: &str, bytes: &[u8]) {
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
    fn report(&self, extra: &[&str], code: i32) -> String {
        let mut args = vec!["scan", "assets", "--json"];
        args.extend_from_slice(extra);
        compact(&self.run(&args, code).stdout)
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

// Normalize JSON syntax whitespace, preserving escaped characters and whitespace
// inside strings. A separate stdlib JSON decoder verifies the full output contract.
fn compact(bytes: &[u8]) -> String {
    let text = std::str::from_utf8(bytes).expect("report must be UTF-8");
    let (mut in_string, mut escape) = (false, false);
    let mut data = String::new();
    for ch in text.chars() {
        if in_string {
            data.push(ch);
            if escape {
                escape = false;
            } else if ch == '\\' {
                escape = true;
            } else if ch == '"' {
                in_string = false;
            }
        } else if !ch.is_ascii_whitespace() {
            data.push(ch);
            in_string = ch == '"';
        }
    }
    assert!(!in_string, "unterminated JSON string: {text}");
    data
}

fn chunk(out: &mut Vec<u8>, tag: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    out.extend_from_slice(tag);
    out.extend_from_slice(data);
    let mut crc = u32::MAX;
    for &byte in tag.iter().chain(data) {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(crc & 1));
        }
    }
    out.extend_from_slice(&(!crc).to_be_bytes());
}
fn header(width: u32, height: u32) -> Vec<u8> {
    let mut out = b"\x89PNG\r\n\x1a\n".to_vec();
    let mut data = vec![];
    data.extend(width.to_be_bytes());
    data.extend(height.to_be_bytes());
    data.extend([8, 6, 0, 0, 0]); // 8-bit RGBA
    chunk(&mut out, b"IHDR", &data);
    out
}
fn png(width: u32, height: u32) -> Vec<u8> {
    // One uncompressed DEFLATE block of transparent, filter-0 scanlines; real
    // IDAT and IEND, not a header masquerading as an independently valid image.
    let n = (1 + width as usize * 4) * height as usize;
    let size = u16::try_from(n).expect("small synthetic fixture");
    let mut zlib = vec![0x78, 0x01, 0x01];
    zlib.extend(size.to_le_bytes());
    zlib.extend((!size).to_le_bytes());
    zlib.resize(zlib.len() + n, 0);
    let adler_zeroes = (((n % 65521) as u32) << 16) | 1;
    zlib.extend(adler_zeroes.to_be_bytes());
    let mut bytes = header(width, height);
    chunk(&mut bytes, b"IDAT", &zlib);
    chunk(&mut bytes, b"IEND", &[]);
    bytes
}

type Snapshot = BTreeMap<PathBuf, (Option<SystemTime>, Option<Vec<u8>>)>;
fn snapshot(root: &Path) -> Snapshot {
    fn visit(root: &Path, dir: &Path, map: &mut Snapshot) {
        for entry in fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            let m = fs::symlink_metadata(&path).unwrap();
            assert!(!m.file_type().is_symlink()); // These snapshot fixtures contain no links.
            map.insert(
                path.strip_prefix(root).unwrap().to_path_buf(),
                (
                    m.modified().ok(),
                    m.is_file().then(|| fs::read(&path).unwrap()),
                ),
            );
            if m.is_dir() {
                visit(root, &path, map);
            }
        }
    }
    let mut result = BTreeMap::new();
    visit(root, root, &mut result);
    result
}

#[test]
fn clean_nested_pngs_are_read_only_relative_and_repeatable() {
    let f = Fixture::new();
    let b = png(3, 2);
    f.write("assets/z/hero.PNG", &b);
    f.write("assets/a/hero.png", &png(1, 4));
    f.write("assets/팀 그림.png", &png(2, 2));
    f.write("assets/notes.txt", b"not a PNG");
    let before = snapshot(&f.0);
    let args = ["scan", "assets", "--json"];
    let a = f.run(&args, 0);
    for _ in 0..3 {
        assert_eq!(f.run(&args, 0).stdout, a.stdout);
    }
    let s = compact(&a.stdout);
    for need in [
        "\"schema_version\":1",
        "\"complete\":true",
        "\"issues\":[]",
        "\"width\":3",
        "\"height\":2",
    ] {
        assert!(s.contains(need), "{s}");
    }
    assert!(s.contains(&format!("\"bytes\":{}", b.len())), "{s}");
    let paths = ["a/hero.png", "z/hero.PNG", "팀 그림.png"];
    let offsets: Vec<_> = paths
        .iter()
        .map(|p| s.find(&format!("\"path\":\"{p}\"")).expect(p))
        .collect();
    assert!(offsets.windows(2).all(|w| w[0] < w[1]), "{s}");
    assert!(
        !s.contains("notes.txt") && !s.contains(&f.0.display().to_string()),
        "{s}"
    );
    let human = f.run(&["scan", "assets"], 0);
    assert!(!human.stdout.is_empty() && human.stdout[0] != b'{');
    assert_eq!(f.run(&["scan", "assets"], 0).stdout, human.stdout);
    assert_eq!(
        snapshot(&f.0),
        before,
        "the scanner wrote into the checkout"
    );
}

#[test]
fn malformed_header_is_an_actionable_completed_finding() {
    let f = Fixture::new();
    f.write("assets/good.png", &png(2, 2));
    f.write("assets/not-image.png", &[b'!'; 33]); // enough bytes, deliberately wrong signature
    let s = f.report(&[], 1);
    for need in [
        "\"complete\":true",
        "\"code\":\"PNG_HEADER_INVALID\"",
        "\"severity\":\"warning\"",
        "\"path\":\"not-image.png\"",
        "\"path\":\"good.png\"",
    ] {
        assert!(s.contains(need), "{s}");
    }
    let human = String::from_utf8(f.run(&["scan", "assets"], 1).stdout).unwrap();
    assert!(human.contains("not-image.png"), "{human}");
}

#[test]
fn dimension_and_file_budgets_are_strictly_greater_than_thresholds() {
    let f = Fixture::new();
    f.write("assets/wide.png", &png(4097, 1));
    f.write("assets/tall.png", &png(1, 4097));
    f.write("assets/just-width.png", &png(4096, 1));
    for (name, length) in [
        ("just-bytes.png", 8 * 1024 * 1024),
        ("over-bytes.png", 8 * 1024 * 1024 + 1),
    ] {
        // Intentional header + sparse payload: the contract is header/metadata
        // preflight, not full-stream validation or decompression.
        let path = f.0.join("assets").join(name);
        fs::write(&path, header(1, 1)).unwrap();
        fs::OpenOptions::new()
            .write(true)
            .open(path)
            .unwrap()
            .set_len(length)
            .unwrap();
    }
    let s = f.report(&[], 1);
    assert!(s.contains("\"complete\":true"), "{s}");
    assert_eq!(
        s.matches("\"code\":\"PNG_DIMENSION_LARGE\"").count(),
        2,
        "{s}"
    );
    assert_eq!(s.matches("\"code\":\"PNG_FILE_LARGE\"").count(), 1, "{s}");
}

#[test]
fn constrained_entry_or_depth_budget_never_looks_clean() {
    let f = Fixture::new();
    for name in ["a", "b", "c", "d", "e"] {
        f.write(&format!("assets/{name}.png"), &png(1, 1));
    }
    f.write("assets/one/two/three/deep.png", &png(1, 1));
    let before = snapshot(&f.0);
    for flags in [["--max-entries", "2"], ["--max-depth", "1"]] {
        let s = f.report(&flags, 2);
        assert!(
            s.contains("\"complete\":false") && s.contains("\"severity\":\"error\""),
            "{s}"
        );
        assert!(!s.contains("one/two/three/deep.png"), "{s}");
    }
    assert_eq!(snapshot(&f.0), before);
}

#[test]
fn bad_flags_or_missing_roots_are_not_misreported_as_clean() {
    let f = Fixture::new();
    f.write("assets/one.png", &png(1, 1));
    for extra in [
        vec!["--typo"],
        vec!["--max-entries", "0"],
        vec!["--max-depth", "33"],
        vec!["--max-entries", "20001"],
        vec!["--max-depth", "not-a-number"],
        vec!["--json", "--json"],
    ] {
        let mut args = vec!["scan", "assets"];
        args.extend(extra);
        let out = f.run(&args, 2);
        assert!(out.stdout.is_empty() && !out.stderr.is_empty(), "{out:?}");
    }
    let out = f.run(&["scan", "missing", "--json"], 2);
    let s = compact(&out.stdout);
    assert!(
        s.contains("\"complete\":false") && s.contains("\"assets\":[]"),
        "{s}"
    );
    assert!(s.contains("\"code\":\"SCAN_FAILED\""), "{s}");
}

#[test]
fn collisions_use_the_entire_relative_path_and_actual_filesystem_case() {
    let f = Fixture::new();
    f.write("assets/Art/hero.png", &png(1, 1));
    f.write("assets/Else/HERO.PNG", &png(1, 1));
    assert!(f.report(&[], 0).contains("\"issues\":[]"));
    // Detect what the actual runner volume can represent, without relabelling
    // a case-insensitive singleton as a successful distinct-file reproduction.
    let partner = f.0.join("assets/Art/HERO.PNG");
    if partner.exists() {
        assert!(!f.report(&[], 0).contains("PNG_PATH_CASE_COLLISION"));
    } else {
        f.write("assets/Art/HERO.PNG", &png(2, 1));
        let s = f.report(&[], 1);
        assert!(s.contains("\"code\":\"PNG_PATH_CASE_COLLISION\""), "{s}");
        assert_eq!(
            s.matches("\"path\":\"Else/HERO.PNG\"").count(),
            1,
            "unrelated same basename collided: {s}"
        );
    }
}

#[cfg(unix)]
#[test]
fn json_escapes_a_unix_quoted_filename_and_flags_windows_portability() {
    let f = Fixture::new();
    f.write("assets/artist's \"hero\".png", &png(2, 1));
    let before = snapshot(&f.0);
    let s = f.report(&[], 1);
    assert!(s.contains(r#""path":"artist's \"hero\".png""#), "{s}");
    assert!(s.contains(r#""complete":true"#));
    assert!(s.contains(r#""code":"PNG_PATH_WINDOWS_INCOMPATIBLE""#));
    assert_eq!(snapshot(&f.0), before);
}

#[test]
fn options_terminator_selects_a_folder_named_like_a_flag() {
    let f = Fixture::new();
    f.write("--json/one.png", &png(1, 1));
    let out = f.run(&["scan", "--json", "--", "--json"], 0);
    assert!(compact(&out.stdout).contains("\"path\":\"one.png\""));
    assert_eq!(out.stdout, f.run(&["--json", "./--json"], 0).stdout);
}

#[test]
fn invalid_ihdr_fields_are_reported_not_returned_as_assets() {
    let f = Fixture::new();
    f.write("assets/good.png", &png(1, 1));
    for (name, width, depth, color, compression, filter, interlace) in [
        ("zero", 0u32, 8, 6, 0, 0, 0),
        ("color", 1, 8, 1, 0, 0, 0),
        ("depth", 1, 1, 6, 0, 0, 0),
        ("compression", 1, 8, 6, 1, 0, 0),
        ("filter", 1, 8, 6, 0, 1, 0),
        ("interlace", 1, 8, 6, 0, 0, 2),
    ] {
        let mut data = Vec::new();
        data.extend(width.to_be_bytes());
        data.extend(1u32.to_be_bytes());
        data.extend([depth, color, compression, filter, interlace]);
        let mut bytes = b"\x89PNG\r\n\x1a\n".to_vec();
        chunk(&mut bytes, b"IHDR", &data);
        f.write(&format!("assets/{name}.png"), &bytes);
    }
    let s = f.report(&[], 1);
    assert!(s.contains("\"complete\":true"), "{s}");
    assert_eq!(
        s.matches("\"code\":\"PNG_HEADER_INVALID\"").count(),
        6,
        "{s}"
    );
    assert_eq!(
        s.matches("\"width\":").count(),
        1,
        "malformed header surfaced in asset inventory: {s}"
    );
}

#[test]
fn common_build_and_vcs_directories_are_pruned_without_opening_their_artwork() {
    let f = Fixture::new();
    f.write("assets/source/ui.PNG", &png(1, 1));
    for dir in [
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "target",
        "build",
        "dist",
        ".gradle",
        "Pods",
        ".dart_tool",
        "DerivedData",
        ".next",
        ".godot",
        ".expo",
    ] {
        f.write(&format!("assets/{dir}/nested/discard.png"), &[0x61; 33]);
    }
    let s = f.report(&[], 0);
    assert!(
        s.contains("\"issues\":[]") && !s.contains("discard.png"),
        "{s}"
    );
    assert_eq!(s.matches("\"width\":").count(), 1);
}

#[cfg(unix)]
#[test]
fn unsupported_literal_backslash_is_not_a_fake_nested_path() {
    let f = Fixture::new();
    f.write("assets/not\\a-folder.png", &png(1, 1));
    let s = f.report(&[], 2);
    assert!(
        s.contains("\"complete\":false") && s.contains("\"code\":\"PATH_UNSUPPORTED\""),
        "{s}"
    );
    assert!(
        s.contains("\"assets\":[]") && !s.contains("\"path\":\"not/a-folder.png\""),
        "{s}"
    );
}

#[cfg(any(unix, windows))]
#[test]
fn linked_directories_are_not_traversed_or_accepted_as_the_scan_root() {
    let f = Fixture::new();
    f.write("outside/previously-unseen.png", &png(1, 1));
    f.write("assets/real.png", &png(1, 1));
    let dest = f.0.join("outside");
    let link = f.0.join("assets/linked");
    #[cfg(unix)]
    std::os::unix::fs::symlink(&dest, &link).unwrap();
    #[cfg(windows)]
    {
        // No Developer Mode or administrator permission is needed for a local
        // NTFS junction. Only these fixed names are passed to cmd, not temp paths.
        f.write("assets/.toris-asset-doctor-junction-fixture-only", b"");
        let out = Command::new("cmd.exe")
            .current_dir(f.0.join("assets"))
            .args([
                "/d",
                "/c",
                "if",
                "exist",
                ".toris-asset-doctor-junction-fixture-only",
                "mklink",
                "/J",
                "linked",
                r"..\outside",
            ])
            .output()
            .unwrap();
        assert!(out.status.success(), "create disposable junction: {out:?}");
        assert!(link.join("previously-unseen.png").is_file());
    }
    let out = Command::new(BIN)
        .current_dir(&f.0)
        .args(["scan", "assets", "--json"])
        .output()
        .unwrap();
    assert!(matches!(out.status.code(), Some(0 | 1)), "{out:?}");
    let s = compact(&out.stdout);
    assert!(
        s.contains("\"path\":\"real.png\"") && !s.contains("previously-unseen.png"),
        "{s}"
    );
    let root = compact(&f.run(&["scan", "assets/linked", "--json"], 2).stdout);
    assert!(
        root.contains("\"complete\":false") && root.contains("\"assets\":[]"),
        "{root}"
    );
    #[cfg(windows)]
    fs::remove_dir(link).unwrap(); // detach the junction only; never walk the target
    assert!(dest.join("previously-unseen.png").is_file());
}

#[cfg(unix)]
#[test]
fn windows_incompatible_png_paths_warn_without_changing_observed_inventory() {
    let f = Fixture::new();
    // Real PNG files and names that a Unix filesystem can represent.
    // A nested device/trailing-dot combination still produces one warning.
    let paths = [
        "CON.png",
        "COM¹.PNG",
        "NUL/hero.png",
        "folder./hero.png",
        "structure /COM1.png",
        "prefix:relative.png",
        "a?.png",
        " leading.png",
        "COM10.png",
        "auxiliary.png",
        ".hidden.png",
        "한글/그림.png",
    ];
    for path in paths {
        f.write(&format!("assets/{path}"), &png(2, 1));
    }
    f.write("assets/PRN.png", b"invalid PNG signature");
    f.write(
        "assets/trailing.PNG ",
        b"not a literal .png extension, do not inspect",
    );
    f.write("assets/dot.png.", b"not a literal .png extension");
    f.write("assets/unrelated?.txt", b"ordinary non-PNG");
    f.write("assets/build/CON.png", &png(3, 2));
    let before = snapshot(&f.0);
    let report = f.report(&[], 1);
    assert!(report.contains(r#""complete":true"#));
    assert_eq!(
        report
            .matches(r#""code":"PNG_PATH_WINDOWS_INCOMPATIBLE""#)
            .count(),
        11
    );
    assert_eq!(report.matches(r#""code":"PNG_HEADER_INVALID""#).count(), 1);
    assert_eq!(report.matches(r#""width":"#).count(), paths.len());
    assert!(report.contains(r#""path":"structure /COM1.png""#));
    assert!(report.contains(r#""path":"prefix:relative.png""#));
    assert!(report.contains(r#""path":"trailing.PNG ""#));
    assert!(report.contains(r#""path":"dot.png.""#));
    assert!(!report.contains("unrelated?.txt") && !report.contains("build/CON.png"));
    assert!(!report.contains(&f.0.display().to_string()));
    let text = String::from_utf8(f.run(&["scan", "assets"], 1).stdout).unwrap();
    assert_eq!(text.matches("[PNG_PATH_WINDOWS_INCOMPATIBLE]").count(), 11);
    assert_eq!(snapshot(&f.0), before);
}
