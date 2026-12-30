#!/usr/bin/env python3
"""Summarize observed metadata and finding codes from a trusted JSON preflight."""
import sys

# Suppress bytecode writes before loading adjacent trusted report readers.
sys.dont_write_bytecode = True

import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path
import re
import stat

try:
    from compare_inventory import validate
    from compare_preflight import decode, load_index, read_regular, reparse
    from freeze_requirements import (MAX_INDEX_BYTES, MAX_REPORT_BYTES,
                                     MAX_TOTAL_REPORT_BYTES, regular_size)
    from verify_preflight import MAX_ROOTS
except ImportError:
    print("Cannot summarize preflight: keep the existing comparison and requirement helpers beside this script",
          file=sys.stderr)
    sys.exit(2)

FORMATS = ("png", "jpeg", "webp")
METRICS = ("asset_count", "file_bytes", "encoded_pixels")
MAX_CODE_GROUPS = 4096
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
# Current Rust Scanner::incomplete() emits one of these error markers.
# CLI failed_report() uses SCAN_FAILED for an unscannable requested root.
INCOMPLETE_CODES = {
    "IO_ERROR", "JPEG_HEADER_LIMIT", "WEBP_HEADER_LIMIT", "SCAN_ENTRY_LIMIT",
    "PATH_UNSUPPORTED", "SCAN_DEPTH_LIMIT",
}


def zero():
    return dict.fromkeys(METRICS, 0)


def add(total, other):
    for key in METRICS:
        total[key] += other[key]


def format_rows(by_format):
    return [{"format": fmt, **by_format[fmt]} for fmt in FORMATS if fmt in by_format]


def findings(counts):
    return {"error_count": sum(n for (severity, _), n in counts.items() if severity == "error"),
            "warning_count": sum(n for (severity, _), n in counts.items() if severity == "warning"),
            "by_code": [{"severity": severity, "code": code, "count": count}
                        for (severity, code), count in sorted(counts.items())]}


def summarize(directory):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or reparse(info):
        raise ValueError("expected an existing real preflight output directory")
    regular_size(directory / "results.json", MAX_INDEX_BYTES)
    index = load_index(directory, "source", allow_incomplete=True)
    if len(index) > MAX_ROOTS:
        raise ValueError("at most 64 indexed roots can be summarized")
    sizes = [row["report_bytes"] for row in index.values()]
    if max(sizes) > MAX_REPORT_BYTES or sum(sizes) > MAX_TOTAL_REPORT_BYTES:
        raise ValueError("indexed source reports exceed the fixed size limits")

    rows = []
    total = zero()
    formats_total = {}
    counts_total = Counter()
    for name, index_row in sorted(index.items()):
        # The opt-in reader preserves the original completeness marker.
        # Only canonical report leaves are read, never any root/asset label.
        data = decode(read_regular(directory / f"root-{name}.json", index_row["report_bytes"]))
        schema, formats, assets = validate(data, allow_incomplete=True)
        status = int(bool(data["issues"])) if data["complete"] else 2
        if status != index_row["exit_code"]:
            raise ValueError(f"root {name}: indexed exit code contradicts report completeness or findings")

        by_format = {fmt: zero() for fmt in formats}
        observed = zero()
        for asset in assets.values():
            bucket = by_format[asset["format"]]
            bucket["asset_count"] += 1
            bucket["file_bytes"] += asset["bytes"]
            bucket["encoded_pixels"] += asset["width"] * asset["height"]
        for fmt, bucket in by_format.items():
            add(observed, bucket)
            add(formats_total.setdefault(fmt, zero()), bucket)
        add(total, observed)

        counts = Counter()
        incomplete_marker = False
        for issue in data["issues"]:
            # A bounded scanner-code label only, not arbitrary diagnostic
            # text. Never export original issue paths/messages.
            code = issue["code"]
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code):
                raise ValueError(f"root {name}: invalid finding code label")
            if code == "SCAN_FAILED":
                raise ValueError(f"root {name}: fatal scanner report has no valid observed summary")
            if code in INCOMPLETE_CODES:
                if data["complete"] or issue["severity"] != "error":
                    raise ValueError(f"root {name}: incomplete marker contradicts report status")
                incomplete_marker = True
            key = (issue["severity"], code)
            counts[key] += 1
            counts_total[key] += 1
            if len(counts_total) > MAX_CODE_GROUPS:
                raise ValueError("at most 4096 distinct severity/code groups can be summarized")
        if not data["complete"] and not incomplete_marker:
            raise ValueError(f"root {name}: incomplete report lacks a scanner incomplete error marker")
        rows.append({"id": name, "scanner_exit_code": status, "complete": data["complete"],
                     "source_schema_version": schema, "selected_formats": formats,
                     "entries_seen": data["entries_seen"], "observed": observed,
                     "observed_formats": format_rows(by_format), "finding_counts": findings(counts)})

    incomplete = [row["id"] for row in rows if not row["complete"]]
    return {"preflight_summary_schema_version": 1,
            "preflight_exit_code": max(row["scanner_exit_code"] for row in rows),
            "complete": not incomplete, "root_count": len(rows),
            "complete_root_count": len(rows) - len(incomplete),
            "incomplete_root_ids": incomplete,
            "observed": total, "observed_formats": format_rows(formats_total),
            "finding_counts": findings(counts_total), "roots": rows}


# Static overview of the same validated summary. No paths, original diagnostic
# messages, executable code, external assets, or caller-controlled URLs.
HTML_HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>Toris Asset Doctor project preflight overview</title>
<style>
:root{color-scheme:light;--bg:#edf3f4;--surface:#fff;--ink:#142b37;--muted:#465d67;--line:#cbd9df;--teal:#096b65;--focus:#1f5bbb;--pass:#135a44;--pass-bg:#e0f5ed;--warn:#794409;--warn-bg:#fff0d5;--bad:#9c2635;--bad-bg:#fbe7e9;--hover:#e6f2f1}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{width:min(1160px,100%);margin:auto;padding:clamp(12px,4vw,40px)}
.hero,.panel,.notes{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:clamp(14px,3vw,26px);min-width:0}
.hero{border-top:4px solid var(--teal)}
.panel,.notes{margin-top:14px}
h1,h2,h3,p,dl,dd,ul{margin:0}
h1{font-size:clamp(1.65rem,4vw,2.45rem);line-height:1.2;letter-spacing:-.025em}
h2{font-size:1.3rem;line-height:1.35}
h3{font-size:1rem;line-height:1.4}
h1,h2,h3,.scope,.hint,.notes,.number,code,.root-label{overflow-wrap:anywhere}
.eyebrow{font-size:.76rem;font-weight:720;letter-spacing:.075em;color:var(--teal);margin-bottom:6px}
.lead,.scope,.hint,.notes{color:var(--muted)}
.lead,.scope{margin-top:8px}
.hint{font-size:.87rem;margin-top:5px}
.status{display:inline-block;vertical-align:top;font-weight:720;font-size:.86rem;border-radius:6px;padding:5px 9px;overflow-wrap:anywhere;max-width:100%}
.status.pass{background:var(--pass-bg);color:var(--pass)}
.status.warning,.severity.warning{background:var(--warn-bg);color:var(--warn)}
.status.error,.severity.error{background:var(--bad-bg);color:var(--bad)}
.hero-status{margin-top:12px}
.metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:14px}
.metric-grid>div{min-width:0;border:1px solid var(--line);border-radius:8px;padding:10px}
#overall-metrics{grid-template-columns:repeat(12,minmax(0,1fr))}#overall-metrics>div{grid-column:span 3}#overall-metrics>div:nth-child(-n+3){grid-column:span 4}
.metric-grid dt{font-size:.83rem;color:var(--muted);font-weight:650;overflow-wrap:anywhere}
.metric-grid dd{font-size:clamp(1rem,2.2vw,1.28rem);font-weight:730;line-height:1.4;margin-top:4px}
.number,code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-variant-numeric:tabular-nums}
.root-grid{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:8px;margin-top:12px}
.root-grid li{min-width:0}
.root-card{display:flex;flex-direction:column;gap:6px;height:100%;min-height:44px;min-width:0;border:1px solid var(--line);border-radius:8px;padding:10px;text-decoration:none;color:var(--ink)}
.root-card .root-label{font-weight:750;color:var(--teal);text-decoration:underline;text-underline-offset:3px}
.root-card .status{align-self:flex-start}
.root-card:hover,.section-return a:hover{background:var(--hover)}
.root-card .card-detail{font-size:.85rem;color:var(--muted);overflow-wrap:anywhere}
.root-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}
.root-head>div{min-width:0;flex:1}
.root-head .status{margin-top:8px}
.hero-jump{margin-top:12px}
.section-return a{display:inline-flex;align-items:center;min-height:44px;max-width:100%;padding:8px 12px;color:var(--teal);font-weight:700;border:1px solid var(--line);border-radius:6px}
a:focus-visible,[tabindex="-1"]:focus{outline:3px solid var(--focus);outline-offset:3px}
[tabindex="-1"]{scroll-margin-top:12px}
.split{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;margin-top:16px;align-items:start}
.split>div{min-width:0}
table{table-layout:fixed;border-collapse:collapse;width:100%;margin-top:8px}
th,td{text-align:left;vertical-align:top;padding:8px 6px;border-bottom:1px solid var(--line);overflow-wrap:anywhere;word-break:normal}
thead th{font-size:.83rem;color:var(--muted)}
tbody th{font-weight:650}
tbody tr:last-child th,tbody tr:last-child td{border-bottom:0}
.format-table col:first-child{width:20%}
.format-table col:nth-child(2){width:20%}
.format-table col:nth-child(3),.format-table col:nth-child(4){width:30%}
.finding-table col:first-child{width:24%}
.finding-table col:nth-child(2){width:58%}
.finding-table col:nth-child(3){width:18%}
.severity{display:inline-block;font-size:.82rem;font-weight:700;border-radius:5px;padding:3px 5px;max-width:100%;overflow-wrap:anywhere}
.empty-note{padding:10px 0;color:var(--muted)}
.notes{font-size:.88rem}
.notes p+p{margin-top:6px}
@media(max-width:760px){.split{grid-template-columns:minmax(0,1fr)}#overall-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}#overall-metrics>div:nth-child(n){grid-column:span 1}#overall-metrics>div:first-child{grid-column:span 2}}
@media(max-width:470px){.hero,.panel,.notes{border-radius:8px}.metric-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.metric-grid>div{padding:8px}th,td{padding:7px 3px;font-size:.82rem}.root-head{gap:7px}.root-head>div{flex-basis:100%}}
@media print{main{width:100%;padding:0}.section-return{display:none}.root-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.root-card{break-inside:avoid}.split{display:block}.split>div+div{margin-top:14px}h2,h3{break-after:avoid}thead{display:table-header-group}tr,.metric-grid>div{break-inside:avoid}a:focus-visible,[tabindex="-1"]:focus{outline:none}}
@media screen and (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#101b22;--surface:#182a34;--ink:#e8f2f4;--muted:#adc2ce;--line:#697f8d;--teal:#6cd7ca;--focus:#8fbeff;--pass:#8ce0b5;--pass-bg:#183d33;--warn:#ffd08a;--warn-bg:#462f16;--bad:#ffabb5;--bad-bg:#4a232a;--hover:#203b40}}
</style></head><body><main>
"""
FORMAT_LABELS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
STATUS_LABELS = {
    0: ("pass", "Complete: no findings (exit 0)"),
    1: ("warning", "Complete: findings (exit 1)"),
    2: ("error", "Incomplete: observed subset only (exit 2)"),
}
METRIC_LABELS = {
    "asset_count": "Observed records", "file_bytes": "Observed file bytes",
    "encoded_pixels": "Observed encoded pixels", "error_count": "Error records",
    "warning_count": "Warning records", "complete_root_count": "Complete roots",
    "root_count": "Indexed roots", "entries_seen": "Entries seen",
}


def status_badge(code, element_id=""):
    css, title = STATUS_LABELS[code]
    attr = f' id="{element_id}"' if element_id else ""
    return f'<span class="status {css}"{attr}>{title}</span>'


def html_metrics(observed, additional, element_id=""):
    attr = f' id="{element_id}"' if element_id else ""
    yield f'<dl class="metric-grid"{attr}>'
    for key, value in (*observed.items(), *additional.items()):
        yield (f'<div data-metric="{key}"><dt>{METRIC_LABELS[key]}</dt>'
               f'<dd class="number">{value}</dd></div>')
    yield '</dl>'


def html_formats(rows, prefix):
    heading = f"{prefix}-formats-title"
    yield (f'<h3 id="{heading}">Observed selected formats</h3>'
           f'<table class="format-table" aria-labelledby="{heading}">'
           '<colgroup><col><col><col><col></colgroup><thead><tr>'
           '<th scope="col">Format</th><th scope="col">Records</th>'
           '<th scope="col">File bytes</th><th scope="col">Encoded pixels</th>'
           '</tr></thead><tbody>')
    for row in rows:
        yield (f'<tr><th scope="row">{FORMAT_LABELS[row["format"]]}</th>'
               f'<td class="number">{row["asset_count"]}</td>'
               f'<td class="number">{row["file_bytes"]}</td>'
               f'<td class="number">{row["encoded_pixels"]}</td></tr>')
    yield '</tbody></table>'


def html_findings(counts, prefix):
    heading = f"{prefix}-findings-title"
    yield f'<h3 id="{heading}">Finding code counts</h3>'
    if not counts["by_code"]:
        yield '<p class="empty-note">No finding records.</p>'
        return
    yield (f'<table class="finding-table" aria-labelledby="{heading}">'
           '<colgroup><col><col><col></colgroup><thead><tr>'
           '<th scope="col">Severity</th><th scope="col">Finding code</th>'
           '<th scope="col">Count</th></tr></thead><tbody>')
    for group in counts["by_code"]:
        severity, code = group["severity"], escape(group["code"])
        yield (f'<tr><td><span class="severity {severity}">{severity}</span></td>'
               f'<th scope="row"><code>{code}</code></th><td class="number">{group["count"]}</td></tr>')
    yield '</tbody></table>'


def html_details(summary, prefix):
    yield '<div class="split"><div>'
    yield from html_formats(summary["observed_formats"], prefix)
    yield '</div><div>'
    yield from html_findings(summary["finding_counts"], prefix)
    yield '</div></div>'


def render_html(summary):
    # All values come from summarize(), which validates every source before
    # constructing this model. Numeric values are exact integers, never JS
    # numbers; escaping is still applied to displayed IDs and code labels.
    yield HTML_HEADER
    counts = summary["finding_counts"]
    yield ('<header class="hero"><p class="eyebrow">TORIS ASSET DOCTOR / PROJECT REPORT</p>'
           '<h1>Project asset preflight</h1>'
           '<p class="lead">Observed metadata and finding codes across checked JSON roots.</p>'
           f'<div class="hero-status">{status_badge(summary["preflight_exit_code"], "preflight-status")}</div>')
    if summary["complete"]:
        yield '<p class="scope" id="observation-scope">All indexed roots completed. Keep the original scanner gate and reports.</p>'
    else:
        yield ('<p class="scope" id="observation-scope"><strong>The scan is incomplete.</strong> '
               'Totals are the observed subset only, not an exhaustive inventory. Keep exit 2; omitted assets may exist.</p>')
    yield from html_metrics(summary["observed"], {
        "error_count": counts["error_count"], "warning_count": counts["warning_count"],
        "complete_root_count": summary["complete_root_count"], "root_count": summary["root_count"],
    }, "overall-metrics")
    yield ('<p class="section-return hero-jump"><a href="#overall-details-title">'
           'See overall format and finding breakdown</a></p></header>')
    yield ('<section class="panel" aria-labelledby="root-overview-title">'
           '<h2 id="root-overview-title" tabindex="-1">Root overview</h2>'
           '<p class="hint">Choose a root to review its observed formats and finding code counts.</p>'
           '<nav aria-labelledby="root-overview-title"><ul class="root-grid">')
    for number, row in enumerate(summary["roots"], 1):
        name = escape(row["id"])
        counts = row["finding_counts"]
        yield (f'<li><a class="root-card" href="#root-{number}-title"><span class="root-label">{name}</span>'
               f'{status_badge(row["scanner_exit_code"])}'
               f'<span class="card-detail">Observed records: {row["observed"]["asset_count"]}; '
               f'errors: {counts["error_count"]}; warnings: {counts["warning_count"]}</span></a></li>')
    yield '</ul></nav></section>'
    yield ('<section class="panel" aria-labelledby="overall-details-title">'
           '<div class="root-head"><div><h2 id="overall-details-title" tabindex="-1">Overall observed breakdown</h2></div>'
           '<p class="section-return"><a href="#root-overview-title">Back to root overview</a></p></div>'
           '<p class="hint">Counts span every logical root; repeated assets are not deduplicated.</p>')
    yield from html_details(summary, "overall")
    yield '</section>'
    for number, row in enumerate(summary["roots"], 1):
        prefix = f"root-{number}"
        name = escape(row["id"])
        scope = ", ".join(FORMAT_LABELS[fmt] for fmt in row["selected_formats"])
        counts = row["finding_counts"]
        yield (f'<section class="panel root-panel" aria-labelledby="{prefix}-title">'
               f'<div class="root-head"><div><h2 id="{prefix}-title" tabindex="-1">{name}</h2>'
               f'{status_badge(row["scanner_exit_code"])}</div>'
               '<p class="section-return"><a href="#root-overview-title">Back to root overview</a></p></div>'
               f'<p class="scope root-meta">Source schema {row["source_schema_version"]} · Selected: {scope}</p>')
        if not row["complete"]:
            yield ('<p class="hint"><strong>Observed subset only.</strong> '
                   'This root remains incomplete; zero observed records does not establish an empty folder.</p>')
        yield from html_metrics(row["observed"], {
            "entries_seen": row["entries_seen"], "error_count": counts["error_count"],
            "warning_count": counts["warning_count"],
        })
        yield from html_details(row, prefix)
        yield '</section>'
    yield ('<footer class="notes"><p><strong>Metadata only.</strong> Each observed record is counted in its logical root. '
           'These are not packaged assets, unique files or content, decoded memory, or GPU-memory estimates.</p>'
           '<p>Asset paths, original root paths and original finding messages are omitted. '
           'Use the original preflight reports and their gate status for details; image contents and engine imports are not verified here.</p>'
           '</footer></main></body></html>\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="existing checked canonical JSON preflight reports")
    parser.add_argument("--html", action="store_true", help="write a self-contained offline overview instead of JSON")
    args = parser.parse_args()
    try:
        summary = summarize(args.reports)
        payload = bytearray()
        if args.html:
            for chunk in render_html(summary):
                data = chunk.encode("utf-8")
                if len(payload) + len(data) > MAX_OUTPUT_BYTES:
                    raise ValueError("preflight summary exceeds 8 MiB")
                payload.extend(data)
        else:
            for chunk in json.JSONEncoder(indent=2, ensure_ascii=True).iterencode(summary):
                if len(payload) + len(chunk) >= MAX_OUTPUT_BYTES:
                    raise ValueError("preflight summary exceeds 8 MiB")
                payload.extend(chunk.encode("ascii"))
            payload.extend(b"\n")
    except OSError:
        print("Cannot summarize preflight: could not read source data", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as error:
        print(f"Cannot summarize preflight: {error}", file=sys.stderr)
        return 2

    # Output only after all indexed reports and result-size checks pass.
    pending = memoryview(payload)
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if written is None or written <= 0:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write preflight summary", file=sys.stderr)
        return 2
    # An incomplete-but-valid observed summary deliberately remains exit 2.
    return summary["preflight_exit_code"]


if __name__ == "__main__":
    sys.exit(main())
