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

#[test]
fn configured_settings_are_conditional_and_use_typed_effective_values() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    fs::write(root.join("tile.png"), header(32, 16)).unwrap();
    let default = f.html(&["scan", "assets", "--html"], 0);
    assert!(!default.contains("Configured scan settings"));
    assert_eq!(
        default,
        f.html(
            &[
                "scan",
                "assets",
                "--html",
                "--max-entries",
                "020000",
                "--max-depth",
                "032",
                "--max-edge-pixels",
                "04096",
                "--max-file-bytes",
                "08388608"
            ],
            0
        )
    );
    let flags = [
        "scan",
        "assets",
        "--min-edge-pixels",
        "016",
        "--max-file-bytes",
        "033",
        "--max-total-file-bytes",
        "0033",
        "--aspect-ratio",
        "04:02",
        "--exact-dimensions",
        "032x016",
        "--require-assets",
    ];
    let html_args: Vec<_> = flags.into_iter().chain(["--html"]).collect();
    let html = f.html(&html_args, 0);
    let settings = html
        .split_once(r#"<section class="panel policy-settings""#)
        .unwrap()
        .1
        .split_once("</section>")
        .unwrap()
        .0;
    assert!(settings.contains("Configured scan settings"));
    for (name, value) in [
        ("--max-entries", "20000"),
        ("--max-depth", "32"),
        ("--max-edge-pixels", "4096"),
        ("--max-file-bytes", "33"),
        ("--min-edge-pixels", "16"),
        ("--max-total-file-bytes", "33"),
        ("--aspect-ratio", "4:2"),
        ("--exact-dimensions", "32x16"),
        ("--require-assets", "Enabled"),
    ] {
        assert!(
            settings.contains(&format!(
                r#"<th scope="row"><code>{name}</code></th><td class="metadata-value"><code>{value}</code></td>"#
            )),
            "{name}={value}: {settings}"
        );
    }
    assert!(!settings.contains("--max-image-pixels"));
    assert!(!settings.contains("--dimension-multiple"));
    assert!(!settings.contains("tile.png"));
    assert!(!settings.contains("assets/"));
    for extra in [&[][..], &["--json"][..]] {
        let args: Vec<_> = flags.into_iter().chain(extra.iter().copied()).collect();
        let result = String::from_utf8(f.run(&args, 0).stdout).unwrap();
        assert!(!result.contains("Configured scan settings"));
        assert!(!result.contains("policy-settings"));
    }
}

#[test]
fn finding_code_shortcut_is_html_only_and_exists_only_with_findings() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    let shortcut = r##"<a class="finding-code-jump" href="#finding-code-title">Finding codes</a>"##;
    let target = r#"<h3 id="finding-code-title" tabindex="-1">Observed findings by code</h3>"#;

    let empty = f.html(&["scan", "assets", "--html"], 0);
    fs::write(root.join("valid.png"), header(16, 16)).unwrap();
    let clean = f.html(&["scan", "assets", "--html"], 0);
    for html in [empty, clean] {
        assert!(!html.contains(shortcut));
        assert!(!html.contains(target));
    }
    fs::write(root.join("bad.png"), b"bad").unwrap();
    for (name, code) in [("assets", 1), ("missing", 2)] {
        let html = f.html(&["scan", name, "--html"], code);
        assert_eq!(html.matches(shortcut).count(), 1);
        assert_eq!(html.matches(target).count(), 1);
        let nav = html
            .split_once(r#"<nav class="jump" aria-label="Report sections">"#)
            .unwrap()
            .1
            .split_once("</nav>")
            .unwrap()
            .0;
        let anchors: Vec<_> = nav
            .split(r#"href=""#)
            .skip(1)
            .map(|rest| rest.split_once('"').unwrap().0)
            .collect();
        assert_eq!(
            anchors,
            [
                "#error-findings",
                "#warning-findings",
                "#inventory",
                "#finding-code-title"
            ]
        );
        for args in [&["scan", name][..], &["scan", name, "--json"][..]] {
            let output = String::from_utf8(f.run(args, code).stdout).unwrap();
            assert!(!output.contains("Finding codes"));
            assert!(!output.contains("finding-code-title"));
        }
    }
}

#[test]
fn long_section_return_links_are_independent_and_html_only() {
    let f = Fixture::new();
    let link =
        r##"<p class="section-return"><a href="#report-title">Back to report summary</a></p>"##;
    for (name, inventory, errors, extra_warning, expected) in [
        ("short", 19, 19, false, (0, 0, 0)),
        ("warnings-only", 19, 19, true, (0, 1, 0)),
        ("long", 20, 20, false, (1, 1, 1)),
        ("longer", 21, 21, false, (1, 1, 1)),
    ] {
        let root = f.0.join(name);
        fs::create_dir(&root).unwrap();
        for i in 0..inventory {
            fs::write(root.join(format!("texture-{i:02}.png")), header(4097, 1)).unwrap();
        }
        for i in 0..errors {
            // Actual JPEG header cap creates an incomplete/error finding.
            let mut capped = b"\xff\xd8".to_vec();
            capped.extend([0xff; 4097]);
            capped.extend_from_slice(&include_bytes!("fixtures/jpeg/baseline-exif.jpg")[2..]);
            fs::write(root.join(format!("capped-{i:02}.jpg")), capped).unwrap();
        }
        if extra_warning {
            fs::write(root.join("bad.png"), b"bad").unwrap();
        }
        let result = f.html(&["scan", name, "--jpeg", "--html"], 2);
        assert!(result.contains(r#"<h1 id="report-title" tabindex="-1">"#));
        let error_group = result
            .split_once(r#"id="error-findings""#)
            .unwrap()
            .1
            .split_once("</details>")
            .unwrap()
            .0;
        let warning_group = result
            .split_once(r#"id="warning-findings""#)
            .unwrap()
            .1
            .split_once("</details>")
            .unwrap()
            .0;
        let inventory_group = result
            .split_once(r#"class="inventory-details""#)
            .unwrap()
            .1
            .split_once("</details>")
            .unwrap()
            .0;
        for (group, count) in [
            (error_group, expected.0),
            (warning_group, expected.1),
            (inventory_group, expected.2),
        ] {
            assert_eq!(group.matches(link).count(), count);
            if count == 1 {
                assert!(group.trim_end().ends_with(link));
            }
        }
        for args in [
            &["scan", name, "--jpeg"][..],
            &["scan", name, "--jpeg", "--json"][..],
        ] {
            let output = f.run(args, 2);
            assert!(!String::from_utf8(output.stdout)
                .unwrap()
                .contains("Back to report summary"));
        }
    }
}

#[test]
fn rankings_are_bounded_metric_specific_and_preserve_observed_inventory() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    let files = [
        ("a-low.png", 1, 1, 81),
        ("b-tie.png", 2, 3, 100),
        ("c-tie.png", 3, 2, 100),
        ("d-large-area.png", 2147483647, 2147483647, 33),
        ("e-larger-byte.png", 4, 4, 1000),
        ("f-second-area.png", 1000, 1000, 50),
        ("g-small.png", 3, 3, 33),
    ];
    let put_file = |(name, w, h, bytes)| {
        let mut payload = header(w, h);
        payload.resize(bytes, 0);
        fs::write(root.join(name), &payload).unwrap();
    };
    for &file in &files[..5] {
        put_file(file);
    }
    let small = f.html(&["scan", "assets", "--html"], 1);
    assert!(!small.contains(r#"class="rank-details""#));
    assert!(!small.contains(r#"class="hint rank-context""#));
    assert!(!small.contains("inventory-row-"));
    assert!(!small.contains("rank-link"));
    for &file in &files[5..] {
        put_file(file);
    }
    let result = f.html(&["scan", "assets", "--html"], 1);
    let list = |id: &str| {
        result
            .split_once(id)
            .unwrap()
            .1
            .split_once("</ol>")
            .unwrap()
            .0
    };
    let check = |list: &str, expected: &[&str]| {
        assert_eq!(list.matches("<li>").count(), expected.len());
        let paths: Vec<_> = list
            .split(r#"<code class="path" dir="ltr">"#)
            .skip(1)
            .map(|rest| rest.split_once("</code>").unwrap().0)
            .collect();
        assert_eq!(paths, expected);
    };
    let bytes = list(r#"id="largest-files-title""#);
    let pixels = list(r#"id="largest-areas-title""#);
    check(
        bytes,
        &[
            "e-larger-byte.png",
            "b-tie.png",
            "c-tie.png",
            "a-low.png",
            "f-second-area.png",
        ],
    );
    check(
        pixels,
        &[
            "d-large-area.png",
            "f-second-area.png",
            "e-larger-byte.png",
            "g-small.png",
            "b-tie.png",
        ],
    );
    let targets = |list: &str| -> Vec<usize> {
        list.split(r##"href="#inventory-row-"##)
            .skip(1)
            .map(|rest| rest.split_once('"').unwrap().0.parse().unwrap())
            .collect()
    };
    assert_eq!(targets(bytes), [5, 2, 3, 1, 6]);
    assert_eq!(targets(pixels), [4, 6, 5, 7, 2]);
    assert!(pixels.contains("4611686014132420609 pixels (2147483647 × 2147483647 px)"));
    assert!(bytes.contains("1000 bytes"));
    // Both lists show their other metadata value without changing order.
    let contexts = |list: &str| -> Vec<String> {
        list.split(r#"<p class="hint rank-context">"#)
            .skip(1)
            .map(|rest| rest.split_once("</p>").unwrap().0.to_owned())
            .collect()
    };
    assert_eq!(
        contexts(bytes),
        [
            r#"Encoded dimensions: <span class="number">4 × 4 px (16 pixels)</span>"#,
            r#"Encoded dimensions: <span class="number">2 × 3 px (6 pixels)</span>"#,
            r#"Encoded dimensions: <span class="number">3 × 2 px (6 pixels)</span>"#,
            r#"Encoded dimensions: <span class="number">1 × 1 px (1 pixel)</span>"#,
            r#"Encoded dimensions: <span class="number">1000 × 1000 px (1000000 pixels)</span>"#,
        ]
    );
    assert_eq!(
        contexts(pixels),
        [
            r#"File size: <span class="number">33 bytes</span>"#,
            r#"File size: <span class="number">50 bytes</span>"#,
            r#"File size: <span class="number">1000 bytes</span>"#,
            r#"File size: <span class="number">33 bytes</span>"#,
            r#"File size: <span class="number">100 bytes</span>"#,
        ]
    );
    assert!(result.contains("PNG inventory (7)"));
    // Full inventory stays path sorted, regardless of rank order.
    let table = result.split_once("<tbody>").unwrap().1;
    let paths: Vec<_> = table
        .split(r#"<code class="path" dir="ltr">"#)
        .skip(1)
        .map(|rest| rest.split_once("</code>").unwrap().0)
        .collect();
    assert_eq!(paths, files.map(|file| file.0));
    assert_eq!(result, f.html(&["--html", "assets"], 1));
    fs::write(
        root.join("photo.jpg"),
        include_bytes!("fixtures/jpeg/orientation-6.jpg"),
    )
    .unwrap();
    let mixed = f.html(&["scan", "assets", "--jpeg", "--html"], 1);
    let mixed_bytes = mixed
        .split_once(r#"id="largest-files-title""#)
        .unwrap()
        .1
        .split_once("</ol>")
        .unwrap()
        .0;
    assert!(mixed_bytes.contains(r##"16507 bytes</p><p class="hint rank-context">Encoded dimensions: <span class="number">1200 × 800 px (960000 pixels)</span></p><span class="badge format">JPEG</span><a class="rank-link" href="#inventory-row-8"><code class="path" dir="ltr">photo.jpg</code><span class="rank-jump-label">View in inventory</span></a>"##));
    assert!(mixed.contains("PNG/JPEG inventory (8)"));
    assert!(mixed.contains("960000 pixels (1200 × 800 px)"));
    let child = root.join("z-child");
    fs::create_dir(&child).unwrap();
    fs::write(child.join("otherwise.png"), header(3, 4)).unwrap();
    let incomplete = f.html(
        &["scan", "assets", "--jpeg", "--html", "--max-entries", "9"],
        2,
    );
    let rank_details = incomplete
        .split_once(r#"class="rank-details""#)
        .unwrap()
        .1
        .split_once("</details>")
        .unwrap()
        .0;
    assert!(rank_details.contains("Observed subset only"));
    assert!(!rank_details.contains("otherwise.png"));
    for args in [&["scan", "assets"][..], &["scan", "assets", "--json"][..]] {
        let output = f.run(args, 1);
        assert!(!String::from_utf8(output.stdout)
            .unwrap()
            .contains("Largest metadata records"));
    }
}

#[test]
fn observed_format_pixels_are_exact_beyond_u64_and_respect_scope_and_incompleteness() {
    let f = Fixture::new();
    let root = f.0.join("pixels");
    fs::create_dir(&root).unwrap();
    for i in 0..5 {
        fs::write(
            root.join(format!("large-{i}.png")),
            header(2_147_483_647, 2_147_483_647),
        )
        .unwrap();
    }
    let jpeg = include_bytes!("fixtures/jpeg/orientation-6.jpg");
    let webp = include_bytes!("fixtures/webp/aligned.webp");
    fs::write(root.join("photo.jpg"), jpeg).unwrap();
    fs::write(root.join("sheet.webp"), webp).unwrap();
    fs::write(root.join("bad.png"), b"not an image").unwrap();
    let png_pixels = 5 * 2_147_483_647_u128 * 2_147_483_647_u128;
    let jpeg_pixels = 1_200 * 800_u128;
    let webp_pixels = 32 * 16_u128;
    let all_pixels = png_pixels + jpeg_pixels + webp_pixels;
    assert!(png_pixels > u128::from(u64::MAX));
    let card = |label: &str, records: usize, bytes: usize, pixels: u128| {
        format!(
            r#"<div class="format-card"><dt>{label}</dt><dd>Metadata records: <span class="number format-count">{records}</span></dd><dd>File bytes: <span class="number format-bytes">{bytes}</span></dd><dd>Encoded pixels: <span class="number format-pixels">{pixels}</span></dd></div>"#
        )
    };
    let png_card = card("PNG", 5, 5 * 33, png_pixels);
    let jpg_card = card("JPEG", 1, jpeg.len(), jpeg_pixels);
    let webp_card = card("WebP", 1, webp.len(), webp_pixels);
    let only_png = f.html(&["scan", "pixels", "--html"], 1);
    assert!(only_png.contains(&png_card));
    assert!(!only_png.contains(&jpg_card) && !only_png.contains(&webp_card));
    assert!(!only_png.contains("total-image-pixels-summary"));
    let mixed = f.html(
        &[
            "scan",
            "pixels",
            "--jpeg",
            "--webp",
            "--max-total-image-pixels",
            "18446744073709551615",
            "--html",
        ],
        1,
    );
    for expected in [&png_card, &jpg_card, &webp_card] {
        assert!(mixed.contains(expected));
    }
    assert!(mixed.contains(&format!(
        r#"class="number observed-total-image-pixels">{all_pixels}</code>"#
    )));
    assert!(mixed.contains("not decoded or GPU memory"));
    assert!(mixed.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE"));
    assert!(!mixed.contains("Observed subset only"));

    fs::create_dir_all(root.join("z-child/deep")).unwrap();
    fs::write(root.join("z-child/deep/skip.png"), header(7, 11)).unwrap();
    let partial = f.html(
        &[
            "scan",
            "pixels",
            "--jpeg",
            "--webp",
            "--max-depth",
            "1",
            "--max-total-image-pixels",
            "18446744073709551615",
            "--html",
        ],
        2,
    );
    for expected in [&png_card, &jpg_card, &webp_card] {
        assert!(partial.contains(expected));
    }
    assert!(partial.contains(&format!(
        r#"class="number observed-total-image-pixels">{all_pixels}</code>"#
    )));
    assert!(partial.contains("Observed subset only"));
    assert!(!partial.contains("ASSET_TOTAL_IMAGE_PIXELS_LARGE"));

    let blank = f.0.join("zero");
    fs::create_dir(&blank).unwrap();
    let empty = f.html(&["scan", "zero", "--webp", "--html"], 0);
    assert!(empty.contains(&card("PNG", 0, 0, 0)));
    assert!(empty.contains(&card("WebP", 0, 0, 0)));
    assert!(!empty.contains(&card("JPEG", 0, 0, 0)));
    for args in [
        &["scan", "pixels", "--jpeg", "--webp"][..],
        &["scan", "pixels", "--jpeg", "--webp", "--json"][..],
        &["scan", "pixels", "--jpeg", "--webp", "--summary"][..],
    ] {
        let output = String::from_utf8(f.run(args, 1).stdout).unwrap();
        assert!(!output.contains("format-pixels"));
        assert!(!output.contains("Encoded pixels:"));
    }
}

#[test]
fn folder_overview_threshold_scope_remainder_and_incomplete_subset_are_html_only() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir_all(root.join("folder/sub")).unwrap();
    for i in 0..19 {
        fs::write(root.join(format!("a-{i:02}.png")), header(1, 1)).unwrap();
    }
    let marker = r#"<section class="folder-summary""#;
    let style = ".folder-summary{";
    let small = f.html(&["scan", "assets", "--html"], 0);
    assert!(!small.contains(marker) && !small.contains(style));
    fs::write(root.join("a-19.png"), header(1, 1)).unwrap();
    let single = f.html(&["scan", "assets", "--html"], 0);
    assert!(!single.contains(marker) && !single.contains(style));
    // Exactly 20 records in two distinct groups, despite another selected
    // malformed record and an unselected original JPEG in the same scan.
    fs::rename(root.join("a-19.png"), root.join("folder/sub/sprite.png")).unwrap();
    fs::write(root.join("invalid.png"), b"bad").unwrap();
    fs::write(
        root.join("folder/photo.jpg"),
        include_bytes!("fixtures/jpeg/orientation-6.jpg"),
    )
    .unwrap();
    let html = f.html(&["scan", "assets", "--html"], 1);
    let region = |html: &str| -> String {
        html.split_once(marker)
            .unwrap()
            .1
            .split_once("</section>")
            .unwrap()
            .0
            .to_owned()
    };
    assert_eq!(html.matches(marker).count(), 1);
    assert_eq!(html.matches(style).count(), 1);
    let complete = region(&html);
    assert!(complete.contains(r#"class="folder-root">Files at scan root</span>"#));
    assert!(complete.contains(r#"class="number folder-count">19</span>"#));
    assert!(complete.contains(r#"class="number folder-bytes">627</span>"#));
    assert!(complete.contains(r#"Folder: <code class="path" dir="ltr">folder</code>"#));
    assert!(complete.contains(r#"class="number folder-count">1</span>"#));
    assert!(!complete.contains("folder/sub"));
    assert!(!complete.contains("invalid.png") && !complete.contains("photo.jpg"));
    assert!(!complete.contains("Observed subset only"));
    assert!(!complete.contains("folder-other"));
    let mixed = f.html(&["scan", "assets", "--jpeg", "--html"], 1);
    let mixed_region = region(&mixed);
    assert!(mixed_region.contains(r#"class="number folder-bytes">16540</span>"#));
    assert!(
        mixed_region.find("Folder:").unwrap()
            < mixed_region.find("Files at scan root</span>").unwrap()
    );
    // At least 20 observed records remain: root files + folder/photo.jpg.
    // The skipped grandchild is not counted and incompleteness is explicit.
    let partial = f.html(
        &["scan", "assets", "--jpeg", "--max-depth", "1", "--html"],
        2,
    );
    let partial_region = region(&partial);
    assert!(partial_region.contains("Observed subset only"));
    assert!(partial_region.contains(r#"class="number folder-bytes">16507</span>"#));
    // A WebP-only group remains absent when WebP is not selected; when
    // selected it contributes to the same literal top-level grouping.
    fs::create_dir(root.join("webp")).unwrap();
    fs::write(
        root.join("webp/ui.webp"),
        include_bytes!("fixtures/webp/aligned.webp"),
    )
    .unwrap();
    let no_webp = f.html(&["scan", "assets", "--jpeg", "--html"], 1);
    assert!(!region(&no_webp).contains(">webp</code>"));
    let all = f.html(&["scan", "assets", "--jpeg", "--webp", "--html"], 1);
    assert!(region(&all).contains(">webp</code>"));
    for args in [
        &["scan", "assets", "--jpeg", "--webp"][..],
        &["scan", "assets", "--jpeg", "--webp", "--json"][..],
        &["scan", "assets", "--jpeg", "--webp", "--summary"][..],
    ] {
        let result = String::from_utf8(f.run(args, 1).stdout).unwrap();
        assert!(!result.contains("folder-summary"));
        assert!(!result.contains("Observed metadata by top-level folder"));
    }
}

#[test]
fn folder_overview_and_format_totals_are_independent_of_naming_findings() {
    let f = Fixture::new();
    let root = f.0.join("UPPER ROOT");
    fs::create_dir_all(root.join("UI")).unwrap();
    fs::create_dir_all(root.join("ui")).unwrap();
    // Distinct leaf names also work when both spellings refer to the same
    // actual directory on a case-insensitive filesystem.
    for i in 0..12 {
        fs::write(root.join(format!("UI/upper-{i:02}.png")), header(2, 3)).unwrap();
        fs::write(root.join(format!("ui/lower-{i:02}.png")), header(2, 3)).unwrap();
    }
    fs::write(root.join("root.png"), header(2, 3)).unwrap();
    fs::write(root.join("Hero.PNG"), header(2, 3)).unwrap();
    let mut uppercase = 0;
    for entry in fs::read_dir(&root).unwrap() {
        let entry = entry.unwrap();
        let name = entry.file_name().into_string().unwrap();
        if entry.file_type().unwrap().is_dir() {
            for child in fs::read_dir(entry.path()).unwrap() {
                let child = child.unwrap().file_name().into_string().unwrap();
                uppercase += usize::from(
                    name.bytes()
                        .chain(child.bytes())
                        .any(|b| b.is_ascii_uppercase()),
                );
            }
        } else {
            uppercase += usize::from(name.bytes().any(|b| b.is_ascii_uppercase()));
        }
    }
    assert!(uppercase > 0);
    let old = f.html(&["scan", "UPPER ROOT", "--html"], 0);
    let chosen = f.html(&["scan", "UPPER ROOT", "--html", "--lowercase-paths"], 1);
    let region = |html: &str, marker: &str| {
        html.split_once(marker)
            .unwrap()
            .1
            .split_once("</section>")
            .unwrap()
            .0
            .to_owned()
    };
    for marker in [
        r#"<section class="folder-summary""#,
        r#"<section class="format-summary""#,
    ] {
        assert_eq!(region(&old, marker), region(&chosen, marker));
    }
    assert_eq!(
        chosen
            .matches(r#"<code class="issue-code">PNG_PATH_ASCII_UPPERCASE</code>"#)
            .count(),
        uppercase
    );
    let folder = region(&chosen, r#"<section class="folder-summary""#);
    assert!(folder.contains("Files at scan root"));
    assert!(!folder.contains("UPPER ROOT"));
    let old_dims = f.run(&["scan", "UPPER ROOT", "--dimensions"], 0);
    let new_dims = f.run(
        &["scan", "UPPER ROOT", "--dimensions", "--lowercase-paths"],
        1,
    );
    assert!(old_dims.stderr.is_empty() && new_dims.stderr.is_empty());
    let expected = String::from_utf8(old_dims.stdout).unwrap().replace(
        "0 error(s), 0 warning(s)",
        &format!("0 error(s), {uppercase} warning(s)"),
    );
    assert_eq!(String::from_utf8(new_dims.stdout).unwrap(), expected);
}

#[test]
fn folder_overview_is_unchanged_by_required_format_finding_or_incomplete_suppression() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir_all(root.join("tiles/sub")).unwrap();
    for i in 0..12 {
        fs::write(root.join(format!("root-{i:02}.png")), header(2, 3)).unwrap();
    }
    for i in 0..8 {
        fs::write(root.join(format!("tiles/tile-{i:02}.png")), header(2, 3)).unwrap();
    }
    // Twenty observed records at depth 1, with one additional deeper file.
    fs::write(root.join("tiles/sub/deeper.png"), header(2, 3)).unwrap();
    let old = f.html(&["scan", "assets", "--jpeg", "--html"], 0);
    let chosen = f.html(
        &[
            "scan",
            "assets",
            "--jpeg",
            "--require-format",
            "jpeg",
            "--html",
        ],
        1,
    );
    let region = |html: &str, marker: &str| {
        html.split_once(marker)
            .unwrap()
            .1
            .split_once("</section>")
            .unwrap()
            .0
            .to_owned()
    };
    for marker in [
        r#"<section class="folder-summary""#,
        r#"<section class="format-summary""#,
    ] {
        assert_eq!(region(&old, marker), region(&chosen, marker));
    }
    assert_eq!(
        chosen
            .matches(r#"<code class="issue-code">ASSET_REQUIRED_FORMAT_MISSING</code>"#)
            .count(),
        1
    );
    let before = f.run(&["scan", "assets", "--jpeg", "--dimensions"], 0);
    let after = f.run(
        &[
            "scan",
            "assets",
            "--jpeg",
            "--require-format",
            "jpeg",
            "--dimensions",
        ],
        1,
    );
    assert!(before.stderr.is_empty() && after.stderr.is_empty());
    assert_eq!(
        String::from_utf8(after.stdout).unwrap(),
        String::from_utf8(before.stdout)
            .unwrap()
            .replace("0 error(s), 0 warning(s)", "0 error(s), 1 warning(s)")
    );
    let partial = f.html(
        &["scan", "assets", "--jpeg", "--max-depth", "1", "--html"],
        2,
    );
    let partial_required = f.html(
        &[
            "scan",
            "assets",
            "--jpeg",
            "--max-depth",
            "1",
            "--require-format",
            "jpeg",
            "--html",
        ],
        2,
    );
    assert!(!partial_required.contains("ASSET_REQUIRED_FORMAT_MISSING"));
    assert!(partial_required
        .contains("The selected-format requirement also requires a completed scan."));
    assert!(
        region(&partial_required, r#"<section class="folder-summary""#)
            .contains("Observed subset only")
    );
    for marker in [
        r#"<section class="folder-summary""#,
        r#"<section class="format-summary""#,
    ] {
        assert_eq!(region(&partial, marker), region(&partial_required, marker));
    }
}

#[test]
fn ranked_inventory_targets_are_bounded_unique_and_thresholded() {
    let f = Fixture::new();
    let root = f.0.join("assets");
    fs::create_dir(&root).unwrap();
    for i in 1..=5 {
        let mut payload = header(1, 1);
        payload.resize(1000 + i, 0);
        fs::write(root.join(format!("a-byte-{i}.png")), payload).unwrap();
    }
    let small = f.html(&["scan", "assets", "--html"], 0);
    assert!(!small.contains("rank-link") && !small.contains("inventory-row-"));
    let links = |html: &str| -> Vec<usize> {
        html.split(r##"href="#inventory-row-"##)
            .skip(1)
            .map(|rest| rest.split_once('"').unwrap().0.parse().unwrap())
            .collect()
    };
    let targets = |html: &str| -> Vec<usize> {
        html.split(r#"<tr id="inventory-row-"#)
            .skip(1)
            .map(|rest| {
                let (id, tail) = rest.split_once('"').unwrap();
                assert!(tail.starts_with(r#" tabindex="-1"><td>"#));
                id.parse().unwrap()
            })
            .collect()
    };
    fs::write(root.join("b-pixel-1.png"), header(101, 101)).unwrap();
    let six = f.html(&["scan", "assets", "--html"], 0);
    assert_eq!(links(&six), [5, 4, 3, 2, 1, 6, 1, 2, 3, 4]);
    assert_eq!(targets(&six), [1, 2, 3, 4, 5, 6]);
    for i in 2..=5 {
        fs::write(
            root.join(format!("b-pixel-{i}.png")),
            header(100 + i, 100 + i),
        )
        .unwrap();
    }
    for i in 1..=2 {
        fs::write(root.join(format!("z-unranked-{i}.png")), header(2, 2)).unwrap();
    }
    let html = f.html(&["scan", "assets", "--html"], 0);
    assert_eq!(links(&html), [5, 4, 3, 2, 1, 10, 9, 8, 7, 6]);
    assert_eq!(targets(&html), (1..=10).collect::<Vec<_>>());
    assert_eq!(html.matches(r#"class="rank-jump-label""#).count(), 10);
    assert_eq!(
        html.matches(r#"<tr><td><code class="path" dir="ltr">z-unranked-"#)
            .count(),
        2
    );
    let table = html
        .split_once("<tbody>")
        .unwrap()
        .1
        .split_once("</tbody>")
        .unwrap()
        .0;
    let rows: Vec<_> = table.split("<tr").skip(1).collect();
    assert_eq!(rows.len(), 12);
    for (index, row) in rows.iter().take(10).enumerate() {
        assert!(row.starts_with(&format!(
            r#" id="inventory-row-{}" tabindex="-1">"#,
            index + 1
        )));
        let path = if index < 5 {
            format!("a-byte-{}.png", index + 1)
        } else {
            format!("b-pixel-{}.png", index - 4)
        };
        assert!(row.contains(&path));
    }
    assert_eq!(html, f.html(&["--html", "assets"], 0));
    for mode in [
        &[][..],
        &["--json"][..],
        &["--summary"][..],
        &["--dimensions"][..],
    ] {
        let args: Vec<_> = ["scan", "assets"]
            .into_iter()
            .chain(mode.iter().copied())
            .collect();
        let output = String::from_utf8(f.run(&args, 0).stdout).unwrap();
        assert!(!output.contains("inventory-row-") && !output.contains("View in inventory"));
    }
}
