"""Check configured minimum inventory count in actual offline Chromium reports.

Run after cargo build --release:
    python tests/html_min_assets.py --chromium-executable PATH
"""
import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import assert_palette, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS, assert_settings
from html_report import jpeg_frame, png, put, run, snapshot

FLAG = "--min-assets"
CODE = "ASSET_INVENTORY_SMALL"


def cases(base):
    webp = Path(__file__).resolve().parent / "fixtures" / "webp" / "aligned.webp"
    mixed = base / "mixed"
    put(mixed, "tile.png", png(32, 16))
    put(mixed, "second.png", png(32, 16))
    put(mixed, "photo.jpg", b"\xff\xd8" + jpeg_frame(32, 16))
    put(mixed, "sheet.webp", webp.read_bytes())
    put(mixed, "build/not-counted.png", png(32, 16))
    partial = base / "partial"
    put(partial, "a-known.png", png(32, 16))
    put(partial, "z-child/b.png", png(32, 16))
    (base / "empty").mkdir()
    formats = ["--jpeg", "--webp"]
    return [
        ("mixed", formats, 0, None),
        ("mixed", formats + [FLAG, "4"], 0, {FLAG: "4"}),
        ("mixed", formats + [FLAG, "0005"], 1, {FLAG: "5"}),
        ("mixed", [FLAG, "3"], 1, {FLAG: "3"}),
        ("partial", ["--max-entries", "2", FLAG, "2"], 2, {"--max-entries": "2", FLAG: "2"}),
        ("empty", [FLAG, "1"], 1, {FLAG: "1"}),
        ("empty", ["--require-assets"], 1, {"--require-assets": "Enabled"}),
        ("missing", [FLAG, "1"], 2, {FLAG: "1"}),
    ]


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    binary = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=binary)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    options = ({"executable_path": str(args.chromium_executable.resolve())}
               if args.chromium_executable else {})
    views = findings = jumps = 0
    with tempfile.TemporaryDirectory(prefix="asset-minimum-inventory-html-") as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, code, changed) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            report = json.loads(run(binary, base, command + ["--json"], code))
            actual = [i for i in report["issues"] if i["code"] == CODE]
            minimum = int(changed[FLAG]) if changed and FLAG in changed else None
            expected = int(minimum is not None and report["complete"] and len(report["assets"]) < minimum)
            assert len(actual) == expected
            if actual:
                assert actual[0]["severity"] == "warning" and actual[0]["path"] == ""
                assert f"Inventoried {len(report['assets'])} " in actual[0]["message"]
                assert f"minimum of {minimum}." in actual[0]["message"]
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            settings = list({**DEFAULTS, **changed}.items()) if changed is not None else None
            output = base / f"min-assets-report-{index}.html"
            output.write_bytes(html)
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850},
                                            color_scheme=appearance, device_scale_factor=1,
                                            has_touch=width == 320)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    assert_palette(page, appearance)
                    assert_settings(page, settings, report)
                    hint = page.locator("#policy-settings-hint").all_text_contents()
                    qualification = "The minimum inventory count also requires a completed scan."
                    assert (qualification in " ".join(hint)) == (minimum is not None and not report["complete"])
                    assert_detail_rows(page, report)
                    assert_totals(page, report)
                    assert_breakdown(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_details_visible(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, settings, report)
                    assert_details_visible(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests) and not errors, (requests, errors)
                    assert snapshot(tree) == before
                    findings += len(actual)
                    views += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} scan states, {views} actual pages + print, "
              f"{findings} rendered minimum-count findings, {jumps} original nav jumps, no requests/writes")
        browser.close()


if __name__ == "__main__":
    main()
