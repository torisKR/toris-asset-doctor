#!/usr/bin/env python3
"""Compare two complete, trusted Asset Doctor JSON inventories without opening assets."""
import argparse
from html import escape
import json
from pathlib import Path
import sys
import unicodedata


FIELDS = {"schema_version", "complete", "entries_seen", "assets", "issues"}
ASSET_FIELDS = {"path", "width", "height", "bytes"}
ISSUE_FIELDS = {"severity", "code", "path", "message"}
U64_MAX = (1 << 64) - 1
# Native metadata bounds, not texture budgets or full decoder guarantees.
BOUNDS = {
    "png": ((1 << 31) - 1, 33, U64_MAX),
    "jpeg": (65535, 15, U64_MAX),
    "webp": (16384, 26, (1 << 32) - 2),
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def reject_constant(_):
    raise ValueError("non-finite JSON constant")


def integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def string(value, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value):
        return False
    try:
        value.encode("utf-8")  # The native report contains Unicode scalar text.
    except UnicodeError:
        return False
    return True


def inventory_path(value):
    # Treat the report path as a relative slash-separated label, never an OS
    # path. Keep distinct case and Unicode spellings exactly as supplied.
    if not string(value, nonempty=True) or "\\" in value:
        return False
    if any(part in ("", ".", "..") for part in value.split("/")):
        return False
    return not any(unicodedata.category(c) == "Cc" or c in "\u061c\u200e\u200f"
                   or "\u2028" <= c <= "\u202e" or "\u2066" <= c <= "\u206f" for c in value)


def validate(report, *, allow_incomplete=False):
    if not isinstance(report, dict) or type(report.get("schema_version")) is not int:
        raise ValueError("expected a versioned JSON report object")
    schema = report["schema_version"]
    if schema not in (1, 3, 4):
        raise ValueError("supported inventory schemas are 1, 3 and 4")
    if set(report) != (FIELDS | ({"selected_formats"} if schema == 4 else set())):
        raise ValueError("report fields do not match the selected schema")
    if allow_incomplete:
        if type(report["complete"]) is not bool:
            raise ValueError("invalid report completeness marker")
    elif report["complete"] is not True:
        raise ValueError("only complete reports can be compared")
    if schema == 1:
        formats = ["png"]
    elif schema == 3:
        formats = ["png", "jpeg"]
    else:
        formats = report["selected_formats"]
        if formats not in (["png", "webp"], ["png", "jpeg", "webp"]):
            raise ValueError("invalid schema 4 selected_formats")
    if (not integer(report["entries_seen"], 0, 20000)
            or not isinstance(report["assets"], list)
            or len(report["assets"]) > report["entries_seen"]
            or not isinstance(report["issues"], list)):
        raise ValueError("invalid entry count, assets or issues list")
    for number, issue in enumerate(report["issues"], 1):
        if (not isinstance(issue, dict) or set(issue) != ISSUE_FIELDS
                or issue["severity"] not in ("error", "warning")
                or not string(issue["code"], nonempty=True)
                or not string(issue["path"]) or not string(issue["message"])):
            raise ValueError(f"invalid issue record {number}")
    inventory = {}
    expected_fields = ASSET_FIELDS | ({"format"} if schema != 1 else set())
    for number, asset in enumerate(report["assets"], 1):
        if not isinstance(asset, dict) or set(asset) != expected_fields:
            raise ValueError(f"invalid asset record {number} fields")
        path = asset["path"]
        fmt = asset.get("format", "png")
        if not inventory_path(path) or path in inventory:
            raise ValueError(f"invalid or repeated asset path in record {number}")
        if fmt not in formats:
            raise ValueError(f"asset record {number} format is outside selected scope")
        edge_max, byte_min, byte_max = BOUNDS[fmt]
        if (not integer(asset["width"], 1, edge_max)
                or not integer(asset["height"], 1, edge_max)
                or not integer(asset["bytes"], byte_min, byte_max)):
            raise ValueError(f"invalid asset record {number} dimensions or file bytes")
        inventory[path] = {"format": fmt, "width": asset["width"], "height": asset["height"], "bytes": asset["bytes"]}
    return schema, formats, inventory


def read_report(path, name):
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except OSError as error:
        raise ValueError(f"could not read {name} report") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{name} report is not valid UTF-8 JSON") from error
    try:
        return validate(data)
    except ValueError as error:
        raise ValueError(f"{name} report: {error}") from error


def totals(inventory):
    return {"asset_count": len(inventory),
            "file_bytes": sum(asset["bytes"] for asset in inventory.values()),
            "encoded_pixels": sum(asset["width"] * asset["height"] for asset in inventory.values())}


def compare(before, after):
    schema, formats, old = before
    if (schema, formats) != after[:2]:
        raise ValueError("reports must have the same schema and selected formats")
    new = after[2]
    old_totals, new_totals = totals(old), totals(new)
    shared = old.keys() & new.keys()
    changed = [{"path": path, "before": old[path], "after": new[path]}
               for path in sorted(shared) if old[path] != new[path]]
    return {
        "comparison_schema_version": 1,
        "source_schema_version": schema,
        "selected_formats": formats,
        "before": old_totals,
        "after": new_totals,
        "delta": {key: new_totals[key] - old_totals[key] for key in old_totals},
        "added": [{"path": path, **new[path]} for path in sorted(new.keys() - old.keys())],
        "removed": [{"path": path, **old[path]} for path in sorted(old.keys() - new.keys())],
        "metadata_changed": changed,
        "unchanged_count": len(shared) - len(changed),
    }


# Static document only: no scripts, file links, external resources or paths
# in attributes. The result has already passed the existing validation.
HTML_HEADER = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>Toris Asset Doctor inventory comparison</title>
<style>
:root{color-scheme:light;--bg:#edf3f4;--surface:#fff;--ink:#142b37;--muted:#465d67;--line:#cbd9df;--teal:#096b65;--focus:#1f5bbb}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{width:min(1120px,100%);margin:auto;padding:clamp(12px,4vw,42px)}
.hero,.panel,.notes{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:clamp(14px,3vw,28px);min-width:0}
.hero{border-top:4px solid var(--teal)}.panel,.notes{margin-top:14px}
h1,h2,h3,p,dl,dd{margin:0}h1{font-size:clamp(1.65rem,4vw,2.4rem);line-height:1.2;letter-spacing:-.025em}h2{font-size:1.25rem;line-height:1.35}h3{font-size:1rem;line-height:1.4}
.eyebrow{font-size:.76rem;font-weight:720;letter-spacing:.075em;color:var(--teal);margin-bottom:6px}.lead,.scope,.hint,.path-note,.notes{color:var(--muted)}
.lead{margin-top:9px}.scope{margin-top:8px}.hint,.path-note{font-size:.87rem}.scope,.hint,.notes,.metric-card,.count-card{overflow-wrap:anywhere}
.totals{margin-top:18px;padding-top:14px;border-top:1px solid var(--line)}.metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:8px}
.metric-card,.count-card{border:1px solid var(--line);border-radius:8px;padding:10px;min-width:0}.metric-card h3,.count-card dt{color:var(--teal);font-weight:720}
.metric-values{margin-top:7px}.metric-values>div{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px;align-items:baseline;padding:6px 0;border-bottom:1px solid var(--line)}.metric-values>div:last-child{border-bottom:0}.metric-values dt,.record-values dt{font-size:.84rem;color:var(--muted);font-weight:650}.metric-values dd{font-weight:700;font-size:1.12rem;line-height:1.4;text-align:right}.metric-delta{color:var(--teal)}
.count-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:8px}.count-card dt{font-size:.87rem}.count-card dd{font-size:1.5rem;font-weight:720}
.number,code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-variant-numeric:tabular-nums}.number{overflow-wrap:anywhere}
.jump{display:flex;flex-wrap:wrap;gap:7px;margin-top:12px}.jump a,.section-return a{color:var(--teal);font-weight:700;text-decoration:none;border:1px solid var(--line);padding:9px 12px;min-height:44px;display:inline-flex;align-items:center;border-radius:6px}.jump a:hover,.section-return a:hover{background:var(--bg);text-decoration:underline}
a:focus-visible,[tabindex="-1"]:focus{outline:3px solid var(--focus);outline-offset:3px}[tabindex="-1"]{scroll-margin-top:12px}
.panel>.hint{margin-top:5px}.table-wrap{margin-top:12px}table{table-layout:fixed;border-collapse:collapse;width:100%}col.path-column{width:42%}
th,td{text-align:left;vertical-align:top;padding:10px 8px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}thead th{font-size:.84rem;color:var(--muted)}tbody th{font-weight:650}tbody tr:last-child th,tbody tr:last-child td{border-bottom:0}
.path{white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:isolate}.path-note{font-weight:400;margin-top:4px;overflow-wrap:anywhere}
.record-values>div{display:grid;grid-template-columns:minmax(0,1fr);gap:0;padding:3px 0}.record-values dd{font-weight:650;overflow-wrap:anywhere}.record-format{color:var(--teal)}
.change-fields{margin-bottom:8px}.compare-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.comparison-side{border:1px solid var(--line);border-radius:6px;padding:8px;min-width:0}.side-label{font-weight:720;color:var(--teal);margin-bottom:3px}
.empty-note{padding:12px 0;color:var(--muted)}.section-return{padding-top:12px}.notes{font-size:.88rem}.notes p+p{margin-top:8px}
@media(max-width:760px){.metric-grid{grid-template-columns:minmax(0,1fr)}.count-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.compare-pair{grid-template-columns:minmax(0,1fr)}}
@media(max-width:470px){.hero,.panel,.notes{border-radius:8px}.jump a{flex:1 1 110px;justify-content:center}col.path-column{width:38%}th,td{padding:7px 4px;font-size:.86rem}.comparison-side{padding:6px}}
@media print{.jump,.section-return{display:none}main{width:100%;padding:0}a:focus-visible,[tabindex="-1"]:focus{outline:none}thead{display:table-header-group}tr{break-inside:avoid}}
@media screen and (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#101b22;--surface:#182a34;--ink:#e8f2f4;--muted:#adc2ce;--line:#697f8d;--teal:#6cd7ca;--focus:#8fbeff}}
</style></head><body><main>
'''

FORMAT_LABELS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}


def position_ranges(text):
    """Render consecutive U+200B positions as ranges, without per-character storage."""
    spans = []
    start = end = None
    for index, char in enumerate(text, 1):
        if char != "\u200b":
            continue
        if start is None:
            start = end = index
        elif index == end + 1:
            end = index
        else:
            spans.append(str(start) if start == end else f"{start}–{end}")
            start = end = index
    if start is not None:
        spans.append(str(start) if start == end else f"{start}–{end}")
    return ", ".join(spans)


def path_note(path):
    # Exactly the same narrow visible ambiguity types as the scan HTML.
    # Raw paths remain the comparison keys and are never normalized.
    notes = []
    for component_number, component in enumerate(path.split("/"), 1):
        leading = len(component) - len(component.lstrip(" "))
        trailing = len(component) - len(component.rstrip(" "))
        zero_width = component.count("\u200b")
        parts = []
        space = lambda n: "space" if n == 1 else "spaces"
        if leading and leading == len(component):
            parts.append(f"entire component is {leading} ASCII {space(leading)} (U+0020)")
        else:
            if leading:
                parts.append(f"{leading} leading ASCII {space(leading)} (U+0020)")
            if trailing:
                parts.append(f"{trailing} trailing ASCII {space(trailing)} (U+0020)")
        if zero_width:
            position = "position" if zero_width == 1 else "positions"
            parts.append(f"{zero_width} zero-width {space(zero_width)} (U+200B) at 1-based scalar {position} {position_ranges(component)}")
        if parts:
            notes.append(f"component {component_number}: " + ", ".join(parts))
    return "; ".join(notes)


def path_html(path):
    # BOM is shown as an explicit escape, unambiguous because the reader
    # rejects literal backslashes. Other accepted scalar spellings remain
    # literal text. The JSON mode retains the exact original label.
    visible = path.replace("\ufeff", r"\u{feff}")
    text = f'<code class="path" dir="ltr">{escape(visible)}</code>'
    note = path_note(path)
    if note:
        text += f'<p class="path-note"><strong>Path note:</strong> {escape(note)}</p>'
    return text


def record_html(record):
    """The validated metadata record has a fixed format and integer values."""
    return (
        '<dl class="record-values">'
        f'<div><dt>Format</dt><dd class="record-format">{FORMAT_LABELS[record["format"]]}</dd></div>'
        f'<div><dt>Encoded dimensions</dt><dd class="number record-dimensions">{record["width"]} × {record["height"]} px</dd></div>'
        f'<div><dt>File bytes</dt><dd class="number record-bytes">{record["bytes"]}</dd></div></dl>'
    )


def changed_fields(before, after):
    fields = []
    if before["format"] != after["format"]:
        fields.append("format")
    if (before["width"], before["height"]) != (after["width"], after["height"]):
        fields.append("encoded dimensions")
    if before["bytes"] != after["bytes"]:
        fields.append("file bytes")
    return ", ".join(fields)


def changed_html(row):
    before, after = row["before"], row["after"]
    return (f'<p class="hint change-fields"><strong>Changed:</strong> {changed_fields(before, after)}</p>'
            '<div class="compare-pair"><div class="comparison-side before-side">'
            f'<p class="side-label">Before</p>{record_html(before)}</div>'
            '<div class="comparison-side after-side">'
            f'<p class="side-label">After</p>{record_html(after)}</div></div>')


# Static identifiers and headings. No row-derived links/attributes.
SECTIONS = (
    ("added", "Added inventory records", "Metadata present only in the later observed inventory; not proof of physical file creation.", "No added inventory records."),
    ("removed", "Removed inventory records", "Metadata present only in the earlier observed inventory; not proof of physical file deletion.", "No removed inventory records."),
    ("metadata_changed", "Metadata changed", "The same exact relative path has different inventoried format, encoded dimensions, or file bytes. This is not proof of content change.", "No metadata differences at shared paths."),
)


def section_html(parts, key, title, hint, empty, rows):
    heading = key.replace("_", "-") + "-title"
    description = key.replace("_", "-") + "-hint"
    parts.append(f'<section class="panel" aria-labelledby="{heading}"><h2 id="{heading}" tabindex="-1">{title} ({len(rows)})</h2><p class="hint" id="{description}">{hint}</p>\n')
    if not rows:
        parts.append(f'<p class="empty-note">{empty}</p>\n</section>\n')
        return
    column = "Before / after metadata" if key == "metadata_changed" else "Observed metadata"
    parts.append(f'<div class="table-wrap"><table aria-labelledby="{heading}" aria-describedby="{description}"><colgroup><col class="path-column"><col></colgroup><thead><tr><th scope="col">Relative path</th><th scope="col">{column}</th></tr></thead><tbody>\n')
    for row in rows:
        metadata = changed_html(row) if key == "metadata_changed" else record_html(row)
        parts.append(f'<tr><th scope="row">{path_html(row["path"])}</th><td>{metadata}</td></tr>\n')
    parts.append('</tbody></table></div>\n')
    if len(rows) >= 20:
        parts.append('<p class="section-return"><a href="#comparison-title">Back to comparison summary</a></p>\n')
    parts.append('</section>\n')


def growth_gate_html(result):
    """Static, exact presentation of the already evaluated optional gate."""
    gate = result["byte_growth_gate"]
    delta = result["delta"]["file_bytes"]
    signed = f"+{delta}" if delta > 0 else str(delta)
    verdict, explanation = (
        ("Passed", "Reported change is at or below the configured maximum (exit 0).")
        if gate["passed"] else
        ("Exceeded", "Reported change exceeds the configured maximum (exit 1).")
    )
    return (
        '<section class="totals" aria-labelledby="byte-growth-title">'
        '<h2 id="byte-growth-title">Net file-byte growth gate</h2>'
        f'<p class="hint"><strong id="byte-growth-verdict">{verdict}</strong> — {explanation}</p>'
        '<dl class="metric-values">'
        f'<div><dt>Maximum permitted growth (bytes)</dt><dd id="byte-growth-limit" class="number gate-value">{gate["limit_bytes"]}</dd></div>'
        f'<div><dt>Actual net change (bytes)</dt><dd id="byte-growth-delta" class="number gate-value">{signed}</dd></div></dl>'
        '<p class="hint">This gate uses net after-minus-before reported lengths, not package size or memory.</p></section>'
    )


def render_html(result):
    """Deterministic UTF-8 presentation of the existing comparison result."""
    scope = ", ".join(FORMAT_LABELS[fmt] for fmt in result["selected_formats"])
    gated = "byte_growth_gate" in result
    lead = ("Comparison of two complete observed metadata inventories. Review the differences; "
            "the optional byte-growth verdict is not a general policy or a file-content check."
            if gated else "Comparison of two complete observed metadata inventories. Review the differences; this is not a policy verdict or a file-content check.")
    parts = [HTML_HEADER,
             '<header class="hero" aria-labelledby="comparison-title"><p class="eyebrow">TORIS / ASSET DOCTOR · INVENTORY COMPARISON</p>',
             '<h1 id="comparison-title" tabindex="-1">Inventory metadata comparison</h1>',
             f'<p class="lead">{lead}</p>',
             f'<p class="scope"><strong>Selected formats:</strong> <span id="selected-formats">{scope}</span> · Source schema <span id="source-schema">{result["source_schema_version"]}</span></p>']
    if gated:
        parts.append(growth_gate_html(result))
    parts.append('<section class="totals" aria-labelledby="changes-title"><h2 id="changes-title">Inventory changes</h2><dl class="count-grid">')
    for label, value in (("Added records", len(result["added"])), ("Removed records", len(result["removed"])),
                         ("Metadata changed", len(result["metadata_changed"])), ("Unchanged metadata", result["unchanged_count"])):
        parts.append(f'<div class="count-card"><dt>{label}</dt><dd class="number">{value}</dd></div>')
    parts.append('</dl>')
    if not any(result[key] for key, *_ in SECTIONS):
        parts.append('<p class="hint empty-note">No metadata differences in the observed inventories. Matching metadata does not establish identical image content.</p>')
    parts.append('</section><nav class="jump" aria-label="Comparison sections">')
    for key, title, _, _ in SECTIONS:
        heading = key.replace("_", "-") + "-title"
        parts.append(f'<a href="#{heading}">{title} ({len(result[key])})</a>')
    parts.append('</nav><section class="totals" aria-labelledby="totals-title"><h2 id="totals-title">Comparison totals</h2><div class="metric-grid">')
    for key, label in (("asset_count", "Inventory records"), ("file_bytes", "Reported file bytes"), ("encoded_pixels", "Encoded pixels")):
        before, after, delta = result["before"][key], result["after"][key], result["delta"][key]
        signed = f"+{delta}" if delta > 0 else str(delta)
        parts.append(f'<div class="metric-card"><h3>{label}</h3><dl class="metric-values">'
                     f'<div><dt>Before</dt><dd class="number metric-before">{before}</dd></div>'
                     f'<div><dt>After</dt><dd class="number metric-after">{after}</dd></div>'
                     f'<div><dt>Change (after − before)</dt><dd class="number metric-delta">{signed}</dd></div></dl></div>')
    parts.append('</div></section></header>\n')
    for key, title, hint, empty in SECTIONS:
        section_html(parts, key, title, hint, empty, result[key])
    parts.append('<footer class="notes" aria-label="Comparison scope"><p>Counts include successfully inventoried metadata only. Case and Unicode spelling differences remain separate exact path labels; no rename detection. Path notes identify ASCII edge spaces and zero-width spaces; a BOM is shown as an explicit escape. Use the JSON comparison for exact machine-readable path labels.</p><p>File bytes sum reported lengths, not unique disk storage or installed size. Encoded pixels sum width × height, not decoded or GPU memory. The comparison does not compare scan findings or full image content, and unchanged metadata does not establish identical content.</p></footer>\n</main></body></html>\n')
    return "".join(parts).encode("utf-8")


def byte_growth_limit(value):
    # At most 20,000 selected records with at most u64 file bytes each.
    # Bound the spelling too, before int(), regardless of Python version.
    maximum = 20000 * U64_MAX
    if not 1 <= len(value) <= len(str(maximum)) or any(c not in "0123456789" for c in value):
        raise argparse.ArgumentTypeError("expected 1 to 24 ASCII decimal digits")
    number = int(value)
    if number > maximum:
        raise argparse.ArgumentTypeError(f"maximum byte growth is {maximum}")
    return number


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Preserve the original parser, including --html abbreviations and
    # diagnostic usage, when the new gate is not explicitly selected. A
    # literal path after "--" is data, never an option. Explicit help shows
    # the new flag; only full spelling enables the gate.
    option_words = argv[:argv.index("--")] if "--" in argv else argv
    option_names = [word.partition("=")[0] for word in option_words]
    gate_option = "--max-byte-growth"
    gated = gate_option in option_names
    help_requested = any(word in ("-h", "--help", "--he", "--hel") for word in option_words)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="complete --json report for the earlier inventory")
    parser.add_argument("after", type=Path, help="complete --json report for the later inventory")
    parser.add_argument("--html", action="store_true", help="write a self-contained offline HTML comparison instead of JSON")
    if gated or help_requested:
        parser.add_argument(gate_option, type=byte_growth_limit, action="append", metavar="N",
                            help="fail if net reported file-byte growth exceeds N (nonnegative integer)")
        if any(name.startswith("--") and len(name) > 2 and name != gate_option
               and gate_option.startswith(name) for name in option_names):
            parser.error("use the full --max-byte-growth option, not an abbreviation")
    args = parser.parse_args(argv)
    limits = getattr(args, "max_byte_growth", None)
    if limits and len(limits) != 1:
        parser.error("--max-byte-growth may only be supplied once")
    try:
        result = compare(read_report(args.before, "before"), read_report(args.after, "after"))
    except ValueError as error:
        print(f"Cannot compare inventories: {error}", file=sys.stderr)
        return 2
    status = 0
    if limits is not None:
        limit = limits[0]
        passed = result["delta"]["file_bytes"] <= limit
        result["byte_growth_gate"] = {"limit_bytes": limit, "passed": passed}
        status = 0 if passed else 1
    # Validate and compare everything before emitting any stdout. JSON escapes
    # non-ASCII text; binary stdout keeps the wire format deterministic.
    payload = render_html(result) if args.html else (json.dumps(result, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    try:
        # Write directly to the raw binary stream; if a pipe fails there are
        # no buffered bytes left for Python's shutdown flush to retry.
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        pending = memoryview(payload)
        while pending:
            written = stream.write(pending)
            if not written:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write inventory comparison", file=sys.stderr)
        return 2
    return status


if __name__ == "__main__":
    sys.exit(main())
