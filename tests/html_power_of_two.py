"""Check the opt-in power-of-two policy in actual local Chromium reports.

Run after cargo build --release:
    python tests/html_power_of_two.py --chromium-executable PATH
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

FLAG = "--power-of-two"
SUFFIX = "DIMENSION_NOT_POWER_OF_TWO"


def power_of_two(value):
    while value > 1 and value % 2 == 0:
        value //= 2
    return value == 1


def expected_findings(report):
    return [(asset["path"], f"{asset.get('format', 'png').upper()}_{SUFFIX}")
            for asset in report["assets"]
            if not (power_of_two(asset["width"]) and power_of_two(asset["height"]))]


def cases(base):
    webp = Path(__file__).resolve().parent / "fixtures" / "webp"
    for name, width, height, webp_name in [
        ("pass", 32, 16, "aligned.webp"),
        ("fail", 31, 16, "simple-lossy.webp"),
    ]:
        tree = base / name
        put(tree, "atlas.png", png(width, height))
        put(tree, "texture.jpg", b"\xff\xd8" + jpeg_frame(width, height))
        put(tree, "image.webp", (webp / webp_name).read_bytes())
    partial = base / "partial"
    put(partial, "a-known.png", png(31, 16))
    put(partial, "z-child/b.png", png(32, 16))
    (base / "empty").mkdir()
    mixed = ["--jpeg", "--webp"]
    return [
        ("pass", mixed + [FLAG], 0, {FLAG: "Enabled"}),
        ("fail", mixed, 0, None),
        ("fail", mixed + [FLAG], 1, {FLAG: "Enabled"}),
        ("partial", ["--max-entries", "2", FLAG], 2, {"--max-entries": "2", FLAG: "Enabled"}),
        ("empty", [FLAG], 0, {FLAG: "Enabled"}),
        ("empty", [FLAG, "--require-assets"], 1, {FLAG: "Enabled", "--require-assets": "Enabled"}),
        ("missing", [FLAG], 2, {FLAG: "Enabled"}),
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
    with tempfile.TemporaryDirectory(prefix="asset-power-of-two-html-") as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, code, changed) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            report = json.loads(run(binary, base, command + ["--json"], code))
            actual = [(i["path"], i["code"]) for i in report["issues"] if i["code"].endswith(SUFFIX)]
            expected = expected_findings(report) if FLAG in flags else []
            assert actual == expected, (actual, expected)
            assert all(i["severity"] == "warning" for i in report["issues"] if i["code"].endswith(SUFFIX))
            html = run(binary, base, command + ["--html"], code)
            assert run(binary, base, command + ["--html"], code) == html
            settings = list({**DEFAULTS, **changed}.items()) if changed is not None else None
            output = base / f"power-of-two-report-{index}.html"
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
              f"{findings} rendered power-of-two findings, {jumps} original nav jumps, no requests/writes")
        browser.close()


if __name__ == "__main__":
    main()
