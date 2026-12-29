//! Offline terminal interface. Parsing is independent of filesystem access.
use crate::model::{ImageFormat, Issue, Limits, ScanReport, Severity, MAX_DEPTH, MAX_ENTRIES};
use crate::policy::{AspectRatio, Budgets, DimensionMultiple, ExactDimensions, FormatFileBudget};
use std::collections::BTreeMap;
use std::ffi::OsString;
use std::io::{self, Write};
use std::num::{NonZeroU32, NonZeroU64};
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
  toris-asset-doctor scan ./assets --summary
  toris-asset-doctor scan ./sprites --dimensions
  toris-asset-doctor scan ./assets --totals
  toris-asset-doctor scan ./assets --require-assets --json
  toris-asset-doctor scan ./textures --webp --require-format webp --json
  toris-asset-doctor scan ./assets --min-assets 12 --json
  toris-asset-doctor scan ./assets --min-assets 12 --max-assets 12 --json
  toris-asset-doctor scan ./assets --html > asset-report.html
  toris-asset-doctor scan ./assets --jpeg --json
  toris-asset-doctor scan ./assets --webp --json
  toris-asset-doctor scan ./assets --max-edge-pixels 2048 --max-file-bytes 2097152
  toris-asset-doctor scan ./icons --min-edge-pixels 128
  toris-asset-doctor scan ./sprites --dimension-multiple 16x8
  toris-asset-doctor scan ./sprites --dimension-multiple 16x8 --max-grid-cells 64 --json
  toris-asset-doctor scan ./backgrounds --aspect-ratio 16:9
  toris-asset-doctor scan ./tiles --exact-dimensions 64x32
  toris-asset-doctor scan ./textures --power-of-two
  toris-asset-doctor scan ./textures --lowercase-paths
  toris-asset-doctor scan ./assets --max-relative-path-bytes 96 --json
  toris-asset-doctor scan ./textures --require-unique-filenames --webp --json
  toris-asset-doctor scan ./assets --jpeg --max-total-file-bytes 52428800
  toris-asset-doctor scan ./textures --webp --max-format-total-file-bytes webp:10485760
  toris-asset-doctor scan ./textures --webp --max-total-image-pixels 104857600

Options:
  --json             Print one versioned JSON report instead of text.
  --html             Print one offline HTML report instead of text (not with --json).
  --summary          Print compact finding counts by severity/code.
  --dimensions       Print counts grouped by encoded width, height and format.
  --totals           Print observed counts, file bytes and encoded pixels by selected format.
                     Choose one of --json, --html, --summary, --dimensions or --totals.
  --jpeg             Add .jpg/.jpeg encoded frame metadata (opt-in).
  --webp             Add static .webp encoded metadata (opt-in).
  --require-assets   Warn when a completed scan has no image metadata records.
  --require-format F Warn when a completed scan has no metadata records of F (png, jpeg or webp).
  --min-assets N     Warn when a completed inventory has fewer than N records (1..20000, opt-in).
  --max-assets N     Warn when a completed inventory has more than N records (1..20000, opt-in).
  --max-entries N    Stop after at most N directory entries (1..20000, default 20000).
  --max-depth N      Limit directory recursion (1..32, default 32).
  --max-edge-pixels N  Review sides over N pixels (default 4096).
  --min-edge-pixels N  Review sides under N pixels (off by default).
  --max-file-bytes N   Review files over N bytes (default 8388608).
  --max-image-pixels N Review images over N encoded pixels (off by default).
  --max-total-file-bytes N Review completed inventory totals over N on-disk bytes (opt-in).
  --max-format-total-file-bytes F:N Review completed totals of selected F over N on-disk bytes (opt-in).
  --max-total-image-pixels N Review completed inventory totals over N encoded pixels (opt-in).
  --dimension-multiple WxH Review encoded dimensions not divisible by W and H (opt-in).
  --max-grid-cells N Review aligned images with more than N potential uniform-grid slots.
  --aspect-ratio W:H Review encoded width:height ratios different from W:H (opt-in).
  --exact-dimensions WxH Review encoded sizes different from W by H (opt-in).
  --power-of-two      Review encoded sides that are not powers of two (opt-in).
  --lowercase-paths   Review ASCII uppercase letters in relative asset paths (opt-in).
  --max-relative-path-bytes N Review relative asset keys over N UTF-8 bytes (opt-in).
  --require-unique-filenames Review exact duplicate filenames (including extension) in completed inventories.
  -h, --help         Show this help.
  -V, --version      Show the version.
  --                 Treat the following argument as a literal path.

Exit codes: 0 = complete, no findings; 1 = complete, findings present;
            2 = argument error, scan error, incomplete scan, or output failure.

Budget thresholds are positive decimal integers; edge values fit in u32,
byte and pixel-count values fit in u64. Equality is allowed. See docs/BUDGETS.md.
Dimension multiples use two positive decimal u32 values separated by lowercase x.
--max-grid-cells requires --dimension-multiple WxH and a positive decimal u64.
Exact dimensions use two positive decimal u32 values separated by lowercase x.
Aspect ratios use two positive decimal u32 values separated by a colon.
The minimum edge cannot exceed the effective maximum edge (default 4096).
--min-assets cannot exceed --max-entries or be combined with --require-assets.
--max-assets cannot exceed --max-entries; --min-assets cannot exceed --max-assets.
--require-format accepts one exact lowercase value. jpeg and webp require
--jpeg and --webp respectively; it does not select additional formats.
--max-format-total-file-bytes accepts one lowercase png:N, jpeg:N or webp:N
with a positive decimal u64 byte maximum. jpeg and webp likewise require opt-in.

ROOT defaults to the current folder. Use ./scan or -- scan for a folder named
scan, or ./--name for a folder whose name begins with '-'.

Read-only, local PNG metadata and policy checks. No network, uploads, changes,
or full image decoding. Use an image decoder to verify complete pixel data.
With --jpeg, reports include JPEG frame metadata; JSON uses schema v3 with
explicit formats. JPEG dimensions are encoded, not EXIF-oriented. See
docs/JPEG.md for supported headers and limits.
With --webp, JSON uses schema v4 instead (also with --jpeg); static WebP
metadata only, not animation. See docs/WEBP.md for the supported subset.
";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Format {
    Text,
    Json,
    Html,
    Summary,
    Dimensions,
    Totals,
}

#[derive(Clone, Copy, Debug, Default)]
struct ScanFlags {
    jpeg: bool,
    webp: bool,
    require_assets: bool,
}

#[derive(Debug)]
enum Command {
    Help,
    Version,
    Scan {
        root: PathBuf,
        format: Format,
        limits: Limits,
        budgets: Box<Budgets>,
        flags: ScanFlags,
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

fn budget_value(value: Option<OsString>, flag: &str, maximum: u64) -> Result<u64, String> {
    let error = || usage_error(format!("{flag} needs an integer from 1 to {maximum}."));
    value
        .as_deref()
        .and_then(|s| s.to_str())
        .filter(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse::<u64>().ok())
        .filter(|n| (1..=maximum).contains(n))
        .ok_or_else(error)
}

fn required_format_value(value: Option<OsString>) -> Result<ImageFormat, String> {
    match value.as_deref().and_then(|value| value.to_str()) {
        Some("png") => Ok(ImageFormat::Png),
        Some("jpeg") => Ok(ImageFormat::Jpeg),
        Some("webp") => Ok(ImageFormat::Webp),
        _ => Err(usage_error(
            "--require-format needs exactly one of png, jpeg or webp.",
        )),
    }
}

fn format_file_budget_value(value: Option<OsString>) -> Result<FormatFileBudget, String> {
    let error = || {
        usage_error("--max-format-total-file-bytes needs png:N, jpeg:N or webp:N with a positive decimal integer from 1 to 18446744073709551615.")
    };
    let (name, maximum) = value
        .as_deref()
        .and_then(|s| s.to_str())
        .and_then(|s| s.split_once(':'))
        .ok_or_else(error)?;
    let format = match name {
        "png" => ImageFormat::Png,
        "jpeg" => ImageFormat::Jpeg,
        "webp" => ImageFormat::Webp,
        _ => return Err(error()),
    };
    if maximum.is_empty() || !maximum.bytes().all(|byte| byte.is_ascii_digit()) {
        return Err(error());
    }
    let maximum = maximum.parse::<NonZeroU64>().map_err(|_| error())?;
    Ok(FormatFileBudget { format, maximum })
}

fn positive_pair(value: Option<OsString>, separator: char) -> Option<(NonZeroU32, NonZeroU32)> {
    let parse_side = |side: &str| {
        if side.is_empty() || !side.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        side.parse::<NonZeroU32>().ok()
    };
    value
        .as_deref()
        .and_then(|s| s.to_str())
        .and_then(|s| s.split_once(separator))
        .and_then(|(w, h)| Some((parse_side(w)?, parse_side(h)?)))
}

fn dimension_multiple_value(value: Option<OsString>) -> Result<DimensionMultiple, String> {
    positive_pair(value, 'x')
        .map(|(width, height)| DimensionMultiple { width, height })
        .ok_or_else(|| usage_error("--dimension-multiple needs WIDTHxHEIGHT with positive decimal integers from 1 to 4294967295."))
}

fn aspect_ratio_value(value: Option<OsString>) -> Result<AspectRatio, String> {
    positive_pair(value, ':')
        .map(|(width, height)| AspectRatio { width, height })
        .ok_or_else(|| usage_error("--aspect-ratio needs WIDTH:HEIGHT with positive decimal integers from 1 to 4294967295."))
}

fn exact_dimensions_value(value: Option<OsString>) -> Result<ExactDimensions, String> {
    positive_pair(value, 'x')
        .map(|(width, height)| ExactDimensions { width, height })
        .ok_or_else(|| usage_error("--exact-dimensions needs WIDTHxHEIGHT with positive decimal integers from 1 to 4294967295."))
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
    let mut format = Format::Text;
    let mut limits = Limits::default();
    let mut flags = ScanFlags::default();
    let mut edge_budget = None;
    let mut min_edge_budget = None;
    let mut file_budget = None;
    let mut pixel_budget = None;
    let mut total_file_budget = None;
    let mut format_file_budget = None;
    let mut total_pixel_budget = None;
    let mut min_assets = None;
    let mut max_assets = None;
    let mut required_format = None;
    let mut dimension_multiple = None;
    let mut max_grid_cells = None;
    let mut aspect_ratio = None;
    let mut exact_dimensions = None;
    let mut power_of_two = false;
    let mut lowercase_paths = false;
    let mut max_relative_path_bytes = None;
    let mut require_unique_filenames = false;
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
                Some("--json") if format == Format::Text => {
                    format = Format::Json;
                    continue;
                }
                Some("--html") if format == Format::Text => {
                    format = Format::Html;
                    continue;
                }
                Some("--totals") if format == Format::Text => {
                    format = Format::Totals;
                    continue;
                }
                Some("--totals") if format != Format::Totals => {
                    return Err(usage_error(
                        "Choose only one of --totals, --dimensions, --summary, --json or --html.",
                    ));
                }
                Some("--dimensions" | "--summary" | "--json" | "--html")
                    if format == Format::Totals =>
                {
                    return Err(usage_error(
                        "Choose only one of --totals, --dimensions, --summary, --json or --html.",
                    ));
                }
                Some("--dimensions") if format == Format::Text => {
                    format = Format::Dimensions;
                    continue;
                }
                Some("--dimensions") if format != Format::Dimensions => {
                    return Err(usage_error(
                        "Choose only one of --dimensions, --summary, --json or --html.",
                    ));
                }
                Some("--summary" | "--json" | "--html") if format == Format::Dimensions => {
                    return Err(usage_error(
                        "Choose only one of --dimensions, --summary, --json or --html.",
                    ));
                }
                Some("--summary") if format == Format::Text => {
                    format = Format::Summary;
                    continue;
                }
                Some("--summary") if matches!(format, Format::Json | Format::Html) => {
                    return Err(usage_error(
                        "Choose only one of --summary, --json or --html.",
                    ));
                }
                Some("--json" | "--html") if format == Format::Summary => {
                    return Err(usage_error(
                        "Choose only one of --summary, --json or --html.",
                    ));
                }
                Some("--html") if format == Format::Json => {
                    return Err(usage_error("Choose either --json or --html, not both."));
                }
                Some("--json") if format == Format::Html => {
                    return Err(usage_error("Choose either --json or --html, not both."));
                }
                Some("--jpeg") if !flags.jpeg => {
                    flags.jpeg = true;
                    continue;
                }
                Some("--webp") if !flags.webp => {
                    flags.webp = true;
                    continue;
                }
                Some("--min-assets") if min_assets.is_none() => {
                    min_assets = Some(limit_value(args.next(), "--min-assets", MAX_ENTRIES)?);
                    continue;
                }
                Some("--max-assets") if max_assets.is_none() => {
                    max_assets = Some(limit_value(args.next(), "--max-assets", MAX_ENTRIES)?);
                    continue;
                }
                Some("--require-format") if required_format.is_none() => {
                    required_format = Some(required_format_value(args.next())?);
                    continue;
                }
                Some("--require-assets") if !flags.require_assets => {
                    flags.require_assets = true;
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
                Some("--max-edge-pixels") if edge_budget.is_none() => {
                    edge_budget = Some(budget_value(
                        args.next(),
                        "--max-edge-pixels",
                        u64::from(u32::MAX),
                    )? as u32);
                    continue;
                }
                Some("--min-edge-pixels") if min_edge_budget.is_none() => {
                    min_edge_budget = Some(budget_value(
                        args.next(),
                        "--min-edge-pixels",
                        u64::from(u32::MAX),
                    )? as u32);
                    continue;
                }
                Some("--max-file-bytes") if file_budget.is_none() => {
                    file_budget = Some(budget_value(args.next(), "--max-file-bytes", u64::MAX)?);
                    continue;
                }
                Some("--max-image-pixels") if pixel_budget.is_none() => {
                    pixel_budget = Some(budget_value(args.next(), "--max-image-pixels", u64::MAX)?);
                    continue;
                }
                Some("--max-total-file-bytes") if total_file_budget.is_none() => {
                    total_file_budget = Some(budget_value(
                        args.next(),
                        "--max-total-file-bytes",
                        u64::MAX,
                    )?);
                    continue;
                }
                Some("--max-format-total-file-bytes") if format_file_budget.is_none() => {
                    format_file_budget = Some(format_file_budget_value(args.next())?);
                    continue;
                }
                Some("--max-total-image-pixels") if total_pixel_budget.is_none() => {
                    total_pixel_budget = Some(budget_value(
                        args.next(),
                        "--max-total-image-pixels",
                        u64::MAX,
                    )?);
                    continue;
                }
                Some("--dimension-multiple") if dimension_multiple.is_none() => {
                    dimension_multiple = Some(dimension_multiple_value(args.next())?);
                    continue;
                }
                Some("--max-grid-cells") if max_grid_cells.is_none() => {
                    max_grid_cells =
                        NonZeroU64::new(budget_value(args.next(), "--max-grid-cells", u64::MAX)?);
                    continue;
                }
                Some("--aspect-ratio") if aspect_ratio.is_none() => {
                    aspect_ratio = Some(aspect_ratio_value(args.next())?);
                    continue;
                }
                Some("--exact-dimensions") if exact_dimensions.is_none() => {
                    exact_dimensions = Some(exact_dimensions_value(args.next())?);
                    continue;
                }
                Some("--power-of-two") if !power_of_two => {
                    power_of_two = true;
                    continue;
                }
                Some("--lowercase-paths") if !lowercase_paths => {
                    lowercase_paths = true;
                    continue;
                }
                Some("--max-relative-path-bytes") if max_relative_path_bytes.is_none() => {
                    max_relative_path_bytes = NonZeroU64::new(budget_value(
                        args.next(),
                        "--max-relative-path-bytes",
                        u64::MAX,
                    )?);
                    continue;
                }
                Some("--require-unique-filenames") if !require_unique_filenames => {
                    require_unique_filenames = true;
                    continue;
                }
                Some(
                    "--json"
                    | "--html"
                    | "--summary"
                    | "--dimensions"
                    | "--totals"
                    | "--jpeg"
                    | "--webp"
                    | "--require-assets"
                    | "--require-format"
                    | "--min-assets"
                    | "--max-assets"
                    | "--max-entries"
                    | "--max-depth"
                    | "--max-edge-pixels"
                    | "--min-edge-pixels"
                    | "--max-file-bytes"
                    | "--max-image-pixels"
                    | "--max-total-file-bytes"
                    | "--max-format-total-file-bytes"
                    | "--max-total-image-pixels"
                    | "--dimension-multiple"
                    | "--max-grid-cells"
                    | "--aspect-ratio"
                    | "--exact-dimensions"
                    | "--power-of-two"
                    | "--lowercase-paths"
                    | "--max-relative-path-bytes"
                    | "--require-unique-filenames",
                ) => {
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
    if let Some(minimum) = min_assets {
        if flags.require_assets {
            return Err(usage_error(
                "Choose either --min-assets or --require-assets, not both.",
            ));
        }
        if minimum > limits.max_entries {
            return Err(usage_error(format!(
                "--min-assets ({minimum}) cannot exceed the effective --max-entries ({}).",
                limits.max_entries
            )));
        }
    }
    if let Some(maximum) = max_assets {
        if maximum > limits.max_entries {
            return Err(usage_error(format!(
                "--max-assets ({maximum}) cannot exceed the effective --max-entries ({}).",
                limits.max_entries
            )));
        }
        if let Some(minimum) = min_assets {
            if minimum > maximum {
                return Err(usage_error(format!(
                    "--min-assets ({minimum}) cannot exceed --max-assets ({maximum})."
                )));
            }
        }
    }
    match required_format {
        Some(ImageFormat::Jpeg) if !flags.jpeg => {
            return Err(usage_error("--require-format jpeg needs --jpeg; the requirement does not select additional formats."));
        }
        Some(ImageFormat::Webp) if !flags.webp => {
            return Err(usage_error("--require-format webp needs --webp; the requirement does not select additional formats."));
        }
        _ => (),
    }
    if let Some(budget) = format_file_budget {
        match budget.format {
            ImageFormat::Jpeg if !flags.jpeg => return Err(usage_error("--max-format-total-file-bytes jpeg:N needs --jpeg; the budget does not select additional formats.")),
            ImageFormat::Webp if !flags.webp => return Err(usage_error("--max-format-total-file-bytes webp:N needs --webp; the budget does not select additional formats.")),
            _ => (),
        }
    }
    if max_grid_cells.is_some() && dimension_multiple.is_none() {
        return Err(usage_error(
            "--max-grid-cells requires --dimension-multiple WIDTHxHEIGHT.",
        ));
    }
    let defaults = Budgets::default();
    let max_edge_pixels = edge_budget.unwrap_or(defaults.max_edge_pixels);
    if let Some(minimum) = min_edge_budget {
        if minimum > max_edge_pixels {
            return Err(usage_error(format!(
                "--min-edge-pixels ({minimum}) cannot exceed the effective --max-edge-pixels ({max_edge_pixels}). Set a higher maximum if needed."
            )));
        }
    }
    Ok(Command::Scan {
        root: root.unwrap_or_else(|| PathBuf::from(".")),
        format,
        limits,
        budgets: Box::new(Budgets {
            max_edge_pixels,
            min_edge_pixels: min_edge_budget,
            max_file_bytes: file_budget.unwrap_or(defaults.max_file_bytes),
            max_image_pixels: pixel_budget,
            max_total_file_bytes: total_file_budget,
            max_format_total_file_bytes: format_file_budget,
            max_total_image_pixels: total_pixel_budget,
            min_assets,
            max_assets,
            required_format,
            dimension_multiple,
            max_grid_cells,
            aspect_ratio,
            exact_dimensions,
            power_of_two,
            lowercase_paths,
            max_relative_path_bytes,
            require_unique_filenames,
        }),
        flags,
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

pub(crate) fn unsafe_direction(c: char) -> bool {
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

fn write_json(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    write!(
        out,
        "{{\"schema_version\":{},\"complete\":{},\"entries_seen\":{}",
        if report.include_webp {
            4
        } else if report.include_jpeg {
            3
        } else {
            1
        },
        report.complete,
        report.entries_seen
    )?;
    if report.include_webp {
        write!(out, ",\"selected_formats\":[")?;
        for (index, format) in report.selected_formats().iter().enumerate() {
            if index > 0 {
                write!(out, ",")?;
            }
            write!(out, "\"{}\"", format.wire())?;
        }
        write!(out, "]")?;
    }
    write!(out, ",\"assets\":[")?;
    for (i, asset) in report.assets.iter().enumerate() {
        if i > 0 {
            write!(out, ",")?;
        }
        write!(out, "{{\"path\":")?;
        quoted(out, &asset.path)?;
        if report.explicit_formats() {
            write!(out, ",\"format\":\"{}\"", asset.format.wire())?;
        }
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
    writeln!(out, "]}}")
}

fn write_human(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    let warning_count = report
        .issues
        .iter()
        .filter(|i| i.severity == Severity::Warning)
        .count();
    let error_count = report.issues.len() - warning_count;
    let scope = report.scope();
    writeln!(out, "Toris Asset Doctor | local {scope} preflight")?;
    writeln!(
        out,
        "Checked {} directory entries; {} {scope} metadata record(s).",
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
            writeln!(out, "No {scope} metadata records found. Choose your asset folder if you meant to check {scope} files.")?;
        } else {
            writeln!(out, "No findings in the metadata and policy checks.")?;
        }
    } else {
        writeln!(out, "{error_count} error(s), {warning_count} warning(s). Review the files and run the check again.")?;
    }
    if !report.assets.is_empty() {
        if report.explicit_formats() {
            writeln!(
                out,
                "Use --json or --html for per-file formats, dimensions and byte sizes."
            )?;
        } else {
            writeln!(out, "Use --json for per-file dimensions and byte sizes.")?;
        }
    }
    if report.include_jpeg {
        writeln!(
            out,
            "JPEG dimensions are encoded frame dimensions; EXIF orientation is not applied."
        )?;
    }
    if report.include_webp {
        writeln!(out, "WebP dimensions are encoded static dimensions; animation is not inventoried and EXIF orientation is not applied.")?;
    }
    writeln!(
        out,
        "Read-only check; no files changed. This is not a full image decoder."
    )
}

// Retain only counts per severity and code, never a path or message.
// Count records rather than unique paths; order matches the HTML breakdown.
fn write_summary(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    let scope = report.scope();
    writeln!(out, "Toris Asset Doctor | local {scope} preflight summary")?;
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
    let errors = report
        .issues
        .iter()
        .filter(|i| i.severity == Severity::Error)
        .count();
    let warnings = report.issues.len() - errors;
    writeln!(
        out,
        "{errors} error(s), {warnings} warning(s) (finding records, not unique files)."
    )?;
    for (severity, label) in [(Severity::Error, "Errors"), (Severity::Warning, "Warnings")] {
        let mut counts = BTreeMap::<&'static str, usize>::new();
        for issue in report
            .issues
            .iter()
            .filter(|issue| issue.severity == severity)
        {
            *counts.entry(issue.code).or_insert(0) += 1;
        }
        if counts.is_empty() {
            continue;
        }
        let mut counts: Vec<_> = counts.into_iter().collect();
        counts.sort_unstable_by(|(a_code, a_count), (b_code, b_count)| {
            b_count.cmp(a_count).then_with(|| a_code.cmp(b_code))
        });
        writeln!(out, "{label} by code:")?;
        for (code, count) in counts {
            writeln!(out, "  {}: {count}", terminal_text(code))?;
        }
    }
    if report.complete && report.assets.is_empty() {
        writeln!(out, "No {scope} metadata records found.")?;
    } else if report.complete && report.issues.is_empty() {
        writeln!(out, "No findings in the metadata and policy checks.")?;
    }
    writeln!(
        out,
        "Details omitted; rerun without --summary for paths and messages."
    )?;
    writeln!(
        out,
        "Read-only check; no files changed. This is not a full image decoder."
    )
}

fn failed_report(message: String, flags: ScanFlags) -> ScanReport {
    ScanReport {
        include_jpeg: flags.jpeg,
        include_webp: flags.webp,
        assets: Vec::new(),
        issues: vec![Issue::error("SCAN_FAILED", "", message)],
        complete: false,
        entries_seen: 0,
    }
}

fn scan_and_report(
    root: &Path,
    limits: &Limits,
    budgets: &Budgets,
    format: Format,
    flags: ScanFlags,
    out: &mut impl Write,
    err: &mut impl Write,
) -> io::Result<u8> {
    let result = if flags.webp {
        crate::scan::scan_with_webp(root, limits, flags.jpeg)
    } else if flags.jpeg {
        crate::scan::scan_with_jpeg(root, limits)
    } else {
        crate::scan::scan(root, limits)
    };
    let mut report = match result {
        Ok(report) => report,
        Err(message)
            if matches!(
                format,
                Format::Text | Format::Summary | Format::Dimensions | Format::Totals
            ) =>
        {
            writeln!(err, "toris-asset-doctor: {}", terminal_text(&message))?;
            return Ok(2);
        }
        Err(message) => failed_report(message, flags),
    };
    report
        .issues
        .extend(crate::policy::evaluate(&report.assets, budgets));
    if let Some(issue) = crate::policy::evaluate_total_file_bytes(&report, budgets) {
        report.issues.push(issue);
    }
    if let Some(issue) = crate::policy::evaluate_format_total_file_bytes(&report, budgets) {
        report.issues.push(issue);
    }
    if let Some(issue) = crate::policy::evaluate_total_image_pixels(&report, budgets) {
        report.issues.push(issue);
    }
    if let Some(issue) = crate::policy::evaluate_min_assets(&report, budgets) {
        report.issues.push(issue);
    }
    if let Some(issue) = crate::policy::evaluate_max_assets(&report, budgets) {
        report.issues.push(issue);
    }
    if let Some(issue) = crate::policy::evaluate_required_format(&report, budgets) {
        report.issues.push(issue);
    }
    let filename_conflicts = crate::policy::evaluate_unique_filenames(&report, budgets);
    report.issues.extend(filename_conflicts);
    // Only a completed scan can establish that its selected inventory is
    // empty. An incomplete scan already fails with exit 2 and must not imply
    // that no image metadata exists outside the observed subset.
    if flags.require_assets && report.complete && report.assets.is_empty() {
        let scope = report.scope();
        report.issues.push(Issue::warning(
            "ASSET_INVENTORY_EMPTY",
            "",
            format!("No {scope} metadata records were read successfully. Check the asset folder and selected formats; review any header or path findings."),
        ));
    }
    report.sort();
    let code = if !report.complete {
        2
    } else if report.issues.is_empty() {
        0
    } else {
        1
    };
    match format {
        Format::Text => write_human(out, &report)?,
        Format::Summary => write_summary(out, &report)?,
        Format::Dimensions => crate::report_dimensions::write_dimensions(out, &report)?,
        Format::Totals => crate::report_totals::write_totals(out, &report)?,
        Format::Json => write_json(out, &report)?,
        Format::Html => {
            crate::report_html::write_html(out, &report, limits, budgets, flags.require_assets)?
        }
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
            format,
            limits,
            budgets,
            flags,
        }) => scan_and_report(&root, &limits, &budgets, format, flags, out, err),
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
            root,
            format,
            limits,
            budgets,
            flags,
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
        assert_eq!(format, Format::Json);
        assert!(!flags.jpeg && !flags.require_assets);
        assert_eq!(*budgets, Budgets::default());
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
            &["--jpeg", "--jpeg"][..],
            &["--jpeg", "--duplicates"][..],
            &["--duplicates", "--jpeg"][..],
            &["--html", "--html"][..],
            &["--json", "--html"][..],
            &["--html", "--json"][..],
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
            matches!(parsed(&["--", "--json"]), Ok(Command::Scan { root, format:Format::Text, .. }) if root==PathBuf::from("--json"))
        );
    }

    #[test]
    fn compact_summary_counts_severity_and_code_without_paths_or_messages() {
        let report = ScanReport {
            include_jpeg: true,
            include_webp: true,
            assets: Vec::new(),
            issues: vec![
                Issue::warning("Z_CODE", "private-a.png", "message-a"),
                Issue::error("Z_CODE", "private-b.png", "message-b"),
                Issue::warning("A_CODE", "", "message-c"),
                Issue::warning("M_CODE", "private-a.png", "message-d"),
                Issue::warning("M_CODE", "private-a.png", "message-e"),
                Issue::error("A_CODE", "", "message-f"),
                Issue::error("A_CODE", "private-c.png", "message-g"),
            ],
            complete: false,
            entries_seen: 9,
        };
        let mut output = Vec::new();
        write_summary(&mut output, &report).unwrap();
        assert_eq!(
            String::from_utf8(output).unwrap(),
            concat!(
                "Toris Asset Doctor | local PNG/JPEG/WebP preflight summary\n",
                "Checked 9 directory entries; 0 PNG/JPEG/WebP metadata record(s).\n",
                "Status: incomplete (observed subset only; not exhaustive).\n",
                "3 error(s), 4 warning(s) (finding records, not unique files).\n",
                "Errors by code:\n",
                "  A_CODE: 2\n",
                "  Z_CODE: 1\n",
                "Warnings by code:\n",
                "  M_CODE: 2\n",
                "  A_CODE: 1\n",
                "  Z_CODE: 1\n",
                "Details omitted; rerun without --summary for paths and messages.\n",
                "Read-only check; no files changed. This is not a full image decoder.\n",
            )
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
