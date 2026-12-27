//! Compact inventory by encoded dimensions, using only the successful metadata
//! records already collected by the scanner.
use crate::model::{ImageFormat, ScanReport, Severity};
use std::cmp::Reverse;
use std::collections::BTreeMap;
use std::io::{self, Write};

pub fn write_dimensions(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    let scope = report.scope();
    writeln!(
        out,
        "Toris Asset Doctor | local {scope} dimensions inventory"
    )?;
    writeln!(
        out,
        "Checked {} directory entries; {} {scope} metadata record(s).",
        report.entries_seen,
        report.assets.len()
    )?;
    if report.complete {
        writeln!(out, "Status: complete.")?;
    } else {
        writeln!(
            out,
            "Status: incomplete (observed subset only; not exhaustive)."
        )?;
    }
    let mut formats = BTreeMap::<ImageFormat, usize>::new();
    let mut groups = BTreeMap::<(ImageFormat, u32, u32), usize>::new();
    for asset in &report.assets {
        *formats.entry(asset.format).or_default() += 1;
        *groups
            .entry((asset.format, asset.width, asset.height))
            .or_default() += 1;
    }
    writeln!(out, "Metadata records by selected format:")?;
    for format in report.selected_formats() {
        let count = formats.get(format).copied().unwrap_or_default();
        writeln!(out, "  {}: {count}", format.label())?;
    }
    let mut groups: Vec<_> = groups.into_iter().collect();
    // Largest count first; tie by format order, then numeric width, height.
    groups.sort_unstable_by_key(|(key, count)| (Reverse(*count), *key));
    writeln!(
        out,
        "Encoded dimensions by format ({} group(s); counts):",
        groups.len()
    )?;
    for ((format, width, height), count) in groups {
        writeln!(out, "  {} {width}x{height}: {count}", format.label())?;
    }

    let errors = report
        .issues
        .iter()
        .filter(|issue| issue.severity == Severity::Error)
        .count();
    let warnings = report.issues.len() - errors;
    writeln!(
        out,
        "{errors} error(s), {warnings} warning(s) (finding records, not unique files)."
    )?;
    if report.include_jpeg {
        writeln!(
            out,
            "JPEG dimensions are encoded frame dimensions; EXIF orientation is not applied."
        )?;
    }
    if report.include_webp {
        writeln!(
            out,
            "WebP dimensions are encoded static dimensions; animation is not inventoried and EXIF orientation is not applied."
        )?;
    }
    writeln!(
        out,
        "Paths omitted; rerun without --dimensions for detailed findings, or with --json instead for per-file dimensions."
    )?;
    writeln!(
        out,
        "Read-only check; no files changed. This is not a full image decoder."
    )
}
