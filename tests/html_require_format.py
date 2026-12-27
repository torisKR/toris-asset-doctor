"""Check selected-format presence in actual offline Chromium reports.

Run after cargo build --release:
    python tests/html_require_format.py --chromium-executable PATH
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
from html_report import png, put, run, snapshot

FLAG = "--require-format"
CODE = "ASSET_REQUIRED_FORMAT_MISSING"


def cases(base):
    fixtures = Path(__file__).resolve().parent / "fixtures"
    jpeg = (fixtures / "jpeg" / "orientation-6.jpg").read_bytes()
    webp = (fixtures / "webp" / "aligned.webp").read_bytes()
    animated = (fixtures / "webp" / "animated.webp").read_bytes()
    put(base, "mixed/tile.png", png(32, 16))
    put(base, "mixed/photo.JPG", jpeg)
    put(base, "mixed/sheet.webp", webp)
    put(base, "only-png/tile.png", png(32, 16))
    put(base, "broken/tile.png", png(32, 16))
    put(base, "broken/bad.webp", b"ordinary text")
    put(base, "broken/animated.webp", animated)
    put(base, "broken/build/pruned.webp", webp)
    put(base, "partial/a-known.png", png(32, 16))
    put(base, "partial/z-child/b.jpg", jpeg)
    put(base, "naming/UI/Tile.PNG", png(32, 16))
    put(base, "naming-partial/A.png", png(32, 16))
    put(base, "naming-partial/z-child/b.jpg", jpeg)
    (base / "empty").mkdir()
    return [
        ("mixed", ["--jpeg", "--webp"], 0, None),
        ("mixed", ["--jpeg", "--webp", FLAG, "png"], 0, {FLAG: "png"}),
        ("mixed", ["--jpeg", FLAG, "jpeg", "--max-assets", "1"], 1,
         {"--max-assets": "1", FLAG: "jpeg"}),
        ("mixed", ["--webp", FLAG, "webp"], 0, {FLAG: "webp"}),
        ("only-png", ["--jpeg", FLAG, "jpeg"], 1, {FLAG: "jpeg"}),
        ("only-png", ["--webp", FLAG, "webp"], 1, {FLAG: "webp"}),
        ("broken", ["--webp", FLAG, "webp"], 1, {FLAG: "webp"}),
        ("empty", ["--require-assets", FLAG, "png"], 1,
         {FLAG: "png", "--require-assets": "Enabled"}),
        ("partial", ["--jpeg", "--max-entries", "2", FLAG, "jpeg"], 2,
         {"--max-entries": "2", FLAG: "jpeg"}),
        ("missing", ["--webp", FLAG, "webp"], 2, {FLAG: "webp"}),
        ("naming", ["--jpeg", "--lowercase-paths", FLAG, "jpeg"], 1,
         {"--lowercase-paths": "Enabled", FLAG: "jpeg"}),
        ("naming", ["--lowercase-paths", FLAG, "png"], 1,
         {"--lowercase-paths": "Enabled", FLAG: "png"}),
        ("naming-partial", ["--jpeg", "--lowercase-paths", "--max-entries", "2", FLAG, "jpeg"], 2,
         {"--max-entries": "2", "--lowercase-paths": "Enabled", FLAG: "jpeg"}),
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
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views = findings = jumps = 0
    with tempfile.TemporaryDirectory(prefix="asset-required-format-html-") as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, code, changed) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            report = json.loads(run(binary, base, command + ["--json"], code))
            actual = [issue for issue in report["issues"] if issue["code"] == CODE]
            required = changed[FLAG] if changed and FLAG in changed else None
            expected = int(required is not None and report["complete"]
                           and not any(a.get("format", "png") == required for a in report["assets"]))
            assert len(actual) == expected
            if actual:
                assert actual[0]["severity"] == "warning" and actual[0]["path"] == ""
                label = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}[required]
                assert f"No {label} metadata records were read successfully" in actual[0]["message"]
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            if required is not None:
                # The extra policy may change findings/status, never observed
                # format totals. Compare the complete actual HTML region,
                # including explicit zero-pixel cards and the incomplete hint.
                previous = flags.copy()
                offset = previous.index(FLAG)
                del previous[offset:offset + 2]
                prior_code = (2 if not report["complete"] else
                              int(any(i["code"] != CODE for i in report["issues"])))
                prior_html = run(binary, base, ["scan", name, *previous, "--html"], prior_code)
                start = b'<section class="format-summary"'
                def observed_region(value):
                    return value.split(start, 1)[1].split(b"</section>\n", 1)[0]
                assert observed_region(html) == observed_region(prior_html)
            settings = list({**DEFAULTS, **changed}.items()) if changed is not None else None
            output = base / f"required-format-report-{index}.html"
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
                    qualification = "The selected-format requirement also requires a completed scan."
                    assert (qualification in " ".join(hint)) == (required is not None and not report["complete"])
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
              f"{findings} rendered selected-format findings, {jumps} original nav jumps, no requests/writes")
        browser.close()


if __name__ == "__main__":
    main()
