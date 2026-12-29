//! Self-contained, offline HTML view of the same sorted report as --json.
//! Dynamic content is text only; no asset bytes, scripts, external resources,
//! generated links to files, absolute root, timestamps or filesystem writes.
use crate::model::{Asset, ImageFormat, Issue, Limits, ScanReport, Severity};
use crate::policy::{
    observed_format_total_file_bytes, observed_total_file_bytes, observed_total_image_pixels,
    Budgets, FormatFileBudget,
};
use std::collections::BTreeMap;
use std::io::{self, Write};

const HEADER: &str = r#"<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>Toris Asset Doctor report</title>
<style>
:root{color-scheme:light;--bg:#edf3f4;--surface:#fff;--ink:#142b37;--muted:#465d67;--line:#cbd9df;--teal:#096b65;--warn:#794409;--bad:#9c2635}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{width:min(1060px,100%);margin:auto;padding:clamp(12px,4vw,42px)}
.hero,.panel,.notes{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:clamp(14px,3vw,28px);min-width:0}
.hero{border-top:4px solid var(--teal)}
.panel,.notes{margin-top:14px}
h1,h2,p,dl,dd{margin:0}h1{font-size:clamp(1.65rem,4vw,2.4rem);line-height:1.2;letter-spacing:-.025em}
h2{font-size:1.25rem;line-height:1.35}
.eyebrow{font-size:.76rem;font-weight:720;letter-spacing:.075em;color:var(--teal);margin-bottom:6px}
.lead,.scope,.hint,.notes{color:var(--muted)}
.lead{margin-top:9px}
.status{display:inline-block;padding:7px 11px;margin:16px 0 8px;border-radius:7px;font-weight:750;text-wrap:balance}
.status.pass{background:#e0f5ed;color:#135a44}.status.empty{background:#e6eef1;color:var(--ink)}
.status.warning{background:#fff0d5;color:var(--warn)}.status.error{background:#fbe7e9;color:var(--bad)}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:16px}
.metric{padding:10px;border:1px solid var(--line);border-radius:8px;min-width:0;overflow-wrap:anywhere}
.metric dt,.hint{color:var(--muted);font-size:.87rem}
.metric dt{font-weight:650}.metric dd{font-size:1.65rem;font-weight:720;font-variant-numeric:tabular-nums;line-height:1.35}
.metric.warning dd{color:var(--warn)}.metric.error dd{color:var(--bad)}
.format-summary{margin-top:16px;padding-top:12px;border-top:1px solid var(--line)}
.format-summary>.hint{margin-top:8px}
.format-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr));gap:8px;margin-top:8px}
.format-card{padding:10px;border:1px solid var(--line);border-radius:8px;min-width:0;overflow-wrap:anywhere}
.format-card dt{font-weight:720;color:var(--teal)}
.format-card dd{font-size:.87rem;color:var(--muted)}
.format-count,.format-bytes,.format-pixels{color:var(--ink);font-weight:700}
.jump{display:flex;flex-wrap:wrap;gap:7px;margin-top:12px}
.section-return{padding:12px 14px}
.jump a,.section-return a{color:var(--teal);font-weight:700;text-decoration:none;border:1px solid var(--line);padding:9px 12px;min-height:44px;display:inline-flex;align-items:center;border-radius:6px}
.jump a:hover,.section-return a:hover{background:#e6f2f1;text-decoration:underline}
a:focus-visible,summary:focus-visible,#report-title:focus,#finding-code-title:focus{outline:3px solid #1f5bbb;outline-offset:3px}
section[id],details[id],#report-title,#finding-code-title{scroll-margin-top:12px}
.panel>.hint{margin-top:5px}
.group,.inventory-details,.rank-details{border:1px solid var(--line);border-radius:8px;margin-top:12px}
summary{cursor:pointer;font-weight:730;padding:10px 12px;min-height:44px;overflow-wrap:anywhere}
summary:hover{background:#edf5f5}
details[open]>summary{border-bottom:1px solid var(--line)}
.group.error summary{color:var(--bad)}.group.warning summary{color:var(--warn)}.group.empty-group summary{color:var(--muted)}
.finding-code-summary{margin-top:12px;padding:12px;border:1px solid var(--line);border-radius:8px;min-width:0}
.finding-code-summary h3,.finding-code-summary h4{margin:0;line-height:1.4}
.finding-code-summary h3{font-size:1.05rem}
.finding-code-summary h4{font-size:.94rem}
.finding-code-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px;margin-top:10px}
.finding-code-block{min-width:0}
.finding-code-block.error h4{color:var(--bad)}.finding-code-block.warning h4{color:var(--warn)}
.finding-code-list{margin-top:4px}
.finding-code-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;align-items:start;padding:6px 0;border-bottom:1px solid var(--line)}
.finding-code-row:last-child{border-bottom:0}
.finding-code-row dt{min-width:0;overflow-wrap:anywhere;font-size:.87rem}
.finding-code-row dd{font-weight:720;font-variant-numeric:tabular-nums;text-align:right}
.finding-code-summary>.hint{margin-top:8px}
.entry{padding:12px 14px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.entry:last-child{border-bottom:0}.entry .path{display:block;font-weight:700;margin:6px 0 3px}
.badge{display:inline-block;font-size:.78rem;font-weight:730;padding:1px 7px;border-radius:5px;background:#e6eef1;color:var(--ink);margin-right:7px}
.badge.error{background:#fbe7e9;color:var(--bad)}.badge.warning{background:#fff0d5;color:var(--warn)}
code,.number{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-variant-numeric:tabular-nums}
.path,.message{white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:isolate}
.message{margin-top:4px}
.empty-note{padding:12px 14px;color:var(--muted);overflow-wrap:anywhere}
.rank-hint{padding:10px 12px 0}
.rank-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding:12px}
.rank-grid section{min-width:0;border:1px solid var(--line);border-radius:8px;padding:12px}
.rank-grid h3{margin:0;font-size:1rem;line-height:1.4}
.rank-list{margin:8px 0 0;padding-inline-start:1.5rem}
.rank-list li{padding:8px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.rank-list li:last-child{border-bottom:0}
.rank-list li::marker{color:var(--teal);font-weight:700}
.rank-value{font-weight:720}
.rank-list .path{display:block;margin-top:4px}
.inventory-content{padding:0 8px}
table{table-layout:fixed;border-collapse:collapse;width:100%}
col.metadata{width:39%}
th,td{text-align:left;vertical-align:top;padding:8px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
th{color:var(--muted);font-size:.84rem}.metadata-value,th:last-child{text-align:right}
.metadata-value span{display:block}.byte-size{color:var(--muted)}tbody tr:last-child td{border-bottom:0}
.notes{font-size:.88rem}
@media print{.section-return,.jump .finding-code-jump{display:none}#report-title:focus,#finding-code-title:focus{outline:none}}
@media(max-width:640px){.rank-grid{grid-template-columns:minmax(0,1fr);gap:8px;padding:8px}}
@media(max-width:470px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.hero,.panel,.notes{border-radius:8px}.jump a{flex:1 1 104px;justify-content:center}.inventory-content{padding:0 4px}th,td{padding:7px 4px;font-size:.82rem}col.metadata{width:46%}}
@media screen and (prefers-color-scheme:dark){
:root{color-scheme:dark;--bg:#101b22;--surface:#182a34;--ink:#e8f2f4;--muted:#adc2ce;--line:#697f8d;--teal:#6cd7ca;--warn:#ffd08a;--bad:#ffabb5}
.status.pass{background:#183d33;color:#8ce0b5}.status.empty,.badge{background:#24404a}
.status.warning,.badge.warning{background:#462f16}.status.error,.badge.error{background:#4a232a}
.jump a:hover,.section-return a:hover,summary:hover{background:#203b40}
a:focus-visible,summary:focus-visible,#report-title:focus,#finding-code-title:focus{outline-color:#8fbeff}
}
"#;

// This style is only emitted when the folder summary is present; small
// reports or scans with just one group retain their existing HTML bytes.
const FOLDER_STYLE: &str = r#".folder-summary{margin-top:12px;padding:12px;border:1px solid var(--line);border-radius:8px;min-width:0}
.folder-summary h3{margin:0;font-size:1.05rem;line-height:1.4}
.folder-summary .hint{margin-top:5px}
.folder-list{margin-top:8px}
.folder-row{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px;align-items:start;padding:8px 0;border-bottom:1px solid var(--line)}
.folder-row:last-child{border-bottom:0;padding-bottom:0}
.folder-row dt,.folder-row dd{min-width:0;overflow-wrap:anywhere}
.folder-row dt{font-weight:700}.folder-row dd{color:var(--muted);font-size:.87rem;text-align:right}
.folder-row dd>span{display:block}.folder-count,.folder-bytes{color:var(--ink);font-weight:700}
@media(max-width:470px){.folder-row{grid-template-columns:minmax(0,1fr);gap:2px}.folder-row dd{text-align:left}}
"#;

// Add these styles only when the rankings exist, keeping short reports
// byte-for-byte unchanged. The links are ordinary document fragments.
const RANK_LINK_STYLE: &str = r#".rank-link{display:block;min-height:44px;padding:4px 0;color:var(--teal);overflow-wrap:anywhere;text-decoration:underline}
.rank-link .rank-jump-label{display:block;font-size:.87rem;font-weight:650}
tr[id^="inventory-row-"]{scroll-margin-top:12px}
tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline:3px solid #1f5bbb;outline-offset:-3px}
@media screen and (prefers-color-scheme:dark){tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline-color:#8fbeff}}
@media print{.rank-link{color:var(--ink);text-decoration:none;padding:0;min-height:0}.rank-link:focus-visible,tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline:none}.rank-link .rank-jump-label,.rank-jump-instruction{display:none}}
"#;

const HEADER_BODY: &str = r#"</style></head><body><main>
<header class="hero" aria-labelledby="report-title">
"#;

const HEADER_END: &str = r#"<p class="eyebrow">TORIS / ASSET DOCTOR · LOCAL PNG PREFLIGHT</p>
<h1 id="report-title" tabindex="-1">Asset Doctor report</h1>
<p class="lead">Review PNG metadata and portability or budget findings before your app or game ships.</p>
"#;

const HEADER_END_MIXED: &str = r#"<p class="eyebrow">TORIS / ASSET DOCTOR · LOCAL PNG/JPEG PREFLIGHT</p>
<h1 id="report-title" tabindex="-1">Asset Doctor report</h1>
<p class="lead">Review PNG/JPEG header metadata and portability or budget findings before your app or game ships.</p>
"#;

// Use the same terminal-control handling as text/JSON, plus invisible legacy
// format controls and BOM for the static display. Escape HTML delimiters only
// after considering control characters. No untrusted string is an attribute.
fn text(out: &mut impl Write, value: &str) -> io::Result<()> {
    for c in value.chars() {
        match c {
            '&' => write!(out, "&amp;")?,
            '<' => write!(out, "&lt;")?,
            '>' => write!(out, "&gt;")?,
            '"' => write!(out, "&quot;")?,
            '\'' => write!(out, "&#39;")?,
            c if c.is_control()
                || crate::cli::unsafe_direction(c)
                || matches!(c, '\u{206a}'..='\u{206f}' | '\u{feff}') =>
            {
                write!(out, "{}", c.escape_default())?;
            }
            c => write!(out, "{c}")?,
        }
    }
    Ok(())
}

fn path_code(out: &mut impl Write, value: &str) -> io::Result<()> {
    write!(out, r#"<code class="path" dir="ltr">"#)?;
    text(
        out,
        if value.is_empty() {
            "(scan root)"
        } else {
            value
        },
    )?;
    write!(out, "</code>")
}

fn path(out: &mut impl Write, value: &str) -> io::Result<()> {
    path_code(out, value)?;
    path_note(out, value)
}

// Only these two ambiguities get a note. Other Unicode spacing/shaping and
// ordinary interior spaces are intentionally untouched. Component positions
// count the original Unicode scalar values (not rendered glyphs/UTF-16 units).
fn has_path_note(value: &str) -> bool {
    value.split('/').any(|component| {
        component.starts_with(' ') || component.ends_with(' ') || component.contains('\u{200b}')
    })
}

fn path_note(out: &mut impl Write, value: &str) -> io::Result<()> {
    path_note_with_rank_id(out, value, None)
}

fn path_note_with_rank_id(
    out: &mut impl Write,
    value: &str,
    rank_id: Option<usize>,
) -> io::Result<()> {
    let mut opened = false;
    for (index, component) in value.split('/').enumerate() {
        let leading = component.bytes().take_while(|&b| b == b' ').count();
        let trailing = component.bytes().rev().take_while(|&b| b == b' ').count();
        let zero_width = component.chars().filter(|&c| c == '\u{200b}').count();
        if leading == 0 && trailing == 0 && zero_width == 0 {
            continue;
        }
        if opened {
            write!(out, "; ")?;
        } else {
            write!(out, r#"<p class="hint path-note""#)?;
            if let Some(rank_id) = rank_id {
                write!(out, r#" id="rank-path-note-{rank_id}""#)?;
            }
            write!(out, "><strong>Path note:</strong> ")?;
            opened = true;
        }
        write!(out, "component {}: ", index + 1)?;
        let space_word = |count| if count == 1 { "space" } else { "spaces" };
        if leading != 0 && leading == component.len() {
            // An all-space component has coincident leading and trailing
            // runs. Count it once, without losing the literal path.
            write!(
                out,
                "entire component is {leading} ASCII {} (U+0020)",
                space_word(leading)
            )?;
        } else {
            if leading != 0 {
                write!(
                    out,
                    "{leading} leading ASCII {} (U+0020)",
                    space_word(leading)
                )?;
            }
            if trailing != 0 {
                if leading != 0 {
                    write!(out, ", ")?;
                }
                write!(
                    out,
                    "{trailing} trailing ASCII {} (U+0020)",
                    space_word(trailing)
                )?;
            }
        }
        if zero_width != 0 {
            if leading != 0 || trailing != 0 {
                write!(out, ", ")?;
            }
            write!(
                out,
                "{zero_width} zero-width {} (U+200B) at 1-based scalar position{} ",
                space_word(zero_width),
                if zero_width == 1 { "" } else { "s" }
            )?;
            // Stream consecutive positions as ranges: no vector of positions,
            // no rescans per character, and no untrusted path text in the note.
            let mut positions = component
                .chars()
                .enumerate()
                .filter_map(|(i, c)| (c == '\u{200b}').then_some(i + 1))
                .peekable();
            let mut first = true;
            while let Some(start) = positions.next() {
                let mut end = start;
                while positions.peek() == Some(&(end + 1)) {
                    end += 1;
                    let _ = positions.next();
                }
                if !first {
                    write!(out, ", ")?;
                }
                write!(out, "{start}")?;
                if end != start {
                    write!(out, "–{end}")?;
                }
                first = false;
            }
        }
    }
    if opened {
        write!(out, "</p>")?;
    }
    Ok(())
}

fn metric(out: &mut impl Write, class: &str, label: &str, count: usize) -> io::Result<()> {
    // Only called with constant labels/classes and actual counts.
    writeln!(
        out,
        r#"<div class="metric {class}"><dt>{label}</dt><dd>{count}</dd></div>"#
    )
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
struct FormatTotal {
    records: usize,
    bytes: u128,
    pixels: u128,
}

fn format_index(format: ImageFormat) -> usize {
    match format {
        ImageFormat::Png => 0,
        ImageFormat::Jpeg => 1,
        ImageFormat::Webp => 2,
    }
}

fn format_totals(assets: &[Asset]) -> [FormatTotal; 3] {
    let mut totals = [FormatTotal::default(); 3];
    for asset in assets {
        let index = format_index(asset.format);
        totals[index].records += 1;
        // A sum of up to MAX_ENTRIES u64 file lengths can exceed u64.
        totals[index].bytes += u128::from(asset.bytes);
        // A sum of MAX_ENTRIES encoded u32 × u32 areas also fits u128
        // but can exceed u64. No pixels are decoded or allocated here.
        totals[index].pixels += u128::from(asset.width) * u128::from(asset.height);
    }
    totals
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
struct MetadataTotal {
    records: usize,
    bytes: u128,
}

const FOLDER_SUMMARY_MIN_RECORDS: usize = 20;
const FOLDER_SUMMARY_MAX_GROUPS: usize = 5;

#[derive(Debug, Eq, PartialEq)]
struct FolderSummary<'a> {
    // None denotes records directly in the scan root. It cannot alias a
    // literal folder, even one named like the root or remainder label.
    ranked: Vec<(Option<&'a str>, MetadataTotal)>,
    remaining_groups: usize,
    remaining: MetadataTotal,
}

fn folder_totals(assets: &[Asset]) -> Option<FolderSummary<'_>> {
    if assets.len() < FOLDER_SUMMARY_MIN_RECORDS {
        return None;
    }
    let mut totals = BTreeMap::<Option<&str>, MetadataTotal>::new();
    let mut all = MetadataTotal::default();
    for asset in assets {
        // Paths already use scan-relative '/'-separated components. Group
        // by the literal first directory only, without opening any paths.
        let folder = asset.path.split_once('/').map(|(first, _)| first);
        let total = totals.entry(folder).or_default();
        total.records += 1;
        total.bytes += u128::from(asset.bytes);
        all.records += 1;
        all.bytes += u128::from(asset.bytes);
    }
    if totals.len() < 2 {
        return None;
    }
    let group_count = totals.len();
    // Keep only the top five group totals; the map holds one entry per
    // exact observed group, not per record or descendant.
    let mut ranked = Vec::<(Option<&str>, MetadataTotal)>::with_capacity(FOLDER_SUMMARY_MAX_GROUPS);
    for (folder, total) in totals {
        let position = ranked
            .iter()
            .position(|(leader, value)| {
                total.bytes > value.bytes || (total.bytes == value.bytes && folder < *leader)
            })
            .unwrap_or(ranked.len());
        if position < FOLDER_SUMMARY_MAX_GROUPS {
            if ranked.len() == FOLDER_SUMMARY_MAX_GROUPS {
                ranked.pop();
            }
            ranked.insert(position, (folder, total));
        }
    }
    // The remainder includes every other group (including root when it is
    // not ranked), with exact count and bytes and no duplicate records.
    for (_, total) in &ranked {
        all.records -= total.records;
        all.bytes -= total.bytes;
    }
    Some(FolderSummary {
        remaining_groups: group_count - ranked.len(),
        ranked,
        remaining: all,
    })
}

fn folder_row_values(out: &mut impl Write, total: MetadataTotal) -> io::Result<()> {
    writeln!(
        out,
        r#"</dt><dd><span>Metadata records: <span class="number folder-count">{}</span></span><span>File bytes: <span class="number folder-bytes">{}</span></span></dd></div>"#,
        total.records, total.bytes
    )
}

fn folder_summary(
    out: &mut impl Write,
    summary: &FolderSummary<'_>,
    complete: bool,
) -> io::Result<()> {
    write!(
        out,
        r#"<section class="folder-summary" aria-labelledby="folder-summary-title" aria-describedby="folder-summary-hint"><h3 id="folder-summary-title">Observed metadata by top-level folder</h3><p class="hint" id="folder-summary-hint">Each successfully inventoried record belongs to its first relative folder, or to files directly at the scan root. Up to five groups ranked by summed file bytes; ties use root first, then literal folder name order. Remaining groups are combined, including root if it falls outside the top five. File bytes sum reported file lengths, not physical disk use, installed size or decoded memory."#
    )?;
    if !complete {
        write!(out, " Observed subset only — the scan was incomplete.")?;
    }
    writeln!(out, r#"</p><dl class="folder-list">"#)?;
    for (folder, total) in &summary.ranked {
        write!(out, r#"<div class="folder-row"><dt>"#)?;
        if let Some(name) = folder {
            write!(out, "Folder: ")?;
            path(out, name)?;
        } else {
            write!(
                out,
                r#"<span class="folder-root">Files at scan root</span>"#
            )?;
        }
        folder_row_values(out, *total)?;
    }
    if summary.remaining_groups != 0 {
        write!(
            out,
            r#"<div class="folder-row"><dt><span class="folder-other">Other {} {}</span>"#,
            summary.remaining_groups,
            if summary.remaining_groups == 1 {
                "group"
            } else {
                "groups"
            }
        )?;
        folder_row_values(out, summary.remaining)?;
    }
    writeln!(out, "</dl></section>")
}

fn format_summary(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    writeln!(
        out,
        r#"<section class="format-summary" aria-labelledby="format-summary-title" aria-describedby="format-summary-hint"><h2 id="format-summary-title">Observed metadata by format</h2><dl class="format-grid">"#
    )?;
    let totals = format_totals(&report.assets);
    for &format in report.selected_formats() {
        let total = totals[format_index(format)];
        writeln!(
            out,
            r#"<div class="format-card"><dt>{}</dt><dd>Metadata records: <span class="number format-count">{}</span></dd><dd>File bytes: <span class="number format-bytes">{}</span></dd><dd>Encoded pixels: <span class="number format-pixels">{}</span></dd></div>"#,
            format.label(),
            total.records,
            total.bytes,
            total.pixels
        )?;
    }
    write!(
        out,
        r#"</dl><p class="hint format-hint" id="format-summary-hint">Only records with successfully read headers are counted; malformed or unread headers are excluded. File bytes sum the reported file lengths, not physical disk use or decoded memory. Encoded pixels sum width × height of those records, not decoded or GPU memory."#
    )?;
    if !report.complete {
        write!(out, " Observed subset only — the scan was incomplete.")?;
    }
    writeln!(out, "</p></section>")
}

fn setting(out: &mut impl Write, option: &str, value: impl std::fmt::Display) -> io::Result<()> {
    write!(out, r#"<tr><th scope="row"><code>"#)?;
    text(out, option)?;
    write!(out, r#"</code></th><td class="metadata-value"><code>"#)?;
    text(out, &value.to_string())?;
    writeln!(out, "</code></td></tr>")
}

// Presentation of the same exact typed sum used for the complete rule.
fn total_file_bytes_summary(
    out: &mut impl Write,
    report: &ScanReport,
    maximum: u64,
) -> io::Result<()> {
    let total = observed_total_file_bytes(&report.assets);
    let (label, result) = if !report.complete {
        (
            "subtotal",
            "Observed subset only — scan incomplete; no final total-budget result.",
        )
    } else if total > u128::from(maximum) {
        ("total", "Above the configured maximum for this rule.")
    } else if total == u128::from(maximum) {
        (
            "total",
            "At the configured maximum (equality allowed for this rule).",
        )
    } else {
        ("total", "Below the configured maximum for this rule.")
    };
    write!(
        out,
        r#"<p class="hint" id="total-file-bytes-summary"><strong>Observed file-byte {label}:</strong> <code class="number observed-total-file-bytes">{total}</code> bytes. <strong>Configured maximum:</strong> <code class="number configured-total-file-bytes">{maximum}</code> bytes. {result} Sum of file lengths for each successfully inventoried selected path, not unique disk storage or installed size.</p>"#
    )
}

// Selected-format subtotal is distinct from the whole-inventory budget.
fn format_total_file_bytes_summary(
    out: &mut impl Write,
    report: &ScanReport,
    budget: FormatFileBudget,
) -> io::Result<()> {
    let total = observed_format_total_file_bytes(&report.assets, budget.format);
    let maximum = budget.maximum.get();
    let format = budget.format.label();
    let (label, result) = if !report.complete {
        (
            "subtotal",
            "Observed subset only — scan incomplete; no final selected-format budget result.",
        )
    } else if total > u128::from(maximum) {
        ("total", "Above the configured maximum for this rule.")
    } else if total == u128::from(maximum) {
        (
            "total",
            "At the configured maximum (equality allowed for this rule).",
        )
    } else {
        ("total", "Below the configured maximum for this rule.")
    };
    write!(
        out,
        r#"<p class="hint" id="format-total-file-bytes-summary"><strong>Observed {format} file-byte {label}:</strong> <code class="number observed-format-total-file-bytes">{total}</code> bytes. <strong>Configured {format} maximum:</strong> <code class="number configured-format-total-file-bytes">{maximum}</code> bytes. {result} Sum of file lengths for successfully inventoried paths of this format, not unique disk storage or installed size.</p>"#
    )
}

// Presentation of the same exact typed sum used for the complete rule.
fn total_image_pixels_summary(
    out: &mut impl Write,
    report: &ScanReport,
    maximum: u64,
) -> io::Result<()> {
    let total = observed_total_image_pixels(&report.assets);
    let (label, result) = if !report.complete {
        (
            "subtotal",
            "Observed subset only — scan incomplete; no final total-budget result.",
        )
    } else if total > u128::from(maximum) {
        ("total", "Above the configured maximum for this rule.")
    } else if total == u128::from(maximum) {
        (
            "total",
            "At the configured maximum (equality allowed for this rule).",
        )
    } else {
        ("total", "Below the configured maximum for this rule.")
    };
    write!(
        out,
        r#"<p class="hint" id="total-image-pixels-summary"><strong>Observed encoded-pixel {label}:</strong> <code class="number observed-total-image-pixels">{total}</code>. <strong>Configured maximum:</strong> <code class="number configured-total-image-pixels">{maximum}</code>. {result} Sum of encoded width × height for each successfully inventoried selected path, not decoded or GPU memory.</p>"#
    )
}

// Keep default (including explicitly equivalent) report bytes unchanged.
// The configured values are supplied from the already parsed CLI, not
// inferred from findings, filenames or the presence of metadata records.
fn configured_settings(
    out: &mut impl Write,
    report: &ScanReport,
    limits: &Limits,
    budgets: &Budgets,
    require_assets: bool,
) -> io::Result<()> {
    if *limits == Limits::default() && *budgets == Budgets::default() && !require_assets {
        return Ok(());
    }
    write!(
        out,
        r#"<section class="panel policy-settings" aria-labelledby="policy-settings-title"><h2 id="policy-settings-title">Configured scan settings</h2><p class="hint" id="policy-settings-hint">Effective option values for the formats in the report summary. Unlisted optional rules are off. Dimensions and pixel counts are encoded; byte limits use file lengths, not decoded memory. Enabled flags take no value. These are review settings, not engine limits."#
    )?;
    if !report.complete {
        write!(
            out,
            " The scan was incomplete: these values do not show that all checks ran. Whole-inventory byte and required-asset findings require a completed scan."
        )?;
        if budgets.min_assets.is_some() {
            write!(
                out,
                " The minimum inventory count also requires a completed scan."
            )?;
        }
        if budgets.max_assets.is_some() {
            write!(
                out,
                " The maximum inventory count also requires a completed scan."
            )?;
        }
        if budgets.required_format.is_some() {
            write!(
                out,
                " The selected-format requirement also requires a completed scan."
            )?;
        }
        if budgets.max_format_total_file_bytes.is_some() {
            write!(
                out,
                " The selected-format file-byte finding also requires a completed scan."
            )?;
        }
        if budgets.max_total_image_pixels.is_some() {
            write!(
                out,
                " The total encoded-pixel finding also requires a completed scan."
            )?;
        }
        if budgets.require_unique_filenames {
            write!(
                out,
                " The exact filename collision check also requires a completed scan."
            )?;
        }
    }
    if budgets.max_grid_cells.is_some() {
        write!(
            out,
            " Grid cell counts describe potential uniform-grid slots in aligned encoded images, not actual frames."
        )?;
        if !report.complete {
            write!(
                out,
                " Only observed aligned records are reviewed while the scan is incomplete."
            )?;
        }
    }
    if budgets.max_relative_path_bytes.is_some() {
        write!(
            out,
            " Relative asset-key bytes count raw UTF-8 relative paths, including separators and extensions, not OS path length."
        )?;
        if !report.complete {
            write!(
                out,
                " Only observed paths are reviewed while the scan is incomplete."
            )?;
        }
    }
    writeln!(
        out,
        r#"</p><table aria-labelledby="policy-settings-title" aria-describedby="policy-settings-hint"><colgroup><col><col class="metadata"></colgroup><thead><tr><th scope="col">Option</th><th scope="col">Effective value</th></tr></thead><tbody>"#
    )?;
    setting(out, "--max-entries", limits.max_entries)?;
    setting(out, "--max-depth", limits.max_depth)?;
    setting(out, "--max-edge-pixels", budgets.max_edge_pixels)?;
    setting(out, "--max-file-bytes", budgets.max_file_bytes)?;
    if let Some(value) = budgets.min_edge_pixels {
        setting(out, "--min-edge-pixels", value)?;
    }
    if let Some(value) = budgets.max_image_pixels {
        setting(out, "--max-image-pixels", value)?;
    }
    if let Some(value) = budgets.max_total_file_bytes {
        setting(out, "--max-total-file-bytes", value)?;
    }
    if let Some(value) = budgets.max_format_total_file_bytes {
        setting(
            out,
            "--max-format-total-file-bytes",
            format_args!("{}:{}", value.format.wire(), value.maximum),
        )?;
    }
    if let Some(value) = budgets.max_total_image_pixels {
        setting(out, "--max-total-image-pixels", value)?;
    }
    if let Some(value) = budgets.dimension_multiple {
        setting(
            out,
            "--dimension-multiple",
            format_args!("{}x{}", value.width, value.height),
        )?;
    }
    if let Some(value) = budgets.max_grid_cells {
        setting(out, "--max-grid-cells", value)?;
    }
    if let Some(value) = budgets.aspect_ratio {
        setting(
            out,
            "--aspect-ratio",
            format_args!("{}:{}", value.width, value.height),
        )?;
    }
    if let Some(value) = budgets.exact_dimensions {
        setting(
            out,
            "--exact-dimensions",
            format_args!("{}x{}", value.width, value.height),
        )?;
    }
    if budgets.power_of_two {
        setting(out, "--power-of-two", "Enabled")?;
    }
    if budgets.lowercase_paths {
        setting(out, "--lowercase-paths", "Enabled")?;
    }
    if let Some(value) = budgets.max_relative_path_bytes {
        setting(out, "--max-relative-path-bytes", value)?;
    }
    if budgets.require_unique_filenames {
        setting(out, "--require-unique-filenames", "Enabled")?;
    }
    if let Some(value) = budgets.min_assets {
        setting(out, "--min-assets", value)?;
    }
    if let Some(value) = budgets.max_assets {
        setting(out, "--max-assets", value)?;
    }
    if let Some(value) = budgets.required_format {
        setting(out, "--require-format", value.wire())?;
    }
    if require_assets {
        setting(out, "--require-assets", "Enabled")?;
    }
    write!(out, "</tbody></table>")?;
    if let Some(maximum) = budgets.max_total_file_bytes {
        total_file_bytes_summary(out, report, maximum)?;
    }
    if let Some(budget) = budgets.max_format_total_file_bytes {
        format_total_file_bytes_summary(out, report, budget)?;
    }
    if let Some(maximum) = budgets.max_total_image_pixels {
        total_image_pixels_summary(out, report, maximum)?;
    }
    writeln!(out, "</section>")
}

// Keep short sections compact, while providing an in-flow return action at
// the end of a longer list. This is only a presentation threshold.
const RETURN_LINK_MIN_ROWS: usize = 20;

fn section_return(out: &mut impl Write, count: usize) -> io::Result<()> {
    if count >= RETURN_LINK_MIN_ROWS {
        writeln!(
            out,
            r##"<p class="section-return"><a href="#report-title">Back to report summary</a></p>"##
        )?;
    }
    Ok(())
}

// Count finding records, not paths: a single path (including the scan
// root) can have more than one finding. Only distinct codes are retained.
fn finding_code_counts(issues: &[Issue], severity: Severity) -> Vec<(&'static str, usize)> {
    let mut counts = BTreeMap::<&'static str, usize>::new();
    for issue in issues.iter().filter(|issue| issue.severity == severity) {
        *counts.entry(issue.code).or_insert(0) += 1;
    }
    let mut counts: Vec<_> = counts.into_iter().collect();
    counts.sort_unstable_by(|(a_code, a_count), (b_code, b_count)| {
        b_count.cmp(a_count).then_with(|| a_code.cmp(b_code))
    });
    counts
}

fn finding_code_summary(out: &mut impl Write, report: &ScanReport) -> io::Result<()> {
    if report.issues.is_empty() {
        return Ok(());
    }
    writeln!(
        out,
        r#"<section class="finding-code-summary" aria-labelledby="finding-code-title" aria-describedby="finding-code-hint"><h3 id="finding-code-title" tabindex="-1">Observed findings by code</h3><div class="finding-code-grid">"#
    )?;
    for (severity, label) in [(Severity::Error, "Errors"), (Severity::Warning, "Warnings")] {
        let counts = finding_code_counts(&report.issues, severity);
        if counts.is_empty() {
            continue;
        }
        let kind = severity.as_str();
        let total: usize = counts.iter().map(|(_, count)| count).sum();
        writeln!(
            out,
            r#"<div class="finding-code-block {kind}" role="group" aria-labelledby="{kind}-code-title"><h4 id="{kind}-code-title">{label} ({total})</h4><dl class="finding-code-list">"#
        )?;
        for (code, count) in counts {
            write!(out, r#"<div class="finding-code-row"><dt><code>"#)?;
            text(out, code)?;
            writeln!(
                out,
                r#"</code></dt><dd class="number finding-code-count">{count}</dd></div>"#
            )?;
        }
        writeln!(out, "</dl></div>")?;
    }
    write!(
        out,
        r#"</div><p class="hint" id="finding-code-hint">Counts are finding records, not unique files. A path can have multiple findings; scan-root findings are included. Within each severity, higher counts come first; ties use code order."#
    )?;
    if !report.complete {
        write!(out, " Observed subset only — the scan was incomplete.")?;
    }
    writeln!(out, "</p></section>")
}

fn group(
    out: &mut impl Write,
    report: &ScanReport,
    severity: Severity,
    count: usize,
) -> io::Result<()> {
    let (label, empty) = match severity {
        Severity::Error => ("Errors", "No errors reported."),
        Severity::Warning => ("Warnings", "No warnings reported."),
    };
    let kind = severity.as_str();
    let extra = if count == 0 { " empty-group" } else { "" };
    writeln!(
        out,
        r#"<details class="group {kind}{extra}" id="{kind}-findings" open><summary>{label} ({count})</summary>"#
    )?;
    if count == 0 {
        writeln!(out, r#"<p class="empty-note">{empty}</p>"#)?;
    }
    for Issue {
        code,
        path: issue_path,
        message,
        ..
    } in report
        .issues
        .iter()
        .filter(|issue| issue.severity == severity)
    {
        write!(
            out,
            r#"<div class="entry"><span class="badge {kind}">{kind}</span><code class="issue-code">"#
        )?;
        text(out, code)?;
        write!(out, "</code>")?;
        path(out, issue_path)?;
        write!(out, r#"<p class="message">"#)?;
        text(out, message)?;
        writeln!(out, "</p></div>")?;
    }
    section_return(out, count)?;
    writeln!(out, "</details>")
}

const LARGEST_COUNT: usize = 5;

#[derive(Clone, Copy)]
enum RankMetric {
    Bytes,
    Pixels,
}

impl RankMetric {
    fn value(self, asset: &Asset) -> u64 {
        match self {
            Self::Bytes => asset.bytes,
            // Even the maximum product of two u32 dimensions fits in u64.
            Self::Pixels => u64::from(asset.width) * u64::from(asset.height),
        }
    }
}

// Keep just five indexed references, irrespective of scan size. The source
// inventory is not reordered. A descending numeric rank followed by ascending
// raw relative path yields deterministic ties, independently of discovery order.
fn largest_assets(assets: &[Asset], metric: RankMetric) -> Vec<(usize, &Asset)> {
    let mut leaders: Vec<(usize, &Asset)> = Vec::with_capacity(LARGEST_COUNT);
    for (index, asset) in assets.iter().enumerate() {
        let value = metric.value(asset);
        let position = leaders
            .iter()
            .position(|(_, leader)| {
                value > metric.value(leader)
                    || (value == metric.value(leader) && asset.path < leader.path)
            })
            .unwrap_or(leaders.len());
        if position < LARGEST_COUNT {
            if leaders.len() == LARGEST_COUNT {
                leaders.pop();
            }
            leaders.insert(position, (index, asset));
        }
    }
    leaders
}

// Return the bounded union of linked inventory indices. Only those rows
// become fragment targets; even large inventories have at most ten of them.
fn rankings(out: &mut impl Write, report: &ScanReport) -> io::Result<Vec<usize>> {
    if report.assets.len() <= LARGEST_COUNT {
        return Ok(Vec::new());
    }
    let mut linked = Vec::with_capacity(2 * LARGEST_COUNT);
    let mut occurrence = 0;
    writeln!(
        out,
        r#"<details class="rank-details"><summary>Largest metadata records (top {LARGEST_COUNT} per metric)</summary><p class="hint rank-hint">Find larger assets before reviewing the full path-ordered inventory. Only observed metadata records are ranked. Ties use relative path order. File bytes and encoded pixel areas are not decoded memory.<span class="rank-jump-instruction"> Use View in inventory to jump to a ranked record's exact row.</span>"#
    )?;
    if !report.complete {
        write!(out, " Observed subset only — the scan was incomplete.")?;
    }
    writeln!(out, r#"</p><div class="rank-grid">"#)?;
    for (id, title, metric) in [
        ("largest-files-title", "By file bytes", RankMetric::Bytes),
        (
            "largest-areas-title",
            "By encoded pixel area",
            RankMetric::Pixels,
        ),
    ] {
        writeln!(
            out,
            r#"<section aria-labelledby="{id}"><h3 id="{id}">{title}</h3><ol class="rank-list">"#
        )?;
        for (index, asset) in largest_assets(&report.assets, metric) {
            occurrence += 1;
            if !linked.contains(&index) {
                linked.push(index);
            }
            write!(out, r#"<li><p class="number rank-value">"#)?;
            match metric {
                RankMetric::Bytes => write!(out, "{} bytes", asset.bytes)?,
                RankMetric::Pixels => write!(
                    out,
                    "{} pixels ({} × {} px)",
                    metric.value(asset),
                    asset.width,
                    asset.height
                )?,
            }
            write!(out, "</p>")?;
            // Keep the primary rank and its order unchanged. The other
            // exact metric helps review the source asset without looking
            // it up again in the path-ordered inventory.
            match metric {
                RankMetric::Bytes => {
                    let pixels = RankMetric::Pixels.value(asset);
                    write!(
                        out,
                        r#"<p class="hint rank-context">Encoded dimensions: <span class="number">{} × {} px ({pixels} {})</span></p>"#,
                        asset.width,
                        asset.height,
                        if pixels == 1 { "pixel" } else { "pixels" }
                    )?;
                }
                RankMetric::Pixels => write!(
                    out,
                    r#"<p class="hint rank-context">File size: <span class="number">{} bytes</span></p>"#,
                    asset.bytes
                )?,
            }
            if report.explicit_formats() {
                write!(
                    out,
                    r#"<span class="badge format">{}</span>"#,
                    asset.format.label()
                )?;
            }
            write!(
                out,
                r##"<a class="rank-link" href="#inventory-row-{}""##,
                index + 1
            )?;
            // The same asset can occur in both rankings. Use its bounded
            // occurrence number, not its path or inventory index, for IDs.
            // Self-reference retains the normal link name and appends the
            // existing visible explanation, even in a list of link names.
            let rank_note_id = has_path_note(&asset.path).then_some(occurrence);
            if let Some(rank_id) = rank_note_id {
                write!(
                    out,
                    r#" id="rank-link-{rank_id}" aria-labelledby="rank-link-{rank_id} rank-path-note-{rank_id}""#
                )?;
            }
            write!(out, ">")?;
            path_code(out, &asset.path)?;
            write!(
                out,
                r#"<span class="rank-jump-label">View in inventory</span></a>"#
            )?;
            path_note_with_rank_id(out, &asset.path, rank_note_id)?;
            writeln!(out, "</li>")?;
        }
        writeln!(out, "</ol></section>")?;
    }
    writeln!(out, "</div></details>")?;
    Ok(linked)
}

pub(crate) fn write_html(
    out: &mut impl Write,
    report: &ScanReport,
    limits: &Limits,
    budgets: &Budgets,
    require_assets: bool,
) -> io::Result<()> {
    let warnings = report
        .issues
        .iter()
        .filter(|issue| issue.severity == Severity::Warning)
        .count();
    let errors = report.issues.len() - warnings;
    let scope = report.scope();
    let (status_class, status, explanation) = if !report.complete && report.include_webp {
        let explanation = if report.include_jpeg {
            "The entries, findings and PNG/JPEG/WebP metadata below describe only the observed subset. Resolve the incomplete checks before relying on this report."
        } else {
            "The entries, findings and PNG/WebP metadata below describe only the observed subset. Resolve the incomplete checks before relying on this report."
        };
        (
            "error",
            "INCOMPLETE · scan could not finish (exit 2)",
            explanation,
        )
    } else if !report.complete && report.include_jpeg {
        ("error", "INCOMPLETE · scan could not finish (exit 2)",
         "The entries, findings and PNG/JPEG metadata below describe only the observed subset. Resolve the incomplete checks before relying on this report.")
    } else if !report.complete {
        ("error", "INCOMPLETE · scan could not finish (exit 2)",
         "The entries, findings and PNG metadata below describe only the observed subset. Resolve the incomplete checks before relying on this report.")
    } else if !report.issues.is_empty() {
        (
            "warning",
            "FINDINGS · review required (exit 1)",
            "Review the findings against your project's needs and rerun the check.",
        )
    } else if report.assets.is_empty() && report.include_webp {
        if report.include_jpeg {
            ("empty", "COMPLETE · no PNG/JPEG/WebP metadata records (exit 0)",
             "No findings, but no PNG/JPEG/WebP metadata records were found. Choose your asset folder if you meant to check PNG, JPEG or static WebP files.")
        } else {
            ("empty", "COMPLETE · no PNG/WebP metadata records (exit 0)",
             "No findings, but no PNG/WebP metadata records were found. Choose your asset folder if you meant to check PNG or static WebP files.")
        }
    } else if report.assets.is_empty() && report.include_jpeg {
        ("empty", "COMPLETE · no PNG/JPEG metadata records (exit 0)",
         "No findings, but no PNG/JPEG metadata records were found. Choose your asset folder if you meant to check PNG or JPEG files.")
    } else if report.assets.is_empty() {
        ("empty", "COMPLETE · no PNG metadata records (exit 0)",
         "No findings, but no PNG metadata records were found. Choose your asset folder if you meant to check PNG files.")
    } else {
        (
            "pass",
            "PASS · no findings (exit 0)",
            "No findings in the metadata and policy checks performed.",
        )
    };
    let folders = folder_totals(&report.assets);
    write!(out, "{HEADER}")?;
    if folders.is_some() {
        write!(out, "{FOLDER_STYLE}")?;
    }
    if report.assets.len() > LARGEST_COUNT {
        write!(out, "{RANK_LINK_STYLE}")?;
    }
    write!(out, "{HEADER_BODY}")?;
    if report.include_webp {
        writeln!(
            out,
            r#"<p class="eyebrow">TORIS / ASSET DOCTOR · LOCAL {scope} PREFLIGHT</p>
<h1 id="report-title" tabindex="-1">Asset Doctor report</h1>
<p class="lead">Review {scope} header metadata and portability or budget findings before your app or game ships.</p>"#
        )?;
    } else {
        write!(
            out,
            "{}",
            if report.include_jpeg {
                HEADER_END_MIXED
            } else {
                HEADER_END
            }
        )?;
    }
    writeln!(
        out,
        r#"<p class="status {status_class}" id="scan-status">{status}</p><p class="scope">{explanation}</p><dl class="metrics">"#
    )?;
    metric(out, "", "Directory entries checked", report.entries_seen)?;
    metric(
        out,
        "",
        match (report.include_jpeg, report.include_webp) {
            (false, false) => "PNG metadata records",
            (true, false) => "PNG/JPEG metadata records",
            (false, true) => "PNG/WebP metadata records",
            (true, true) => "PNG/JPEG/WebP metadata records",
        },
        report.assets.len(),
    )?;
    metric(
        out,
        if errors == 0 { "" } else { "error" },
        "Errors",
        errors,
    )?;
    metric(
        out,
        if warnings == 0 { "" } else { "warning" },
        "Warnings",
        warnings,
    )?;
    write!(
        out,
        r##"</dl><nav class="jump" aria-label="Report sections"><a href="#error-findings">Errors ({errors})</a><a href="#warning-findings">Warnings ({warnings})</a><a href="#inventory">{scope} inventory ({})</a>"##,
        report.assets.len()
    )?;
    if !report.issues.is_empty() {
        write!(
            out,
            r##"<a class="finding-code-jump" href="#finding-code-title">Finding codes</a>"##
        )?;
    }
    write!(out, "</nav>")?;
    format_summary(out, report)?;
    writeln!(out, "</header>")?;
    configured_settings(out, report, limits, budgets, require_assets)?;
    writeln!(
        out,
        r#"<section class="panel" aria-labelledby="findings-title"><h2 id="findings-title">Findings</h2><p class="hint">Grouped by severity, ordered by relative path within each group. Expand or collapse a group to review its findings.</p>"#
    )?;
    finding_code_summary(out, report)?;
    group(out, report, Severity::Error, errors)?;
    group(out, report, Severity::Warning, warnings)?;
    if report.include_webp {
        let formats = if report.include_jpeg {
            "PNG, JPEG and static WebP"
        } else {
            "PNG and static WebP"
        };
        writeln!(
            out,
            r#"</section><section class="panel" id="inventory" aria-labelledby="inventory-title"><h2 id="inventory-title">{scope} metadata inventory</h2><p class="hint" id="inventory-hint">Only successfully read {formats} headers, ordered by relative path. Dimensions are encoded; EXIF orientation is not applied. Sizes are file metadata bytes, not decoded memory. Animated WebP is not inventoried."#
        )?;
    } else if report.include_jpeg {
        writeln!(
            out,
            r#"</section><section class="panel" id="inventory" aria-labelledby="inventory-title"><h2 id="inventory-title">PNG/JPEG metadata inventory</h2><p class="hint" id="inventory-hint">Only successfully read PNG and JPEG headers, ordered by relative path. Dimensions are encoded; EXIF orientation is not applied. Sizes are file metadata bytes, not decoded memory."#
        )?;
    } else {
        writeln!(
            out,
            r#"</section><section class="panel" id="inventory" aria-labelledby="inventory-title"><h2 id="inventory-title">PNG metadata inventory</h2><p class="hint" id="inventory-hint">Only successfully read PNG headers, ordered by relative path. Sizes are file metadata bytes, not decoded memory."#
        )?;
    }
    if !report.complete {
        write!(out, " Observed subset only — the scan was incomplete.")?;
    }
    writeln!(out, "</p>")?;
    if let Some(summary) = &folders {
        folder_summary(out, summary, report.complete)?;
    }
    let linked = rankings(out, report)?;
    if report.assets.is_empty() {
        writeln!(
            out,
            r#"<p class="empty-note">No {scope} metadata records in this report.</p>"#
        )?;
    } else {
        let (path_label, size_label) = if report.explicit_formats() {
            ("Format / relative path", "Encoded width × height / bytes")
        } else {
            ("Relative path", "Width × height / bytes")
        };
        writeln!(
            out,
            r#"<details class="inventory-details" open><summary>Metadata records ({})</summary><div class="inventory-content"><table aria-labelledby="inventory-title" aria-describedby="inventory-hint"><colgroup><col><col class="metadata"></colgroup><thead><tr><th scope="col">{path_label}</th><th scope="col">{size_label}</th></tr></thead><tbody>"#,
            report.assets.len()
        )?;
        for (index, asset) in report.assets.iter().enumerate() {
            if linked.contains(&index) {
                // A generated row number, never a path-derived attribute.
                // tabindex=-1 permits native fragment focus but adds no tab stop.
                write!(
                    out,
                    r#"<tr id="inventory-row-{}" tabindex="-1"><td>"#,
                    index + 1
                )?;
            } else {
                write!(out, "<tr><td>")?;
            }
            if report.explicit_formats() {
                write!(
                    out,
                    r#"<span class="badge format">{}</span>"#,
                    asset.format.label()
                )?;
            }
            path(out, &asset.path)?;
            writeln!(
                out,
                r#"</td><td class="metadata-value"><span class="number dimensions">{} × {} px</span><span class="number byte-size">{} bytes</span></td></tr>"#,
                asset.width, asset.height, asset.bytes
            )?;
        }
        write!(out, "</tbody></table></div>")?;
        section_return(out, report.assets.len())?;
        writeln!(out, "</details>")?;
    }
    let note = if report.include_webp {
        if report.include_jpeg {
            "PNG/JPEG/WebP header and metadata checks only; static WebP only, no animation validation, complete pixel decoding, EXIF orientation, CRC validation, GPU memory estimate or platform certification."
        } else {
            "PNG/WebP header and metadata checks only; static WebP only, no animation validation, complete pixel decoding, EXIF orientation, CRC validation, GPU memory estimate or platform certification."
        }
    } else if report.include_jpeg {
        "PNG/JPEG header and metadata checks only; no complete pixel decoding, EXIF orientation, CRC validation, GPU memory estimate or platform certification."
    } else {
        "PNG header and metadata checks only; no complete pixel decoding, GPU memory estimate or platform certification."
    };
    writeln!(
        out,
        r#"</section>
<footer class="notes"><p><strong>Scope:</strong> {note} Paths are relative to the scan root. Control characters are shown as escapes. This report is static and does not load or embed artwork, connect to a service, or write files.</p></footer>
</main></body></html>"#
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escape_untrusted_markup_and_invisible_controls() {
        let mut bytes = Vec::new();
        text(
            &mut bytes,
            "<svg onload=\"x\">'&\n\u{0085}\u{202e}\u{feff}한글",
        )
        .unwrap();
        assert_eq!(
            String::from_utf8(bytes).unwrap(),
            "&lt;svg onload=&quot;x&quot;&gt;&#39;&amp;\\n\\u{85}\\u{202e}\\u{feff}한글"
        );
    }

    #[test]
    fn path_note_counts_component_edges_and_raw_scalar_position_runs() {
        let input = "  / \u{200b}🦊\u{200b}\u{200b} /hero.png";
        let mut bytes = Vec::new();
        path(&mut bytes, input).unwrap();
        let html = String::from_utf8(bytes).unwrap();
        assert_eq!(
            html,
            format!(
                r#"<code class="path" dir="ltr">{input}</code><p class="hint path-note"><strong>Path note:</strong> component 1: entire component is 2 ASCII spaces (U+0020); component 2: 1 leading ASCII space (U+0020), 1 trailing ASCII space (U+0020), 3 zero-width spaces (U+200B) at 1-based scalar positions 2, 4–5</p>"#
            )
        );

        // Many adjacent zero-width spaces use one positional range, never a
        // collected vector of every position in the original path.
        let long = format!("a{}z.png", "\u{200b}".repeat(4096));
        let mut bytes = Vec::new();
        path_note(&mut bytes, &long).unwrap();
        let note = String::from_utf8(bytes).unwrap();
        assert!(note.contains("4096 zero-width spaces (U+200B) at 1-based scalar positions 2–4097"));
        assert!(note.len() < 200);

        for input in [
            "",
            "ordinary two words.png",
            "\u{a0}nb\u{a0}.png",
            "👩\u{200d}💻.png",
            "فارسی\u{200c}نام.png",
            "x\u{301}.png",
            "✦\u{fe0f}.png",
            "b\u{feff}om.png",
        ] {
            let mut bytes = Vec::new();
            path_note(&mut bytes, input).unwrap();
            assert!(bytes.is_empty(), "{input:?}");
        }
    }

    #[test]
    fn duplicate_rank_occurrences_label_only_paths_with_visible_notes() {
        let paths = [
            " leading.png",
            "hero.png",
            "hero\u{200b}.png",
            "he\u{200b}ro.png",
            "tile-a.png",
            "tile-b.png",
        ];
        let report = ScanReport {
            assets: paths
                .into_iter()
                .map(|path| Asset {
                    format: ImageFormat::Png,
                    path: path.to_owned(),
                    width: 1,
                    height: 1,
                    bytes: 33,
                })
                .collect(),
            complete: true,
            ..ScanReport::default()
        };
        let mut out = Vec::new();
        assert_eq!(rankings(&mut out, &report).unwrap(), [0, 1, 2, 3, 4]);
        let html = String::from_utf8(out).unwrap();
        for index in [1, 3, 4, 6, 8, 9] {
            let label = format!(
                r#" id="rank-link-{index}" aria-labelledby="rank-link-{index} rank-path-note-{index}""#
            );
            let note = format!(r#"<p class="hint path-note" id="rank-path-note-{index}">"#);
            assert_eq!(html.matches(&label).count(), 1);
            assert_eq!(html.matches(&note).count(), 1);
        }
        for index in [2, 5, 7, 10] {
            assert!(!html.contains(&format!(r#"id="rank-link-{index}""#)));
            assert!(!html.contains(&format!(r#"id="rank-path-note-{index}""#)));
        }
        assert_eq!(html.matches("aria-labelledby=\"rank-link-").count(), 6);
        assert_eq!(
            html.matches(
                r##"href="#inventory-row-2"><code class="path" dir="ltr">hero.png</code>"##
            )
            .count(),
            2
        );
        assert_eq!(html.matches("1-based scalar position 3").count(), 2);
        assert_eq!(html.matches("1-based scalar position 5").count(), 2);
        let mut ordinary = Vec::new();
        path(&mut ordinary, "he\u{200b}ro.png").unwrap();
        assert!(!String::from_utf8(ordinary)
            .unwrap()
            .contains("rank-path-note-"));
        for input in ["", "ordinary space.png", "x\u{a0}.png", "x\u{200d}.png"] {
            assert!(!has_path_note(input));
        }
        for input in [" /x.png", "a /x.png", "a/x\u{200b}.png"] {
            assert!(has_path_note(input));
        }
    }

    #[test]
    fn bounded_rankings_agree_with_full_sort_even_at_maximum_dimensions() {
        use crate::model::{ImageFormat, MAX_ENTRIES};
        let mut assets: Vec<_> = (0..MAX_ENTRIES)
            .rev()
            .map(|i| Asset {
                format: if i % 2 == 0 {
                    ImageFormat::Png
                } else {
                    ImageFormat::Jpeg
                },
                path: format!("asset-{i:05}"),
                width: (i % 19 + 1) as u32,
                height: (i % 23 + 1) as u32,
                bytes: (i % 31 + 1) as u64,
            })
            .collect();
        assets[500].width = u32::MAX;
        assets[500].height = u32::MAX;
        assets[1000].bytes = u64::MAX;
        assert_eq!(
            RankMetric::Pixels.value(&assets[500]),
            18_446_744_065_119_617_025
        );
        let original = assets.clone();
        for metric in [RankMetric::Bytes, RankMetric::Pixels] {
            let mut expected: Vec<_> = assets.iter().enumerate().collect();
            expected.sort_by(|(_, a), (_, b)| {
                metric
                    .value(b)
                    .cmp(&metric.value(a))
                    .then_with(|| a.path.cmp(&b.path))
            });
            assert_eq!(largest_assets(&assets, metric), expected[..LARGEST_COUNT]);
        }
        assert_eq!(assets, original);
    }

    #[test]
    fn folder_summary_threshold_literal_grouping_and_ranked_remainder_are_exact() {
        let make = |path: String| Asset {
            format: ImageFormat::Png,
            path,
            width: 1,
            height: 1,
            bytes: u64::MAX,
        };
        // No section for 19 records, even with more than one group, or
        // 20 records all at the same level/group.
        let mut records: Vec<_> = (0..19).map(|i| make(format!("root-{i}.png"))).collect();
        records[0].path = "a/child/one.png".into();
        assert!(folder_totals(&records).is_none());
        records.push(make("root-19.png".into()));
        let summary = folder_totals(&records).unwrap();
        assert_eq!(summary.ranked[0].0, None);
        assert_eq!(summary.ranked[0].1.records, 19);
        assert_eq!(summary.ranked[1].0, Some("a"));
        assert_eq!(summary.ranked[1].1.records, 1);
        assert_eq!(summary.remaining_groups, 0);
        for folder in [None, Some("a")] {
            let records: Vec<_> =
                (0..20)
                    .map(|i| {
                        make(folder.map_or_else(
                            || format!("a-{i}.png"),
                            |a| format!("{a}/child/a-{i}.png"),
                        ))
                    })
                    .collect();
            assert!(folder_totals(&records).is_none());
        }

        // Literal folder names and root never alias. Byte ties use root
        // first, then literal folder order, independently of input order.
        let mut records = Vec::new();
        for (folder, count) in [
            (None, 4),
            (Some("Files at scan root"), 4),
            (Some("z"), 3),
            (Some("A"), 3),
            (Some("b"), 2),
            (Some("c"), 2),
            (Some("é"), 2),
        ] {
            for i in 0..count {
                let path = folder.map_or_else(
                    || format!("asset-{i}.png"),
                    |f| format!("{f}/sub/asset-{i}.png"),
                );
                records.push(make(path));
            }
        }
        let total = |records| MetadataTotal {
            records,
            bytes: records as u128 * u128::from(u64::MAX),
        };
        let expected = FolderSummary {
            ranked: vec![
                (None, total(4)),
                (Some("Files at scan root"), total(4)),
                (Some("A"), total(3)),
                (Some("z"), total(3)),
                (Some("b"), total(2)),
            ],
            remaining_groups: 2,
            remaining: total(4),
        };
        assert_eq!(folder_totals(&records), Some(expected));
        records.reverse();
        let summary = folder_totals(&records).unwrap();
        assert_eq!(summary.ranked[0], (None, total(4)));
        assert_eq!(summary.ranked[1], (Some("Files at scan root"), total(4)));
        assert_eq!(summary.remaining, total(4));
        let mut html = Vec::new();
        folder_summary(&mut html, &summary, false).unwrap();
        let html = String::from_utf8(html).unwrap();
        assert!(html.contains(r#"class="folder-root">Files at scan root</span>"#));
        assert!(html.contains(r#"Folder: <code class="path" dir="ltr">Files at scan root</code>"#));
        assert!(html.contains(r#"class="folder-other">Other 2 groups</span>"#));
        assert!(html.contains("73786976294838206460"));
        assert!(html.contains("Observed subset only"));
    }

    #[test]
    fn folder_summary_stays_bounded_for_many_distinct_groups() {
        use crate::model::MAX_ENTRIES;
        let records: Vec<_> = (0..MAX_ENTRIES)
            .rev()
            .map(|i| Asset {
                format: ImageFormat::Png,
                path: format!("folder-{i:05}/asset.png"),
                width: 1,
                height: 1,
                bytes: u64::MAX,
            })
            .collect();
        let summary = folder_totals(&records).unwrap();
        assert_eq!(summary.ranked.len(), FOLDER_SUMMARY_MAX_GROUPS);
        let actual: Vec<_> = summary.ranked.iter().map(|(name, _)| *name).collect();
        assert_eq!(
            actual,
            [
                Some("folder-00000"),
                Some("folder-00001"),
                Some("folder-00002"),
                Some("folder-00003"),
                Some("folder-00004")
            ]
        );
        assert_eq!(
            summary.remaining_groups,
            MAX_ENTRIES - FOLDER_SUMMARY_MAX_GROUPS
        );
        assert_eq!(summary.remaining.records, summary.remaining_groups);
        assert_eq!(
            summary.remaining.bytes,
            summary.remaining.records as u128 * u128::from(u64::MAX)
        );
    }

    #[test]
    fn format_totals_keep_exact_counts_bytes_and_pixels_beyond_u64() {
        use crate::model::MAX_ENTRIES;
        let assets: Vec<_> = (0..MAX_ENTRIES)
            .map(|i| Asset {
                format: if i % 2 == 0 {
                    ImageFormat::Png
                } else {
                    ImageFormat::Jpeg
                },
                path: format!("asset-{i:05}"),
                width: if i % 2 == 0 { 2_147_483_647 } else { 65_535 },
                height: if i % 2 == 0 { 2_147_483_646 } else { 65_534 },
                bytes: u64::MAX - i as u64,
            })
            .collect();
        let count = MAX_ENTRIES / 2;
        let even_sum = count as u128 * (u128::from(u64::MAX) - (count as u128 - 1));
        let expected = [
            FormatTotal {
                records: count,
                bytes: even_sum,
                pixels: count as u128 * 2_147_483_647_u128 * 2_147_483_646_u128,
            },
            FormatTotal {
                records: count,
                bytes: even_sum - count as u128,
                pixels: count as u128 * 65_535_u128 * 65_534_u128,
            },
            FormatTotal::default(),
        ];
        assert_eq!(format_totals(&assets), expected);
        assert!(expected[0].pixels > u128::from(u64::MAX));
        assert_ne!(expected[0].pixels, expected[1].pixels);
        assert_eq!(
            expected.iter().map(|total| total.pixels).sum::<u128>(),
            observed_total_image_pixels(&assets)
        );
        assert_eq!(format_totals(&[]), [FormatTotal::default(); 3]);
        // Check the full decimal representation, not just the accumulator.
        let report = ScanReport {
            include_jpeg: true,
            assets,
            complete: false,
            ..ScanReport::default()
        };
        let mut bytes = Vec::new();
        format_summary(&mut bytes, &report).unwrap();
        let html = String::from_utf8(bytes).unwrap();
        for total in &expected[..2] {
            assert!(html.contains(&format!(
                r#"class="number format-bytes">{}</span>"#,
                total.bytes
            )));
            assert!(html.contains(&format!(
                r#"class="number format-pixels">{}</span>"#,
                total.pixels
            )));
        }
        assert!(html.contains("not decoded or GPU memory"));
        assert!(html.contains("Observed subset only"));
    }

    #[test]
    fn webp_only_opt_in_formats_have_no_phantom_jpeg_card() {
        let assets = vec![
            Asset {
                format: ImageFormat::Webp,
                path: "a.webp".into(),
                width: 1,
                height: 1,
                bytes: u64::MAX,
            },
            Asset {
                format: ImageFormat::Webp,
                path: "b.webp".into(),
                width: 1,
                height: 1,
                bytes: u64::MAX,
            },
        ];
        let report = ScanReport {
            include_webp: true,
            assets,
            complete: false,
            ..ScanReport::default()
        };
        assert_eq!(
            format_totals(&report.assets)[2],
            FormatTotal {
                records: 2,
                bytes: 2 * u128::from(u64::MAX),
                pixels: 2
            }
        );
        let mut out = Vec::new();
        format_summary(&mut out, &report).unwrap();
        let html = String::from_utf8(out).unwrap();
        assert!(html.contains("<dt>PNG</dt>"));
        assert!(html.contains("<dt>WebP</dt>"));
        assert!(!html.contains("<dt>JPEG</dt>"));
        assert!(html.contains(r#"class="number format-bytes">36893488147419103230</span>"#));
        assert!(html.contains(r#"class="number format-pixels">0</span>"#));
        assert!(html.contains(r#"class="number format-pixels">2</span>"#));
        assert!(html.contains("Observed subset only"));
    }

    #[test]
    fn finding_code_counts_order_and_preserve_every_record() {
        let mut issues = vec![
            Issue::warning("ZETA", "a.png", "first"),
            Issue::error("ALPHA", "", "root"),
            Issue::warning("ALPHA", "a.png", "one"),
            Issue::warning("ZETA", "b.png", "two"),
            Issue::warning("ALPHA", "a.png", "different finding"),
            Issue::error("ZETA", "b.png", "one"),
            Issue::warning("SMALL", "c.png", "other"),
            Issue::error("ZETA", "c.png", "two"),
        ];
        let original = issues.clone();
        let warnings = vec![("ALPHA", 2), ("ZETA", 2), ("SMALL", 1)];
        let errors = vec![("ZETA", 2), ("ALPHA", 1)];
        assert_eq!(finding_code_counts(&issues, Severity::Warning), warnings);
        assert_eq!(finding_code_counts(&issues, Severity::Error), errors);
        assert_eq!(issues, original);
        issues.reverse();
        assert_eq!(finding_code_counts(&issues, Severity::Warning), warnings);
        assert_eq!(finding_code_counts(&issues, Severity::Error), errors);
        assert!(finding_code_counts(&[], Severity::Error).is_empty());
        assert!(finding_code_counts(&[], Severity::Warning).is_empty());

        // Counts remain exact at the scanner entry cap and only distinct
        // codes are retained, even with many findings on one path.
        let repeated =
            vec![Issue::warning("MANY", "same.png", "policy"); crate::model::MAX_ENTRIES];
        assert_eq!(
            finding_code_counts(&repeated, Severity::Warning),
            vec![("MANY", crate::model::MAX_ENTRIES)]
        );
    }

    #[test]
    fn broken_writer_is_a_report_failure() {
        struct Broken;
        impl Write for Broken {
            fn write(&mut self, _: &[u8]) -> io::Result<usize> {
                Err(io::Error::new(io::ErrorKind::BrokenPipe, "fixture"))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        assert_eq!(
            write_html(
                &mut Broken,
                &ScanReport::default(),
                &Limits::default(),
                &Budgets::default(),
                false
            )
            .unwrap_err()
            .kind(),
            io::ErrorKind::BrokenPipe
        );
    }
}
