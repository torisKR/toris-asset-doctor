"""Actual offline Chromium checks for the complete-inventory pixel budget.

Run after cargo build --release:
    python tests/html_total_image_pixels.py --chromium-executable PATH
"""
import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright
from html_appearance import assert_palette, assert_text_contrast, assert_focus, computed_style, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS, ORDER, assert_settings
from html_report import assert_rankings, jpeg_frame, png
from webp_contract import fixtures, STATIC_BYTES, decode, call, snapshot, put

FLAG = "--max-total-image-pixels"
TOTAL = "ASSET_TOTAL_IMAGE_PIXELS_LARGE"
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

def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor"))
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    findings = "FINDINGS · review required (exit 1)"
    passed = "PASS · no findings (exit 0)"
    incomplete = "INCOMPLETE · scan could not finish (exit 2)"
    views = settings_rows = total_rows = code_rows = jumps = 0
    ratios = {"light": 100.0, "dark": 100.0}
    with tempfile.TemporaryDirectory(prefix="asset-total-image-pixels-html-") as temp, sync_playwright() as pw:
        base = Path(temp)
        fixtures(base)
        put(base / "triple", "tile.png", png(32, 16))
        put(base / "triple", "frame.JPG", b"\xff\xd8" + jpeg_frame(64, 8))
        put(base / "triple", "sprite.WEBP", STATIC_BYTES["aligned.webp"])
        put(base / "triple", "build/pruned.png", png(32, 16))
        for index in range(5):
            put(base / "near", f"{index}.png", png(2147483647, 2147483647, header_only=True))
        budget = ["--require-assets", "--min-edge-pixels", "16", "--max-edge-pixels", "32",
                  "--max-file-bytes", "1", "--max-image-pixels", "1", "--max-total-file-bytes", "1",
                  "--dimension-multiple", "16x8", "--aspect-ratio", "1:1", "--exact-dimensions", "64x32", FLAG, "1"]
        cases = [
            ("one", ["--webp"], 0, passed),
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
        ]
        browser = pw.chromium.launch(**options)
        for index, (name, flags, exit_code, status) in enumerate(cases):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            report = decode(call(binary, base, command, exit_code))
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
            if not report["complete"]:
                assert not any(i["code"] in ("ASSET_INVENTORY_EMPTY", "ASSET_TOTAL_FILE_BYTES_LARGE", TOTAL) for i in report["issues"])
                if name in ("partial", "capped"):
                    assert total > limit
            if name == "triple":
                assert total == 1536 and len(report["assets"]) == 3
            if name == "near":
                assert total == 23058430070662103045
            expected = effective(flags)
            html = call(binary, base, command, exit_code, "--html")
            assert html == call(binary, base, command, exit_code, "--html")
            assert html.count(INCOMPLETE_HINT.encode()) == int(chosen and not report["complete"])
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
                    ratios[appearance] = min(ratios[appearance], assert_totals(page, report), assert_text_contrast(page))
                    assert_detail_rows(page, report)
                    code = page.locator("#warning-findings .entry").filter(has=page.get_by_text(TOTAL, exact=True))
                    expect(code).to_have_count(wanted)
                    if wanted:
                        expect(code.locator(".path")).to_have_text("(scan root)")
                        expect(code.locator(".message")).to_have_text(rows[0]["message"])
                    total_rows += wanted
                    breakdown_ratio, count = assert_breakdown(page, report)
                    if breakdown_ratio is not None:
                        ratios[appearance] = min(ratios[appearance], breakdown_ratio)
                    code_rows += count
                    aggregate_code = page.locator(".finding-code-row").filter(has=page.get_by_text(TOTAL, exact=True))
                    expect(aggregate_code).to_have_count(wanted)
                    if wanted:
                        expect(aggregate_code.locator("dd")).to_have_text("1")
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_details_visible(page, report)
                    assert_breakdown(page, report)
                    assert_settings(page, expected, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, expected, report)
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
                    assert_breakdown(page, report)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
                    assert not errors and all(req == url for req in requests)
                    assert snapshot(tree) == before
                    page.close()
                    views += 1
        browser.close()
    print(f"PASS: {views} actual aggregate-pixel Chromium screens and light print states, {settings_rows} exact setting rows, {total_rows} exact root findings, {code_rows} code-count rows, {jumps} native code-summary jumps, text contrast light {ratios['light']:.2f}:1 dark {ratios['dark']:.2f}:1, no requests/writes")

if __name__ == "__main__":
    main()
