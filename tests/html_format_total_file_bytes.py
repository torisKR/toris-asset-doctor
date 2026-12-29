"""Actual offline Chromium checks for selected-format byte budgets."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_palette, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_folder_summary import assert_folder_rows
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS, assert_settings
from html_report import png, put, run, snapshot

FLAG = "--max-format-total-file-bytes"
CODE = "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE"
LABELS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}


def cases(base):
    fixtures = Path(__file__).resolve().parent / "fixtures"
    jpeg = (fixtures / "jpeg/orientation-6.jpg").read_bytes()
    webp = (fixtures / "webp/aligned.webp").read_bytes()
    tile = png(32, 16)
    for i in range(25):
        put(base, f"mixed/folder-{i % 7}/tile-{i:02}.png", tile)
    put(base, "mixed/Art/Portrait.JPG", jpeg)
    put(base, "mixed/atlas/sheet.webp", webp)
    for i in range(24):
        put(base, f"partial/folder-{i % 6}/tile-{i:02}.png", tile)
    put(base, "partial/z-last/sub/photo.jpg", jpeg)
    put(base, "only-png/icon.png", tile)
    (base / "empty").mkdir()
    ptotal = 25 * len(tile)
    jtotal, wtotal = len(jpeg), len(webp)
    return [
        ("mixed", [], None, {}, 0),
        ("mixed", [], f"png:{ptotal}", {}, 0),
        ("mixed", ["--jpeg"], f"jpeg:{jtotal - 1}", {}, 1),
        ("mixed", ["--webp"], f"webp:{wtotal + 1}", {}, 0),
        ("mixed", ["--jpeg", "--webp"], f"webp:{wtotal}", {"--max-total-file-bytes": "1"}, 1),
        ("mixed", ["--jpeg", "--webp"], f"png:{ptotal - 1}", {"--max-assets": "1", "--lowercase-paths": "Enabled", "--require-format": "jpeg"}, 1),
        ("mixed", ["--jpeg", "--webp"], "png:1", {"--max-total-image-pixels": "1", "--power-of-two": "Enabled"}, 1),
        ("only-png", ["--webp"], "webp:1", {"--require-format": "webp"}, 1),
        ("empty", ["--jpeg"], "jpeg:18446744073709551615", {}, 0),
        ("partial", ["--jpeg"], "png:1", {"--max-depth": "1", "--max-total-file-bytes": "1"}, 2),
        ("missing", ["--webp"], "webp:1", {}, 2),
    ]


def region(raw, marker):
    if marker not in raw:
        return None
    return raw.split(marker, 1)[1].split(b"</section>", 1)[0]


def check_summary(page, report, chosen):
    summary = page.locator("#format-total-file-bytes-summary")
    expect(summary).to_have_count(int(chosen is not None))
    if chosen is None:
        return
    name, limit = chosen.split(":")
    limit = int(limit)
    observed = sum(a["bytes"] for a in report["assets"] if a.get("format", "png") == name)
    label = LABELS[name]
    text = summary.text_content()
    expect(summary).to_be_visible()
    expect(summary.locator(".observed-format-total-file-bytes")).to_have_text(str(observed))
    expect(summary.locator(".configured-format-total-file-bytes")).to_have_text(str(limit))
    assert f"Configured {label} maximum" in text
    assert "not unique disk storage or installed size" in text
    if not report["complete"]:
        assert f"Observed {label} file-byte subtotal" in text
        assert "no final selected-format budget result" in text
        assert "Above the configured" not in text and "Below the configured" not in text and "At the configured" not in text
    else:
        assert f"Observed {label} file-byte total" in text
        expected = ("Above the configured" if observed > limit else
                    "At the configured" if observed == limit else "Below the configured")
        assert expected in text and "no final" not in text
    assert summary.evaluate("el => el.scrollWidth <= el.clientWidth + 1")


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    default = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=default)
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views = rows = folder_rows = findings = jumps = exact = 0
    contrast = 100.0
    with tempfile.TemporaryDirectory(prefix="asset-format-byte-html-") as temp, sync_playwright() as pw:
        base = Path(temp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for i, (name, select, chosen, overrides, status) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            prior_flags = [*select]
            for k, v in overrides.items():
                prior_flags.append(k)
                if v != "Enabled":
                    prior_flags.append(v)
            full = [*prior_flags, *([FLAG, chosen] if chosen else [])]
            command = ["scan", name, *full]
            report = json.loads(run(binary, base, [*command, "--json"], status))
            observed = [issue for issue in report["issues"] if issue["code"] == CODE]
            if chosen:
                kind, maximum = chosen.split(":")
                amount = sum(a["bytes"] for a in report["assets"] if a.get("format", "png") == kind)
                assert len(observed) == int(report["complete"] and amount > int(maximum))
                if observed:
                    assert observed[0]["path"] == "" and observed[0]["severity"] == "warning"
                    assert f"{LABELS[kind]} file sizes total {amount} bytes" in observed[0]["message"]
            else:
                assert not observed
            html = run(binary, base, [*command, "--html"], status)
            assert html == run(binary, base, [*command, "--html"], status)
            prior_status = (2 if not report["complete"] else int(any(issue["code"] != CODE for issue in report["issues"])))
            prior = run(binary, base, ["scan", name, *prior_flags, "--html"], prior_status)
            for marker in (b'<section class="format-summary"', b'<section class="folder-summary"'):
                assert region(html, marker) == region(prior, marker)
            if args.baseline:
                for mode in ("--html", "--json", "--summary", "--dimensions"):
                    # Missing roots have no terminal stdout; the older contract
                    # compares real JSON/HTML fatal reports instead.
                    if name == "missing" and mode in ("--summary", "--dimensions"):
                        continue
                    arg = ["scan", name, *prior_flags, mode]
                    assert run(binary, base, arg, prior_status) == run(args.baseline.resolve(), base, arg, prior_status)
                    exact += 1
            # Follow actual option order in settings table.
            values = {**DEFAULTS, **overrides, **({FLAG:chosen} if chosen else {})}
            order = [*DEFAULTS, "--max-total-file-bytes", FLAG, "--max-total-image-pixels", "--power-of-two",
                     "--lowercase-paths", "--max-assets", "--require-format"]
            expected = [(k, values[k]) for k in order if k in values] if chosen or overrides else None
            dst = base / f"format-budget-{i}.html"
            dst.write_bytes(html)
            url = dst.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850}, color_scheme=appearance,
                                            device_scale_factor=1, has_touch=width == 320)
                    requests, errors = [], []
                    page.on("request", lambda request: requests.append(request.url))
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(url)
                    assert_palette(page, appearance)
                    low, count = assert_settings(page, expected, report)
                    if low is not None: contrast = min(contrast, low)
                    rows += count
                    check_summary(page, report, chosen)
                    hint = " ".join(page.locator("#policy-settings-hint").all_text_contents())
                    assert ("The selected-format file-byte finding also requires a completed scan." in hint) == (chosen is not None and not report["complete"])
                    assert_detail_rows(page, report)
                    assert_totals(page, report)
                    n, _ = assert_folder_rows(page, report)
                    folder_rows += n
                    assert_breakdown(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_details_visible(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, expected, report)
                    check_summary(page, report, chosen)
                    assert_details_visible(page, report)
                    assert_folder_rows(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(request == url for request in requests) and not errors
                    assert snapshot(tree) == before
                    views += 1
                    findings += len(observed)
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} states, {views} screen+print, {rows} settings rows, "
              f"{folder_rows} folder rows, {findings} rendered selected-format findings, {jumps} existing nav jumps, "
              f"{exact} exact old reports, min contrast {contrast:.3f}, no requests/writes")
        browser.close()


if __name__ == "__main__":
    main()
