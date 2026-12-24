//! Native checks through the actual binary. No browser dependency for basic
//! output/exit/escaping checks; tests/html_report.py exercises real rendering.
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
            let p = std::env::temp_dir().join(format!(
                "asset-doctor-html-{}-{}",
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
    fn run(&self, args: &[&str], code: i32) -> Output {
        let out = Command::new(BIN)
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{args:?}: {out:?}");
        out
    }
    fn html(&self, args: &[&str], code: i32) -> String {
        let out = self.run(args, code);
        assert!(out.stderr.is_empty(), "{:?}", out.stderr);
        let html = String::from_utf8(out.stdout).unwrap();
        assert!(html.starts_with("<!doctype html>"));
        assert!(html.ends_with("</main></body></html>\n"));
        assert!(html.contains(
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
        ));
        assert!(!html.contains(&self.0.display().to_string()));
        html
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn header(w: u32, h: u32) -> Vec<u8> {
    let mut out = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
    out.extend(w.to_be_bytes());
    out.extend(h.to_be_bytes());
    out.extend([8, 6, 0, 0, 0, 0, 0, 0, 0]);
    out
}

#[test]
fn report_statuses_and_sorted_inventory_are_read_only() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    let empty = f.html(&["scan", "assets", "--html"], 0);
    assert!(empty.contains("COMPLETE · no PNG metadata records (exit 0)"));
    assert!(!empty.contains("PASS · no findings"));
    assert!(!empty.contains("<table"));
    for (name, w, h) in [("z.png", 20, 7), ("a.png", 3, 9)] {
        fs::write(root.join(name), header(w, h)).unwrap();
    }
    let before: Vec<_> = ["a.png", "z.png"]
        .iter()
        .map(|name| {
            let path = root.join(name);
            (
                fs::read(&path).unwrap(),
                fs::metadata(path).unwrap().modified().unwrap(),
            )
        })
        .collect();
    let clean = f.html(&["scan", "assets", "--html"], 0);
    assert!(clean.contains("PASS · no findings (exit 0)"));
    assert!(clean.contains("PNG inventory (2)"));
    assert!(clean.contains("3 × 9 px</span><span class=\"number byte-size\">33 bytes</span>"));
    assert!(clean.find("a.png</code>").unwrap() < clean.find("z.png</code>").unwrap());
    assert_eq!(clean, f.html(&["--html", "assets"], 0));
    for (name, (bytes, modified)) in ["a.png", "z.png"].iter().zip(before) {
        let path = root.join(name);
        assert_eq!(fs::read(&path).unwrap(), bytes);
        assert_eq!(fs::metadata(path).unwrap().modified().unwrap(), modified);
    }
    assert_eq!(fs::read_dir(root).unwrap().count(), 2);
    fs::write(f.0.join("assets/bad.png"), b"bad").unwrap();
    let findings = f.html(&["scan", "assets", "--html"], 1);
    assert!(findings.contains("FINDINGS · review required (exit 1)"));
    assert!(findings.contains("PNG_HEADER_INVALID"));
    assert!(findings.contains("bad.png</code>"));
    assert!(findings.contains("Warnings (1)"));
    let incomplete = f.html(&["scan", "assets", "--html", "--max-entries", "1"], 2);
    assert!(incomplete.contains("INCOMPLETE · scan could not finish (exit 2)"));
    assert!(incomplete.contains("SCAN_ENTRY_LIMIT"));
    assert!(incomplete.contains("Observed subset only"));
    assert!(!incomplete.contains("PASS · no findings"));
    let missing = f.html(&["scan", "missing", "--html"], 2);
    assert!(missing.contains("SCAN_FAILED"));
    assert!(missing.contains("(scan root)</code>"));
    assert!(!missing.contains("PASS · no findings"));
}

#[test]
fn format_flags_are_exclusive_and_terminator_remains_literal() {
    let f = Fixture::new();
    for args in [
        &["scan", "missing", "--json", "--html"][..],
        &["scan", "missing", "--html", "--json"][..],
        &["scan", "missing", "--html", "--html"][..],
        &["scan", "missing", "--html", "--unknown"][..],
    ] {
        let out = f.run(args, 2);
        assert!(out.stdout.is_empty());
        assert!(!out.stderr.is_empty());
    }
    fs::create_dir(f.0.join("--html")).unwrap();
    let literal = f.run(&["--", "--html"], 0);
    assert!(String::from_utf8(literal.stdout)
        .unwrap()
        .starts_with("Toris Asset Doctor | local PNG preflight"));
}

#[cfg(unix)]
#[test]
fn markup_in_legal_unix_filename_is_literal_text_in_findings_and_inventory() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("assets")).unwrap();
    let name = "x<svg onload=\"alert(1)\">&'.png";
    fs::write(f.0.join("assets").join(name), header(4097, 1)).unwrap();
    let result = f.html(&["scan", "assets", "--html"], 1);
    let escaped = "x&lt;svg onload=&quot;alert(1)&quot;&gt;&amp;&#39;.png";
    // #3 adds a separate Windows-name warning; that warning, the
    // dimension finding, and the inventory row must all be literal text.
    assert_eq!(result.matches(escaped).count(), 3);
    assert!(result.contains("PNG_PATH_WINDOWS_INCOMPATIBLE"));
    assert!(!result.contains("<svg"));
    assert!(!result.contains("<script"));
    assert!(result.contains("PNG_DIMENSION_LARGE"));
    assert!(result.contains("4097 × 1 px</span>"));
}

#[cfg(unix)]
#[test]
fn invisible_bom_in_literal_filename_is_a_visible_escape() {
    let f = Fixture::new();
    fs::create_dir(f.0.join("assets")).unwrap();
    fs::write(f.0.join("assets/b\u{feff}om.png"), header(1, 1)).unwrap();
    let result = f.html(&["scan", "assets", "--html"], 0);
    assert!(result.contains(r"b\u{feff}om.png</code>"));
    assert!(!result.contains('\u{feff}'));
}

#[test]
fn zero_width_space_positions_disambiguate_literal_paths_without_changing_them() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    // Scan the visually matching names in different fixture roots rather
    // than assuming every native filesystem can distinguish their names.
    for (dir, name, position) in [
        ("first", "he\u{200b}ro.png", 3),
        ("second", "hero\u{200b}.png", 5),
    ] {
        fs::create_dir(f.0.join(dir)).unwrap();
        fs::write(f.0.join(dir).join(name), header(1, 1)).unwrap();
        let result = f.html(&["scan", dir, "--html"], 0);
        assert!(result.contains(&format!(
            r#"<code class="path" dir="ltr">{name}</code><p class="hint path-note"><strong>Path note:</strong> component 1: 1 zero-width space (U+200B) at 1-based scalar position {position}</p>"#
        )));
    }
    let affected = [(
        "🦊\u{200b}\u{200b}.png",
        "component 1: 2 zero-width spaces (U+200B) at 1-based scalar positions 2–3",
    )];
    let ordinary = [
        "hero.png",
        "two words.png",
        "\u{a0}nb\u{a0}.png",
        "👩\u{200d}💻.png",
        "فارسی\u{200c}نام.png",
        "x\u{301}.png",
        "✦\u{fe0f}.png",
    ];
    for name in affected.iter().map(|(name, _)| *name).chain(ordinary) {
        fs::write(root.join(name), header(1, 1)).unwrap();
    }
    fs::write(root.join("bad\u{200b}.png"), b"bad").unwrap();
    let result = f.html(&["scan", "assets", "--html"], 1);
    let note_start = r#"<p class="hint path-note"><strong>Path note:</strong> "#;
    for (name, note) in affected {
        let code = format!(r#"<code class="path" dir="ltr">{name}</code>"#);
        assert!(result.contains(&format!("{code}{note_start}{note}</p>")));
    }
    for name in ordinary {
        let code = format!(r#"<code class="path" dir="ltr">{name}</code>"#);
        assert!(result.contains(&code));
        assert!(!result.contains(&format!("{code}{note_start}")));
    }
    let bad_note = format!(
        r#"<code class="path" dir="ltr">bad{}.png</code>{note_start}component 1: 1 zero-width space (U+200B) at 1-based scalar position 4</p>"#,
        '\u{200b}'
    );
    assert!(result.contains(&bad_note));
    assert_eq!(result.matches(note_start).count(), 2);
    assert!(result.contains("Warnings (1)"));
    assert!(result.contains("PNG_HEADER_INVALID"));
    for args in [&["scan", "assets"][..], &["scan", "assets", "--json"][..]] {
        let output = f.run(args, 1);
        assert!(!String::from_utf8(output.stdout)
            .unwrap()
            .contains("Path note"));
    }
    let missing = f.html(&["scan", "missing", "--html"], 2);
    assert!(!missing.contains(note_start));
}

#[cfg(unix)]
#[test]
fn ascii_edge_space_notes_count_each_component_without_inventing_findings() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    for (name, note) in [
        (
            "  /tile.png",
            "component 1: entire component is 2 ASCII spaces (U+0020)",
        ),
        (
            " folder / leading.png",
            "component 1: 1 leading ASCII space (U+0020), 1 trailing ASCII space (U+0020); component 2: 1 leading ASCII space (U+0020)",
        ),
        (
            "folder /tile.png",
            "component 1: 1 trailing ASCII space (U+0020)",
        ),
        (
            "trim.png ",
            "component 1: 1 trailing ASCII space (U+0020)",
        ),
    ] {
        let file = root.join(name);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, header(1, 1)).unwrap();
        let html = f.html(&["scan", "assets", "--html"], 1);
        let annotated = format!(
            r#"<code class="path" dir="ltr">{name}</code><p class="hint path-note"><strong>Path note:</strong> {note}</p>"#
        );
        assert_eq!(html.matches(&annotated).count(), if name.ends_with(".png ") { 1 } else { 2 });
    }
    let html = f.html(&["scan", "assets", "--html"], 1);
    assert_eq!(html.matches(r#"<p class="hint path-note">"#).count(), 7);
    assert!(html.contains("Warnings (4)"));
    assert!(html.contains("PNG inventory (3)"));
}

#[test]
fn opted_in_jpeg_paths_use_the_same_literal_path_note() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("he\u{200b}ro.png"), header(1, 1)).unwrap();
    fs::write(
        root.join("photo\u{200b}.JPG"),
        include_bytes!("fixtures/jpeg/baseline-exif.jpg"),
    )
    .unwrap();
    let png_only = f.html(&["scan", "assets", "--html"], 0);
    let note_start = r#"<p class="hint path-note"><strong>Path note:</strong> "#;
    assert_eq!(png_only.matches(note_start).count(), 1);
    assert!(!png_only.contains("photo\u{200b}.JPG"));

    let mixed = f.html(&["scan", "assets", "--jpeg", "--html"], 0);
    let jpeg_note = format!(
        r#"<code class="path" dir="ltr">photo{}.JPG</code>{note_start}component 1: 1 zero-width space (U+200B) at 1-based scalar position 6</p>"#,
        '\u{200b}'
    );
    assert!(mixed.contains(&jpeg_note));
    assert!(mixed.contains("PNG/JPEG inventory (2)"));
    assert!(mixed.contains(r#"<span class="badge format">JPEG</span>"#));
    assert!(mixed.contains(r#"<span class="badge format">PNG</span>"#));
    assert_eq!(mixed.matches(note_start).count(), 2);
    let json = f.run(&["scan", "assets", "--jpeg", "--json"], 0);
    let json = String::from_utf8(json.stdout).unwrap();
    assert!(json.contains(r#""schema_version":3"#));
    assert!(!json.contains("Path note"));
}
