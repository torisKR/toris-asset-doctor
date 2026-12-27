"""Actual offline Chromium checks for the complete-inventory pixel budget.

Run after cargo build --release:
    python tests/html_total_image_pixels.py --chromium-executable PATH
Optional --baseline compares the pre-observed-pixel-summary CLI exactly.
Optional --byte-baseline compares the immediate pre-observed-byte-summary CLI,
removing only the new byte paragraph; any prior pixel summary stays intact.
"""
import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright
from html_appearance import assert_palette, assert_text_contrast, assert_focus, computed_style, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_format_summary import assert_totals, text_result
from html_policy_settings import BYTE_FLAG, DEFAULTS, ORDER, assert_settings, without_byte_summary
from html_report import assert_rankings, jpeg_frame, png
from webp_contract import fixtures, STATIC_BYTES, decode, call, snapshot, put

FLAG = "--max-total-image-pixels"
TOTAL = "ASSET_TOTAL_IMAGE_PIXELS_LARGE"
BYTE_TOTAL = "ASSET_TOTAL_FILE_BYTES_LARGE"
INCOMPLETE_HINT = "The total encoded-pixel finding also requires a completed scan."
ORDERED = [*ORDER[:ORDER.index("--dimension-multiple")], FLAG, *ORDER[ORDER.index("--dimension-multiple"):]]

def effective(flags):
    values = dict(DEFAULTS)
    for name in ORDERED:
        if name not in flags:
            continue
        if name == "--require-assets":
            values[name] = "Enabled"
        else:
            value = flags[flags.index(name) + 1]
            values[name] = str(int(value)) if value.isascii() and value.isdigit() else value
    return [(name, values[name]) for name in ORDERED if name in values] if values != DEFAULTS else None

def without_observed_summary(html, selected):
    marker = b'<p class="hint" id="total-image-pixels-summary"'
    assert html.count(marker) == int(selected)
    if not selected:
        return html
    start = html.index(marker)
    end = html.index(b"</p>", start) + len(b"</p>")
    return html[:start] + html[end:]


def assert_observed_summary(page, report, maximum):
    summary = page.locator(".policy-settings #total-image-pixels-summary")
    expected = int(maximum is not None)
    expect(page.locator("#total-image-pixels-summary")).to_have_count(expected)
    expect(summary).to_have_count(expected)
    if maximum is None:
        return
    expect(summary).to_be_visible()
    total = sum(a["width"] * a["height"] for a in report["assets"])
    if not report["complete"]:
        label = "subtotal"
        status = "Observed subset only — scan incomplete; no final total-budget result."
    elif total > maximum:
        label = "total"
        status = "Above the configured maximum for this rule."
    elif total == maximum:
        label = "total"
        status = "At the configured maximum (equality allowed for this rule)."
    else:
        label = "total"
        status = "Below the configured maximum for this rule."
    assert summary.locator("strong").all_text_contents() == [
        f"Observed encoded-pixel {label}:", "Configured maximum:"]
    expect(summary.locator(".observed-total-image-pixels")).to_have_text(str(total))
    expect(summary.locator(".configured-total-image-pixels")).to_have_text(str(maximum))
    expect(summary).to_have_text(
        f"Observed encoded-pixel {label}: {total}. Configured maximum: {maximum}. {status} "
        "Sum of encoded width × height for each successfully inventoried selected path, "
        "not decoded or GPU memory."
    )
    expect(summary.locator("a, button, input, summary, [tabindex]")).to_have_count(0)
    assert summary.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor"))
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--byte-baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    byte_baseline = args.byte_baseline.resolve() if args.byte_baseline else None
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    findings = "FINDINGS · review required (exit 1)"
    passed = "PASS · no findings (exit 0)"
    incomplete = "INCOMPLETE · scan could not finish (exit 2)"
    views = settings_rows = total_rows = code_rows = jumps = comparisons = observed_summaries = 0
    observed_byte_summaries = byte_rows = byte_comparisons = 0
    ratios = {"light": 100.0, "dark": 100.0}
    with tempfile.TemporaryDirectory(prefix="asset-total-image-pixels-html-") as temp, sync_playwright() as pw:
        base = Path(temp)
        fixtures(base)
        put(base / "triple", "tile.png", png(32, 16))
        put(base / "triple", "frame.JPG", b"\xff\xd8" + jpeg_frame(64, 8))
        put(base / "triple", "sprite.WEBP", STATIC_BYTES["aligned.webp"])
        put(base / "triple", "build/pruned.png", png(32, 16))
        byte_total = sum((base / "triple" / name).stat().st_size
                         for name in ("tile.png", "frame.JPG", "sprite.WEBP"))
        for index in range(5):
            put(base / "near", f"{index}.png", png(2147483647, 2147483647, header_only=True))
        budget = ["--require-assets", "--min-edge-pixels", "16", "--max-edge-pixels", "32",
                  "--max-file-bytes", "1", "--max-image-pixels", "1", "--max-total-file-bytes", "1",
                  "--dimension-multiple", "16x8", "--aspect-ratio", "1:1", "--exact-dimensions", "64x32", FLAG, "1"]
        cases = [
            ("one", ["--webp"], 0, passed),
            ("one", ["--webp", "--max-edge-pixels", "32"], 0, passed),
            ("one", ["--webp", FLAG, "000512"], 0, passed),
            ("one", ["--webp", FLAG, "511"], 1, findings),
            ("jpeg-only", ["--jpeg", FLAG, "960000"], 0, passed),
            ("triple", ["--jpeg", "--webp", FLAG, "1536"], 0, passed),
            ("triple", ["--jpeg", "--webp", FLAG, "1535"], 1, findings),
            ("catalog", ["--webp", FLAG, "1"], 1, findings),
            ("long", ["--webp", "--jpeg", *budget], 1, findings),
            ("empty", [FLAG, "1"], 0, "COMPLETE · no PNG metadata records (exit 0)"),
            ("empty", ["--webp", "--require-assets", FLAG, "1"], 1, findings),
            ("partial", ["--webp", "--max-entries", "2", FLAG, "1", "--require-assets", "--max-total-file-bytes", "1"], 2, incomplete),
            ("capped", ["--webp", FLAG, "1", "--require-assets", "--max-total-file-bytes", "1"], 2, incomplete),
            ("bad-only", ["--webp", FLAG, "1"], 1, findings),
            ("missing", ["--webp", "--jpeg", FLAG, "1"], 2, incomplete),
            ("near", ["--max-edge-pixels", "4294967295", FLAG, "18446744073709551615"], 1, findings),
            ("triple", ["--jpeg", "--webp", BYTE_FLAG, f"000{byte_total}"], 0, passed),
            ("triple", ["--jpeg", "--webp", BYTE_FLAG, str(byte_total + 1), FLAG, "1536"], 0, passed),
            ("triple", ["--jpeg", "--webp", BYTE_FLAG, str(byte_total - 1)], 1, findings),
            ("empty", [BYTE_FLAG, "1"], 0, "COMPLETE · no PNG metadata records (exit 0)"),
            ("bad-only", ["--webp", BYTE_FLAG, "1"], 1, findings),
            ("partial", ["--webp", "--max-entries", "1", BYTE_FLAG, "1"], 2, incomplete),
            ("missing", ["--webp", "--jpeg", BYTE_FLAG, "18446744073709551615"], 2, incomplete),
        ]
        browser = pw.chromium.launch(**options)
        for index, (name, flags, exit_code, status) in enumerate(cases):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw = call(binary, base, command, exit_code)
            report = decode(raw)
            expected_schema = 4 if "--webp" in flags else 3 if "--jpeg" in flags else 1
            assert report["schema_version"] == expected_schema
            chosen = FLAG in flags
            limit = int(flags[flags.index(FLAG) + 1]) if chosen else None
            total = sum(a["width"] * a["height"] for a in report["assets"])
            wanted = int(chosen and report["complete"] and total > limit)
            rows = [i for i in report["issues"] if i["code"] == TOTAL]
            assert len(rows) == wanted
            if wanted:
                scope = "/".join(["PNG"] + (["JPEG"] if "--jpeg" in flags else []) + (["WebP"] if "--webp" in flags else []))
                assert rows == [dict(path="", code=TOTAL, severity="warning",
                    message=f"Inventoried {scope} dimensions total {total} encoded pixels, above the project budget of {limit} encoded pixels. Review the selected assets; this is not decoded or GPU memory.")]
            # Test the old root finding and new observed subtotal independently.
            byte_limit = int(flags[flags.index(BYTE_FLAG) + 1]) if BYTE_FLAG in flags else None
            observed_bytes = sum(a["bytes"] for a in report["assets"])
            assert observed_bytes == sum((tree / a["path"]).stat().st_size for a in report["assets"])
            byte_wanted = int(byte_limit is not None and report["complete"] and observed_bytes > byte_limit)
            byte_issues = [i for i in report["issues"] if i["code"] == BYTE_TOTAL]
            assert len(byte_issues) == byte_wanted
            if byte_wanted:
                scope = "/".join(["PNG"] + (["JPEG"] if "--jpeg" in flags else []) + (["WebP"] if "--webp" in flags else []))
                assert byte_issues == [dict(path="", code=BYTE_TOTAL, severity="warning",
                    message=f"Inventoried {scope} file sizes total {observed_bytes} bytes on disk, above the project budget of {byte_limit} bytes. Review the selected assets; this is not installed size.")]
            if not report["complete"]:
                assert not any(i["code"] in ("ASSET_INVENTORY_EMPTY", BYTE_TOTAL, TOTAL) for i in report["issues"])
                if name in ("partial", "capped") and chosen:
                    assert total > limit
                if name in ("partial", "capped") and byte_limit is not None:
                    if "--max-entries" in flags and flags[flags.index("--max-entries") + 1] == "1":
                        assert observed_bytes == 0
                    else:
                        assert observed_bytes > byte_limit
            if name == "triple":
                assert total == 1536 and len(report["assets"]) == 3
                assert observed_bytes == byte_total
            if name == "near":
                assert total == 23058430070662103045
            expected = effective(flags)
            html = call(binary, base, command, exit_code, "--html")
            assert html == call(binary, base, command, exit_code, "--html")
            assert html.count(INCOMPLETE_HINT.encode()) == int(chosen and not report["complete"])
            if baseline:
                assert raw == call(baseline, base, command, exit_code)
                assert text_result(binary, base, command, exit_code, not tree.exists()) == text_result(
                    baseline, base, command, exit_code, not tree.exists())
                previous_html = call(baseline, base, command, exit_code, "--html")
                without_bytes = without_byte_summary(html, report, byte_limit)
                assert without_observed_summary(without_bytes, chosen) == previous_html
                if not chosen and byte_limit is None:
                    assert html == previous_html
                comparisons += 3
            if byte_baseline:
                assert raw == call(byte_baseline, base, command, exit_code)
                assert text_result(binary, base, command, exit_code, not tree.exists()) == text_result(
                    byte_baseline, base, command, exit_code, not tree.exists())
                summary_command = [*command, "--summary"]
                assert text_result(binary, base, summary_command, exit_code, not tree.exists()) == text_result(
                    byte_baseline, base, summary_command, exit_code, not tree.exists())
                previous_html = call(byte_baseline, base, command, exit_code, "--html")
                assert without_byte_summary(html, report, byte_limit) == previous_html
                if byte_limit is None:
                    assert html == previous_html
                byte_comparisons += 4
            output = base / f"total-pixel-report-{index}.html"
            output.write_bytes(html)
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850}, color_scheme=appearance, device_scale_factor=1, has_touch=width == 320)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    expect(page.locator("#scan-status")).to_have_text(status)
                    assert_palette(page, appearance)
                    ratio, count = assert_settings(page, expected, report)
                    if ratio is not None:
                        ratios[appearance] = min(ratios[appearance], ratio)
                    settings_rows += count
                    assert_observed_summary(page, report, limit)
                    observed_summaries += int(chosen)
                    observed_byte_summaries += int(byte_limit is not None)
                    ratios[appearance] = min(ratios[appearance], assert_totals(page, report), assert_text_contrast(page))
                    assert_detail_rows(page, report)
                    code = page.locator("#warning-findings .entry").filter(has=page.get_by_text(TOTAL, exact=True))
                    expect(code).to_have_count(wanted)
                    if wanted:
                        expect(code.locator(".path")).to_have_text("(scan root)")
                        expect(code.locator(".message")).to_have_text(rows[0]["message"])
                    total_rows += wanted
                    byte_code = page.locator("#warning-findings .entry").filter(has=page.get_by_text(BYTE_TOTAL, exact=True))
                    expect(byte_code).to_have_count(byte_wanted)
                    if byte_wanted:
                        expect(byte_code.locator(".path")).to_have_text("(scan root)")
                        expect(byte_code.locator(".message")).to_have_text(byte_issues[0]["message"])
                    byte_rows += byte_wanted
                    breakdown_ratio, count = assert_breakdown(page, report)
                    if breakdown_ratio is not None:
                        ratios[appearance] = min(ratios[appearance], breakdown_ratio)
                    code_rows += count
                    aggregate_code = page.locator(".finding-code-row").filter(has=page.get_by_text(TOTAL, exact=True))
                    expect(aggregate_code).to_have_count(wanted)
                    if wanted:
                        expect(aggregate_code.locator("dd")).to_have_text("1")
                    byte_aggregate_code = page.locator(".finding-code-row").filter(has=page.get_by_text(BYTE_TOTAL, exact=True))
                    expect(byte_aggregate_code).to_have_count(byte_wanted)
                    if byte_wanted:
                        expect(byte_aggregate_code.locator("dd")).to_have_text("1")
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_details_visible(page, report)
                    assert_breakdown(page, report)
                    assert_settings(page, expected, report)
                    assert_observed_summary(page, report, limit)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, expected, report)
                    assert_observed_summary(page, report, limit)
                    assert_details_visible(page, report)
                    assert_breakdown(page, report)
                    for link in page.locator(".section-return a").all():
                        expect(link).to_be_hidden()
                    if report["issues"]:
                        expect(page.locator(".finding-code-jump")).to_be_hidden()
                        expect(page.locator("#finding-code-title")).to_be_visible()
                        assert computed_style(page.locator("#finding-code-title"), "outlineStyle") == "none"
                    page.emulate_media(media="screen", color_scheme=appearance)
                    if report["issues"]:
                        expect(page.locator(".finding-code-jump")).to_be_visible()
                        assert_focus(page.locator("#finding-code-title"), appearance)
                    assert_settings(page, expected, report)
                    assert_observed_summary(page, report, limit)
                    assert_breakdown(page, report)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
                    assert not errors and all(req == url for req in requests)
                    assert snapshot(tree) == before
                    page.close()
                    views += 1
        browser.close()
    print(f"PASS: {views} actual aggregate-budget Chromium screens and light print states, {settings_rows} exact setting rows, {observed_summaries} exact observed/maximum pixel summaries, {observed_byte_summaries} exact observed/maximum byte summaries, {total_rows} exact pixel and {byte_rows} exact byte root findings, {code_rows} code-count rows, {jumps} native code-summary jumps, text contrast light {ratios['light']:.2f}:1 dark {ratios['dark']:.2f}:1, no requests/writes; {comparisons} exact pixel-baseline and {byte_comparisons} exact byte-baseline comparisons")

if __name__ == "__main__":
    main()
