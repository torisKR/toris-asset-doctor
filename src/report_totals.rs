//! Compact observed metadata totals, with no filesystem access or path output.
use crate::model::{Asset, ImageFormat, ScanReport, Severity};
use std::collections::BTreeMap;
use std::io::{self, Write};

#[derive(Default)]
struct Totals {
    records: usize,
    bytes: u128,
    pixels: u128,
}

impl Totals {
    fn add(&mut self, asset: &Asset) {
        self.records += 1;
        // At most MAX_ENTRIES lengths (u64) and encoded areas (u32 * u32)
        // fit in u128, even when their sums exceed u64.
        self.bytes += u128::from(asset.bytes);
        self.pixels += u128::from(asset.width) * u128::from(asset.height);
    }

    fn write(&self, out: &mut impl Write, label: &str) -> io::Result<()> {
        writeln!(
            out,
            "{label}: {} record(s); {} file bytes; {} encoded pixels.",
            self.records, self.bytes, self.pixels
        )
    }
}

pub fn write_totals(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    let scope = report.scope();
    writeln!(out, "Toris Asset Doctor | local {scope} inventory totals")?;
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

    let mut formats = BTreeMap::<ImageFormat, Totals>::new();
    let mut all = Totals::default();
    for asset in &report.assets {
        all.add(asset);
        formats.entry(asset.format).or_default().add(asset);
    }
    writeln!(out, "Observed metadata totals by selected format:")?;
    let empty = Totals::default();
    for format in report.selected_formats() {
        formats
            .get(format)
            .unwrap_or(&empty)
            .write(out, &format!("  {}", format.label()))?;
    }
    all.write(out, "Total observed")?;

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
    writeln!(
        out,
        "Each successfully inventoried path counts separately. File bytes are file lengths, not unique content or packaged size."
    )?;
    writeln!(
        out,
        "Encoded pixels sum width x height, not decoded pixels or GPU memory."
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
        "Paths omitted; rerun without --totals for detailed findings, with --summary for counts by code, or with --json for per-file metadata."
    )?;
    writeln!(
        out,
        "Read-only check; no files changed. This is not a full image decoder."
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Issue;

    #[test]
    fn broken_output_writer_propagates_failure() {
        struct Broken;
        impl Write for Broken {
            fn write(&mut self, _bytes: &[u8]) -> io::Result<usize> {
                Err(io::Error::new(io::ErrorKind::BrokenPipe, "fixture"))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        assert_eq!(
            write_totals(&mut Broken, &ScanReport::default())
                .unwrap_err()
                .kind(),
            io::ErrorKind::BrokenPipe
        );
    }

    #[test]
    fn widened_counts_by_format_and_total_never_include_paths_or_messages() {
        let mut report = ScanReport {
            include_jpeg: true,
            include_webp: true,
            complete: false,
            entries_seen: 5,
            issues: vec![
                Issue::warning("TEST_WARNING", "private-a.png", "private message"),
                Issue::error("TEST_ERROR", "private-b.png", "private error"),
            ],
            ..ScanReport::default()
        };
        let w = u32::MAX;
        let bytes = u128::from(u64::MAX);
        let pixels = u128::from(w) * u128::from(w);
        for (format, length, width, height) in [
            (ImageFormat::Png, u64::MAX, w, w),
            (ImageFormat::Jpeg, u64::MAX, w, w),
            (ImageFormat::Png, u64::MAX, w, w),
        ] {
            report.assets.push(Asset {
                format,
                path: "private-name.png".into(),
                width,
                height,
                bytes: length,
            });
        }
        let mut out = Vec::new();
        write_totals(&mut out, &report).unwrap();
        let text = String::from_utf8(out).unwrap();
        assert!(text.contains("Status: incomplete (observed subset only; not exhaustive).\n"));
        assert!(text.contains(&format!(
            "  PNG: 2 record(s); {} file bytes; {} encoded pixels.\n  JPEG: 1 record(s); {bytes} file bytes; {pixels} encoded pixels.\n  WebP: 0 record(s); 0 file bytes; 0 encoded pixels.\nTotal observed: 3 record(s); {} file bytes; {} encoded pixels.\n",
            2 * bytes, 2 * pixels, 3 * bytes, 3 * pixels
        )));
        assert!(text.contains("1 error(s), 1 warning(s) (finding records, not unique files)."));
        assert!(!text.contains("private"));
        assert!(!text.contains("TEST_WARNING"));
        assert!(!text.contains("TEST_ERROR"));
    }
}
