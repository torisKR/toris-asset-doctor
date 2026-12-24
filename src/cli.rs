//! Offline terminal interface. Parsing is independent of filesystem access.
use crate::duplicate_files::Inventory;
use crate::duplicates::{self, Failure, Meter, ResultSet};
use crate::model::{Issue, Limits, ScanReport, Severity, MAX_DEPTH, MAX_ENTRIES};
use std::ffi::OsString;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

const HELP: &str = "\
Toris Asset Doctor — offline PNG asset preflight

Usage:
  toris-asset-doctor [ROOT] [OPTIONS]
  toris-asset-doctor scan [ROOT] [OPTIONS]

Examples:
  toris-asset-doctor                    Scan the current folder.
  toris-asset-doctor ./assets           Scan an asset folder.
  toris-asset-doctor scan ./assets --json
  toris-asset-doctor scan ./assets --duplicates

Options:
  --json             Print one versioned JSON report instead of text.
  --duplicates       Find byte-identical accepted PNG files (optional full-file comparison).
  --max-entries N    Stop after at most N directory entries (1..20000, default 20000).
  --max-depth N      Limit directory recursion (1..32, default 32).
  -h, --help         Show this help.
  -V, --version      Show the version.
  --                 Treat the following argument as a literal path.

Exit codes: 0 = complete, no findings; 1 = complete, findings present;
            2 = argument error, scan error, incomplete scan, or output failure.

ROOT defaults to the current folder. Use ./scan or -- scan for a folder named
scan, or ./--name for a folder whose name begins with '-'.

Read-only, local PNG metadata and policy checks. No network, uploads, changes,
or full image decoding. Use an image decoder to verify complete pixel data.
Duplicate comparison is off by default. With --duplicates the report uses JSON
schema v2 (v1 otherwise). Comparison is bounded to 64 MiB of aggregate payload
reads across both sides and 16,384 pair comparisons. No groups are reported if
the scan is incomplete. Equal pixels need not mean equal file bytes. Review
matches before taking any action; this tool never deletes or reclaims space.
";

#[derive(Debug)]
enum Command {
    Help,
    Version,
    Scan {
        root: PathBuf,
        json: bool,
        duplicates: bool,
        limits: Limits,
    },
}

fn usage_error(message: impl Into<String>) -> String {
    format!("{} Run toris-asset-doctor --help.", message.into())
}

fn limit_value(value: Option<OsString>, flag: &str, maximum: usize) -> Result<usize, String> {
    let error = || usage_error(format!("{flag} needs an integer from 1 to {maximum}."));
    value
        .as_deref()
        .and_then(|s| s.to_str())
        .filter(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse::<usize>().ok())
        .filter(|n| (1..=maximum).contains(n))
        .ok_or_else(error)
}

fn parse(args: impl IntoIterator<Item = OsString>) -> Result<Command, String> {
    let mut args = args.into_iter().peekable();
    if args.peek().is_some_and(|s| s == "scan") {
        args.next();
    }
    // Help/version are informational commands, not changes to a scan.
    if let Some(word) = args.peek().and_then(|s| s.to_str()) {
        if matches!(word, "--help" | "-h" | "--version" | "-V") {
            let help = matches!(word, "--help" | "-h");
            args.next();
            if args.peek().is_none() {
                return Ok(if help {
                    Command::Help
                } else {
                    Command::Version
                });
            }
            return Err(usage_error(
                "Help/version cannot be combined with scan arguments.",
            ));
        }
    }
    let mut root = None;
    let mut json = false;
    let mut duplicates = false;
    let mut limits = Limits::default();
    let mut seen_entries = false;
    let mut seen_depth = false;
    let mut literal = false;
    while let Some(arg) = args.next() {
        if !literal {
            match arg.to_str() {
                Some("--") => {
                    literal = true;
                    if args.peek().is_none() {
                        return Err(usage_error("-- needs a literal path."));
                    }
                    continue;
                }
                Some("--json") if !json => {
                    json = true;
                    continue;
                }
                Some("--duplicates") if !duplicates => {
                    duplicates = true;
                    continue;
                }
                Some("--max-entries") if !seen_entries => {
                    limits.max_entries = limit_value(args.next(), "--max-entries", MAX_ENTRIES)?;
                    seen_entries = true;
                    continue;
                }
                Some("--max-depth") if !seen_depth => {
                    limits.max_depth = limit_value(args.next(), "--max-depth", MAX_DEPTH)?;
                    seen_depth = true;
                    continue;
                }
                Some("--json" | "--duplicates" | "--max-entries" | "--max-depth") => {
                    return Err(usage_error("Duplicate option."));
                }
                _ if arg.as_encoded_bytes().starts_with(b"-") => {
                    return Err(usage_error(
                        "Unknown option; use -- before a literal dash-leading path.",
                    ));
                }
                _ => (),
            }
        }
        if root.is_some() {
            return Err(usage_error("Choose one root folder."));
        }
        if arg.is_empty() {
            return Err(usage_error("The root path cannot be empty."));
        }
        root = Some(PathBuf::from(arg));
        if literal && args.peek().is_some() {
            return Err(usage_error("-- must be followed by exactly one path."));
        }
    }
    Ok(Command::Scan {
        root: root.unwrap_or_else(|| PathBuf::from(".")),
        json,
        duplicates,
        limits,
    })
}

// Avoid line or terminal-control injection by filenames and diagnostics. Escape
// direction-control characters too; leave ordinary Unicode legible.
fn terminal_text(text: &str) -> String {
    let mut escaped = String::new();
    for c in text.chars() {
        if c.is_control() || unsafe_direction(c) {
            escaped.extend(c.escape_default());
        } else {
            escaped.push(c);
        }
    }
    escaped
}

fn unsafe_direction(c: char) -> bool {
    matches!(
        c,
        '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{2028}' | '\u{2029}'
            | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
    )
}

fn quoted(out: &mut impl Write, value: &str) -> io::Result<()> {
    write!(out, "\"")?;
    for c in value.chars() {
        match c {
            '"' => write!(out, "\\\"")?,
            '\\' => write!(out, "\\\\")?,
            '\n' => write!(out, "\\n")?,
            '\r' => write!(out, "\\r")?,
            '\t' => write!(out, "\\t")?,
            c if c.is_control() || unsafe_direction(c) => write!(out, "\\u{:04x}", u32::from(c))?,
            c => write!(out, "{c}")?,
        }
    }
    write!(out, "\"")
}

fn write_json(
    out: &mut impl Write,
    report: &ScanReport,
    duplicate_scan: Option<&ResultSet>,
) -> io::Result<()> {
    write!(
        out,
        "{{\"schema_version\":{},\"complete\":{},\"entries_seen\":{},\"assets\":[",
        if duplicate_scan.is_some() { 2 } else { 1 },
        report.complete,
        report.entries_seen
    )?;
    for (i, asset) in report.assets.iter().enumerate() {
        if i > 0 {
            write!(out, ",")?;
        }
        write!(out, "{{\"path\":")?;
        quoted(out, &asset.path)?;
        write!(
            out,
            ",\"width\":{},\"height\":{},\"bytes\":{}}}",
            asset.width, asset.height, asset.bytes
        )?;
    }
    write!(out, "],\"issues\":[")?;
    for (i, issue) in report.issues.iter().enumerate() {
        if i > 0 {
            write!(out, ",")?;
        }
        write!(
            out,
            "{{\"severity\":\"{}\",\"code\":",
            issue.severity.as_str()
        )?;
        quoted(out, issue.code)?;
        write!(out, ",\"path\":")?;
        quoted(out, &issue.path)?;
        write!(out, ",\"message\":")?;
        quoted(out, &issue.message)?;
        write!(out, "}}")?;
    }
    write!(out, "]")?;
    if let Some(result) = duplicate_scan {
        write!(
            out,
            ",\"duplicate_scan\":{{\"complete\":{},\"groups\":[",
            result.complete
        )?;
        for (i, group) in result.groups.iter().enumerate() {
            if i > 0 {
                write!(out, ",")?;
            }
            write!(
                out,
                "{{\"bytes_per_file\":{},\"paths\":[",
                group.bytes_per_file
            )?;
            for (j, path) in group.paths.iter().enumerate() {
                if j > 0 {
                    write!(out, ",")?;
                }
                quoted(out, path)?;
            }
            write!(out, "]}}")?;
        }
        write!(
            out,
            "],\"bytes_read\":{},\"comparisons\":{}}}",
            result.meter.bytes_read, result.meter.comparisons
        )?;
    }
    writeln!(out, "}}")
}

fn write_human(
    out: &mut impl Write,
    report: &ScanReport,
    duplicate_scan: Option<&ResultSet>,
) -> io::Result<()> {
    let warning_count = report
        .issues
        .iter()
        .filter(|i| i.severity == Severity::Warning)
        .count();
    let error_count = report.issues.len() - warning_count;
    writeln!(out, "Toris Asset Doctor | local PNG preflight")?;
    writeln!(
        out,
        "Checked {} directory entries; {} PNG metadata record(s).",
        report.entries_seen,
        report.assets.len()
    )?;
    for issue in &report.issues {
        let path = if issue.path.is_empty() {
            "(scan root)".into()
        } else {
            terminal_text(&issue.path)
        };
        writeln!(
            out,
            "{} [{}] {}: {}",
            issue.severity.as_str(),
            terminal_text(issue.code),
            path,
            terminal_text(&issue.message)
        )?;
    }
    if !report.complete {
        writeln!(out, "Incomplete scan. Review the errors and scan a narrower folder or adjust the limits; the results are not exhaustive.")?;
    } else if report.issues.is_empty() {
        if report.assets.is_empty() {
            writeln!(out, "No PNG metadata records found. Choose your asset folder if you meant to check PNG files.")?;
        } else {
            writeln!(out, "No findings in the metadata and policy checks.")?;
        }
    } else {
        writeln!(out, "{error_count} error(s), {warning_count} warning(s). Review the files and run the check again.")?;
    }
    if let Some(result) = duplicate_scan {
        if !result.complete {
            writeln!(
                out,
                "Exact-byte duplicate comparison incomplete; no duplicate groups reported."
            )?;
        } else if result.groups.is_empty() {
            writeln!(
                out,
                "Exact-byte duplicates: none found among accepted PNG files."
            )?;
        } else {
            writeln!(out, "Exact-byte duplicate groups: {}.", result.groups.len())?;
            for (i, group) in result.groups.iter().enumerate() {
                writeln!(
                    out,
                    "Group {} ({} bytes per file):",
                    i + 1,
                    group.bytes_per_file
                )?;
                for path in &group.paths {
                    writeln!(out, "  {}", terminal_text(path))?;
                }
            }
        }
        writeln!(
            out,
            "Duplicate comparison: {} aggregate bytes read, {} pair comparison(s).",
            result.meter.bytes_read, result.meter.comparisons
        )?;
        writeln!(out, "Byte identity is not a deletion recommendation. Review project references; no files deleted.")?;
        if !report.assets.is_empty() {
            writeln!(
                out,
                "Use --json for per-file dimensions, byte sizes, and duplicate groups."
            )?;
        }
    } else if !report.assets.is_empty() {
        writeln!(out, "Use --json for per-file dimensions and byte sizes.")?;
    }
    writeln!(
        out,
        "Read-only check; no files changed. This is not a full image decoder."
    )
}

fn failed_report(message: String) -> ScanReport {
    ScanReport {
        assets: Vec::new(),
        issues: vec![Issue::error("SCAN_FAILED", "", message)],
        complete: false,
        entries_seen: 0,
    }
}

fn incomplete_duplicate_scan() -> ResultSet {
    ResultSet {
        complete: false,
        groups: Vec::new(),
        error: None,
        meter: Meter::default(),
    }
}

fn duplicate_failure_message(code: &str) -> &'static str {
    match code {
        "DUPLICATE_BYTE_LIMIT" =>
            "Duplicate comparison reached the 64 MiB aggregate read budget. Scan a smaller folder.",
        "DUPLICATE_COMPARISON_LIMIT" =>
            "Duplicate comparison reached the 16,384 pair-comparison budget. Scan a smaller folder.",
        "DUPLICATE_SOURCE_INCOMPLETE" =>
            "The metadata scan was incomplete; duplicate comparison did not start. Resolve the reported issues or scan a smaller folder.",
        "DUPLICATE_FILE_CHANGED" | "DUPLICATE_ROOT_CHANGED" | "DUPLICATE_LINK_OR_TYPE_CHANGED" | "DUPLICATE_DIRECTORY_CHANGED" =>
            "A source file or folder changed during the scan. Stop editing it and run the check again.",
        "DUPLICATE_OPEN_FAILED" | "DUPLICATE_READ_FAILED" | "DUPLICATE_STAT_FAILED" =>
            "A source could not be read or checked. Check access and retry on a stable project folder.",
        _ => "The duplicate inventory could not be verified. Retry on a smaller, stable project folder.",
    }
}

fn scan_with_duplicates(root: &Path, limits: &Limits) -> Result<(ScanReport, ResultSet), String> {
    let (report, evidence) = crate::scan::scan_observed(root, limits)?;
    if !report.complete {
        return Ok((
            report,
            ResultSet::failed(
                Failure::at("DUPLICATE_SOURCE_INCOMPLETE", ""),
                Meter::default(),
            ),
        ));
    }
    let result = match Inventory::capture(root, &report, evidence) {
        Ok(inventory) => duplicates::compare(&inventory, duplicates::Budget::default()),
        Err(failure) => ResultSet::failed(failure, Meter::default()),
    };
    Ok((report, result))
}

fn scan_and_report(
    root: &Path,
    limits: &Limits,
    json: bool,
    find_duplicates: bool,
    out: &mut impl Write,
    err: &mut impl Write,
) -> io::Result<u8> {
    // Keep the original metadata-only path when the option is absent.
    let result = if find_duplicates {
        scan_with_duplicates(root, limits)
            .map(|(report, duplicate_scan)| (report, Some(duplicate_scan)))
    } else {
        crate::scan::scan(root, limits).map(|report| (report, None))
    };
    let (mut report, mut duplicate_scan) = match result {
        Ok(result) => result,
        Err(message) if !json => {
            writeln!(err, "toris-asset-doctor: {}", terminal_text(&message))?;
            return Ok(2);
        }
        Err(message) => (
            failed_report(message),
            find_duplicates.then(incomplete_duplicate_scan),
        ),
    };
    report
        .issues
        .extend(crate::policy::evaluate(&report.assets));
    if let Some(result) = &mut duplicate_scan {
        // Do not expose tentative groups even if a lower layer returned them
        // alongside an error. Only complete reports have group findings.
        if !report.complete || !result.complete || result.error.is_some() {
            report.complete = false;
            result.complete = false;
            result.groups.clear();
            if let Some(error) = &result.error {
                report.issues.push(Issue::error(
                    error.code,
                    &error.path,
                    duplicate_failure_message(error.code),
                ));
            }
        } else {
            for group in &result.groups {
                report.issues.push(Issue::warning(
                    "PNG_DUPLICATE_BYTES",
                    &group.paths[0],
                    format!(
                        "{} paths contain byte-identical PNG files. Review whether each is needed.",
                        group.paths.len()
                    ),
                ));
            }
        }
    }
    report.sort();
    let code = if !report.complete {
        2
    } else if report.issues.is_empty() {
        0
    } else {
        1
    };
    if json {
        write_json(out, &report, duplicate_scan.as_ref())?;
    } else {
        write_human(out, &report, duplicate_scan.as_ref())?;
    }
    out.flush()?;
    Ok(code)
}

fn run_with(
    args: impl IntoIterator<Item = OsString>,
    out: &mut impl Write,
    err: &mut impl Write,
) -> io::Result<u8> {
    match parse(args) {
        Ok(Command::Help) => {
            write!(out, "{HELP}")?;
            out.flush()?;
            Ok(0)
        }
        Ok(Command::Version) => {
            writeln!(out, "toris-asset-doctor {}", env!("CARGO_PKG_VERSION"))?;
            out.flush()?;
            Ok(0)
        }
        Ok(Command::Scan {
            root,
            json,
            duplicates,
            limits,
        }) => scan_and_report(&root, &limits, json, duplicates, out, err),
        Err(message) => {
            writeln!(err, "toris-asset-doctor: {}", terminal_text(&message))?;
            Ok(2)
        }
    }
}

pub fn run() -> u8 {
    let mut out = io::BufWriter::new(io::stdout().lock());
    let mut err = io::stderr().lock();
    match run_with(std::env::args_os().skip(1), &mut out, &mut err) {
        Ok(code) => code,
        Err(error) => {
            // Closed pipes and other output failures are not successful reports.
            // In particular, do not panic in a shell pipeline.
            let _ = writeln!(
                &mut err,
                "toris-asset-doctor: could not write the report ({})",
                terminal_text(&error.to_string())
            );
            2
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parsed(args: &[&str]) -> Result<Command, String> {
        parse(args.iter().map(OsString::from))
    }

    #[test]
    fn basic_and_explicit_scan_invocations_are_equivalent() {
        for args in [
            &[][..],
            &["scan"][..],
            &[".", "--json"][..],
            &["scan", "--json", "."][..],
        ] {
            assert!(
                matches!(parsed(args), Ok(Command::Scan { root, .. }) if root == PathBuf::from("."))
            );
        }
        for args in [&["--", "scan"][..], &["scan", "--", "scan"][..]] {
            assert!(
                matches!(parsed(args), Ok(Command::Scan { root, .. }) if root == PathBuf::from("scan"))
            );
        }
        let Command::Scan {
            root, json, limits, ..
        } = parsed(&[
            "scan",
            "--max-depth",
            "1",
            "한글 assets",
            "--max-entries",
            "20000",
            "--json",
        ])
        .unwrap()
        else {
            panic!("scan expected")
        };
        assert_eq!(root, PathBuf::from("한글 assets"));
        assert!(json);
        assert_eq!(limits.max_depth, 1);
        assert_eq!(limits.max_entries, 20_000);
    }

    #[test]
    fn reject_bad_options_without_touching_the_filesystem() {
        for args in [
            &["scan", "--max-entries", "0"][..],
            &["--max-entries", "20001"][..],
            &["--max-depth", "33"][..],
            &["--max-depth", "-1"][..],
            &["--max-depth", "+1"][..],
            &["--max-entries", "1e2"][..],
            &["--max-entries", "1844674407370955161600"][..],
            &["--max-depth"][..],
            &["--max-depth", "--json"][..],
            &["--"][..],
            &[""][..],
            &["--json", "--json"][..],
            &["--max-depth", "2", "--max-depth", "3"][..],
            &["a", "b"][..],
            &["--", "a", "b"][..],
            &["--help", "a"][..],
            &["--", "a", "--json"][..],
            &["--apply"][..],
            &["--unknown"][..],
        ] {
            assert!(parsed(args).is_err(), "{args:?}");
        }
        for args in [&["--help"][..], &["scan", "-h"][..]] {
            assert!(matches!(parsed(args), Ok(Command::Help)));
        }
        assert!(matches!(parsed(&["--version"]), Ok(Command::Version)));
        assert!(
            matches!(parsed(&["--", "--json"]), Ok(Command::Scan { root, json:false, .. }) if root==PathBuf::from("--json"))
        );
    }

    #[test]
    fn quote_json_controls_paths_and_unicode_without_leaking_terminal_controls() {
        let s = "한글\\\"\t\n\r\x00\u{001b}\u{0085}🦊\u{202e}";
        let mut output = Vec::new();
        quoted(&mut output, s).unwrap();
        assert_eq!(
            String::from_utf8(output).unwrap(),
            r#""한글\\\"\t\n\r\u0000\u001b\u0085🦊\u202e""#
        );
        let display = terminal_text(s);
        assert!(display.contains("한글"));
        assert!(!display
            .chars()
            .any(|c| c.is_control() || unsafe_direction(c)));
    }

    #[test]
    fn duplicate_flag_is_opt_in_and_not_a_root_path_option() {
        assert!(matches!(
            parsed(&["--duplicates", "assets", "--json"]),
            Ok(Command::Scan {
                duplicates: true,
                json: true,
                ..
            })
        ));
        assert!(matches!(
            parsed(&[]),
            Ok(Command::Scan {
                duplicates: false,
                ..
            })
        ));
        assert!(
            matches!(parsed(&["--", "--duplicates"]), Ok(Command::Scan { duplicates: false, root, .. }) if root==PathBuf::from("--duplicates"))
        );
        assert!(parsed(&["--duplicates", "--duplicates"]).is_err());
    }

    #[test]
    fn optional_json_never_changes_v1_and_escapes_duplicate_paths() {
        let report = ScanReport::default();
        let mut out = Vec::new();
        write_json(&mut out, &report, None).unwrap();
        assert_eq!(String::from_utf8(out).unwrap(), "{\"schema_version\":1,\"complete\":true,\"entries_seen\":0,\"assets\":[],\"issues\":[]}\n");
        let duplicates = ResultSet {
            complete: true,
            groups: vec![duplicates::Group {
                bytes_per_file: 47,
                paths: vec!["a.png".into(), "한글\"b.png".into()],
            }],
            error: None,
            meter: Meter {
                bytes_read: 94,
                comparisons: 1,
            },
        };
        let mut out = Vec::new();
        write_json(&mut out, &report, Some(&duplicates)).unwrap();
        assert_eq!(
            String::from_utf8(out).unwrap(),
            concat!(
                r#"{"schema_version":2,"complete":true,"entries_seen":0,"assets":[],"issues":[],"duplicate_scan":{"complete":true,"groups":[{"bytes_per_file":47,"paths":["a.png","한글\"b.png"]}],"bytes_read":94,"comparisons":1}}"#,
                "\n"
            )
        );
    }

    #[test]
    fn a_broken_writer_fails_without_panicking() {
        struct Broken;
        impl Write for Broken {
            fn write(&mut self, _bytes: &[u8]) -> io::Result<usize> {
                Err(io::Error::new(io::ErrorKind::BrokenPipe, "fixture"))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        let mut err = Vec::new();
        assert_eq!(
            run_with([OsString::from("--help")], &mut Broken, &mut err)
                .unwrap_err()
                .kind(),
            io::ErrorKind::BrokenPipe
        );
    }
}
