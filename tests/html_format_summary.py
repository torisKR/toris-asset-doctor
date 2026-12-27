"""Actual offline format totals, checked against CLI JSON and file lengths.

After cargo build --release:
    python tests/html_format_summary.py --chromium-executable /path/to/chromium
Optional --pixels-baseline checks text/JSON/summary and exact prior HTML
with only the new encoded-pixel rows, CSS selector and hint removed.
The historical --baseline keeps the earlier pre-format-summary comparison.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_palette, keyboard_and_hover
from html_report import (
    JPEG_FIXTURES, assert_rankings, fixtures, format_label, png, put, run, snapshot,
)
from webp_contract import STATIC_BYTES


def cases(base, *, include_pixel_cases=True):
    existing = fixtures(base)
    selected = [
        c for c in existing
        if c[0] in ("rankings", "empty", "mixed-problems", "mixed-partial", "jpeg-capped")
        or c[0] == "missing" and "--jpeg" in c[1]
    ]
    jpeg_only = base / "jpeg-only"
    put(jpeg_only, "one.JPG", (JPEG_FIXTURES / "orientation-1.jpg").read_bytes())
    put(jpeg_only, "two.jpeg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    put(jpeg_only, "not-selected.txt", b"not an asset")
    broken = base / "broken-only"
    put(broken, "bad.png", b"malformed PNG")
    put(broken, "bad.jpeg", b"malformed JPEG")
    cutoff = base / "zero-observed"
    put(cutoff, "a.txt", b"unselected")
    put(cutoff, "b.txt", b"unselected")
    long = base / "format-long"
    for i in range(20):
        put(long, f"maps/map-{i:02d}.png", png(i + 1, 3))
    put(long, "photo.JPG", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    put(long, "broken.jpeg", b"not a JPEG")
    selected.extend([
        ("jpeg-only", [], 0, "COMPLETE · no PNG metadata records (exit 0)"),
        ("jpeg-only", ["--jpeg"], 0, "PASS · no findings (exit 0)"),
        ("broken-only", ["--jpeg", "--require-assets"], 1, "FINDINGS · review required (exit 1)"),
        ("zero-observed", ["--jpeg", "--max-entries", "1", "--require-assets"], 2,
         "INCOMPLETE · scan could not finish (exit 2)"),
        ("format-long", ["--jpeg", "--require-assets", "--max-edge-pixels", "1",
                         "--max-file-bytes", "1", "--max-image-pixels", "1"], 1,
         "FINDINGS · review required (exit 1)"),
        ("format-long", ["--jpeg", "--require-assets", "--max-edge-pixels", "1",
                         "--max-file-bytes", "1", "--max-image-pixels", "1",
                         "--dimension-multiple", "16x8"], 1,
         "FINDINGS · review required (exit 1)"),
        ("rankings", ["--jpeg", "--max-entries", "10", "--require-assets",
                      "--max-edge-pixels", "8", "--max-file-bytes", "64",
                      "--max-image-pixels", "64", "--dimension-multiple", "16x8"], 2,
         "INCOMPLETE · scan could not finish (exit 2)"),
    ])
    if include_pixel_cases:
        webp_only = base / "pixel-webp-only"
        put(webp_only, "atlas.webp", STATIC_BYTES["aligned.webp"])
        extreme = base / "pixel-extreme"
        for i in range(5):
            put(extreme, f"large-{i}.png", png(2_147_483_647, 2_147_483_647, header_only=True))
        put(extreme, "background.jpg", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
        put(extreme, "atlas.webp", STATIC_BYTES["aligned.webp"])
        put(extreme, "bad.webp", b"not an image")
        put(extreme, "z-child/deep/skip.png", png(7, 11))
        budget = ["--max-total-image-pixels", "18446744073709551615"]
        selected.extend([
            ("pixel-webp-only", [], 0, "COMPLETE · no PNG metadata records (exit 0)"),
            ("pixel-webp-only", ["--jpeg", "--webp"], 0, "PASS · no findings (exit 0)"),
            ("empty", ["--jpeg", "--webp"], 0, "COMPLETE · no PNG/JPEG/WebP metadata records (exit 0)"),
            ("pixel-extreme", ["--webp"], 1, "FINDINGS · review required (exit 1)"),
            ("pixel-extreme", ["--jpeg", "--webp", *budget], 1, "FINDINGS · review required (exit 1)"),
            ("pixel-extreme", ["--jpeg", "--webp", *budget, "--max-depth", "1"], 2,
             "INCOMPLETE · scan could not finish (exit 2)"),
            ("pixel-extreme", ["--jpeg", "--webp", *budget, "--power-of-two", "--min-assets", "7",
                               "--max-assets", "7"], 1, "FINDINGS · review required (exit 1)"),
            ("pixel-extreme", ["--jpeg", "--webp", *budget, "--max-depth", "1", "--power-of-two",
                               "--min-assets", "6", "--max-assets", "6"], 2,
             "INCOMPLETE · scan could not finish (exit 2)"),
        ])
    return selected


def text_result(binary, base, command, code, missing):
    # Invalid roots legitimately have a text-mode diagnostic on stderr.
    # Compare both channels and exit status rather than using the HTML/JSON
    # harness's strict no-stderr helper for this text-mode case.
    result = subprocess.run([str(binary), *command], cwd=base,
                            capture_output=True, timeout=30)
    assert result.returncode == code, (command, result)
    assert bool(result.stderr) == missing, result
    return result.stdout, result.stderr


def remove_summary(html):
    # This optional comparison is against the exact pre-feature executable,
    # not a reconstruction of unaffected HTML or a generalized parser.
    start = html.index(b".format-summary{")
    end = html.index(b".jump{", start)
    html = html[:start] + html[end:]
    start = html.index(b'<section class="format-summary"')
    end = html.index(b"</section>\n", start) + len(b"</section>\n")
    return html[:start] + html[end:]


def remove_pixels(html):
    # Exact inverse of the additive metric; retain previous card/section
    # markup, all existing CSS, original hint and scope/completeness text.
    css = b".format-count,.format-bytes,.format-pixels{"
    hint = " Encoded pixels sum width × height of those records, not decoded or GPU memory.".encode()
    assert html.count(css) == html.count(hint) == 1
    html = html.replace(css, b".format-count,.format-bytes{").replace(hint, b"")
    html, removed = re.subn(
        rb'<dd>Encoded pixels: <span class="number format-pixels">[0-9]+</span></dd>',
        b"", html)
    assert removed == html.count(b'<div class="format-card">')
    return html


def combined_settings(flags, report):
    if "--max-assets" not in flags:
        return None
    # The settings harness imports assert_totals from this module.
    # Import its shared constants only at call time.
    from html_policy_settings import DEFAULTS

    count = len(report["assets"])
    minimum = int(flags[flags.index("--min-assets") + 1])
    maximum = int(flags[flags.index("--max-assets") + 1])
    for code, expected in (
        ("ASSET_INVENTORY_SMALL", report["complete"] and count < minimum),
        ("ASSET_INVENTORY_LARGE", report["complete"] and count > maximum),
    ):
        issues = [i for i in report["issues"] if i["code"] == code]
        assert len(issues) == int(expected)
        assert all(not i["path"] and i["severity"] == "warning" for i in issues)
    expected_pot = sorted(
        (a["path"], a.get("format", "png").upper() + "_DIMENSION_NOT_POWER_OF_TWO")
        for a in report["assets"]
        if any(side & (side - 1) for side in (a["width"], a["height"]))
    )
    actual_pot = sorted((i["path"], i["code"]) for i in report["issues"]
                        if i["code"].endswith("_DIMENSION_NOT_POWER_OF_TWO"))
    assert actual_pot == expected_pot and expected_pot
    settings = dict(DEFAULTS)
    if "--max-depth" in flags:
        settings["--max-depth"] = flags[flags.index("--max-depth") + 1]
    settings["--max-total-image-pixels"] = flags[flags.index("--max-total-image-pixels") + 1]
    settings["--power-of-two"] = "Enabled"
    settings["--min-assets"] = str(minimum)
    settings["--max-assets"] = str(maximum)
    return list(settings.items())


def assert_totals(page, report):
    region = page.get_by_role("region", name="Observed metadata by format")
    expect(region).to_have_count(1)
    expect(region).to_be_visible()
    assert region.locator("h2").text_content() == "Observed metadata by format"
    scope_note = region.locator(".format-hint")
    hint = scope_note.text_content()
    assert region.get_attribute("aria-describedby") == scope_note.get_attribute("id")
    expect(region).to_have_accessible_description(" ".join(hint.split()))
    assert "successfully read headers" in hint
    assert "malformed or unread headers are excluded" in hint
    assert "reported file lengths" in hint
    assert "not physical disk use or decoded memory" in hint
    assert "Encoded pixels sum width × height of those records" in hint
    assert "not decoded or GPU memory" in hint
    assert ("Observed subset only" in hint) == (not report["complete"])
    # Independent aggregation over the actual CLI JSON with Python's
    # arbitrary-precision integers. PNG-only schema v1 omits format.
    formats = (report["selected_formats"] if report["schema_version"] == 4
               else ["png", "jpeg"] if report["schema_version"] == 3 else ["png"])
    records = report["assets"]
    cards = region.locator("dl.format-grid > div.format-card").all()
    assert len(cards) == len(formats)
    for card, kind in zip(cards, formats):
        subset = [a for a in records if a.get("format", "png") == kind]
        assert card.locator("dt").text_content() == format_label(kind)
        assert card.locator("dd").all_text_contents() == [
            f"Metadata records: {len(subset)}",
            f"File bytes: {sum(a['bytes'] for a in subset)}",
            f"Encoded pixels: {sum(a['width'] * a['height'] for a in subset)}",
        ]
        expect(card.locator(".format-count")).to_be_visible()
        expect(card.locator(".format-bytes")).to_be_visible()
        expect(card.locator(".format-pixels")).to_be_visible()
        assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert sum(int(c.locator(".format-count").text_content()) for c in cards) == len(records)
    assert sum(int(c.locator(".format-bytes").text_content()) for c in cards) == sum(
        a["bytes"] for a in records)
    pixels = sum(a["width"] * a["height"] for a in records)
    assert sum(int(c.locator(".format-pixels").text_content()) for c in cards) == pixels
    overall = page.locator(".observed-total-image-pixels")
    assert overall.count() <= 1
    if overall.count():
        expect(overall).to_have_text(str(pixels))
    # The useful data precedes the explanatory scope note on screen and
    # in the DOM, including narrow displays. The region's accessible
    # description still announces that note.
    note_bounds = scope_note.bounding_box()
    assert note_bounds
    for card in cards:
        bounds = card.bounding_box()
        assert bounds and note_bounds["y"] >= bounds["y"] + bounds["height"]
    for left, right in zip(cards, cards[1:]):
        first, second = left.bounding_box(), right.bounding_box()
        assert first and second
        if page.viewport_size["width"] == 320:
            assert second["y"] >= first["y"] + first["height"]
            assert abs(second["width"] - first["width"]) < 1
        else:
            assert abs(second["y"] - first["y"]) < 1
            assert second["x"] >= first["x"] + first["width"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # The addition has no tab stops or external links; focus order is
    # exercised with the existing native controls below.
    expect(region.locator("a, button, input, summary, [tabindex]")).to_have_count(0)
    ratios = page.evaluate(CONTRAST_JS,
                           ".format-summary h2, .format-hint, .format-card dt, "
                           ".format-card dd, .format-count, .format-bytes, .format-pixels")
    assert len(ratios) == 2 + 7 * len(cards), ratios
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return min(ratio for _, ratio in ratios)


def main():
    # The shared settings harness depends on this module's assertions.
    from html_policy_settings import assert_settings

    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--chromium-executable", type=Path)
    baseline_args = parser.add_mutually_exclusive_group()
    baseline_args.add_argument("--baseline", type=Path)
    baseline_args.add_argument("--pixels-baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    pixels_baseline = args.pixels_baseline.resolve() if args.pixels_baseline else None
    options = ({"executable_path": str(args.chromium_executable.resolve())}
               if args.chromium_executable else {})
    lowest = {"light": 100, "dark": 100, "print": 100}
    count = comparisons = 0
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        browser = pw.chromium.launch(**options)
        # Historical --baseline retains the exact earlier fixture scope.
        selected = cases(base, include_pixel_cases=not bool(baseline))
        for index, (name, flags, code, status) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw = run(binary, base, command + ["--json"], code)
            report = json.loads(raw)
            settings = combined_settings(flags, report)
            # Confirm the file-length semantics independently of the report
            # arithmetic. Only selected observed records count.
            for asset in report["assets"]:
                assert asset["bytes"] == (tree / asset["path"]).stat().st_size, asset
            if name == "jpeg-only":
                assert len(report["assets"]) == (2 if "--jpeg" in flags else 0)
            if name == "pixel-webp-only":
                expected = int("--webp" in flags)
                assert len(report["assets"]) == expected
                assert sum(a["width"] * a["height"] for a in report["assets"]) == expected * 512
            if name == "pixel-extreme":
                png_pixels = sum(a["width"] * a["height"] for a in report["assets"]
                                 if a.get("format", "png") == "png")
                expected = 5 * 2_147_483_647 ** 2 + (77 if report["complete"] else 0)
                assert png_pixels == expected and png_pixels > 2 ** 64 - 1
                aggregate = [i for i in report["issues"] if i["code"] == "ASSET_TOTAL_IMAGE_PIXELS_LARGE"]
                assert len(aggregate) == int(report["complete"] and "--max-total-image-pixels" in flags)
            if name == "broken-only":
                assert report["complete"] and not report["assets"]
                assert {i["code"] for i in report["issues"]} == {
                    "PNG_HEADER_INVALID", "JPEG_HEADER_INVALID", "ASSET_INVENTORY_EMPTY"}
            if name == "zero-observed":
                assert not report["complete"] and not report["assets"]
                assert not any(i["code"] == "ASSET_INVENTORY_EMPTY" for i in report["issues"])
            if name == "format-long":
                assert report["complete"] and len(report["assets"]) == 21
                assert len(report["issues"]) >= 60
            if "--dimension-multiple" in flags:
                # Independent alignment oracle: warnings never remove valid
                # observed headers or their bytes from this format summary.
                expected = sorted((a["path"], a["format"].upper() + "_DIMENSION_MISALIGNED")
                                  for a in report["assets"] if a["width"] % 16 or a["height"] % 8)
                actual = sorted((i["path"], i["code"]) for i in report["issues"]
                                if i["code"].endswith("_DIMENSION_MISALIGNED"))
                assert expected and actual == expected
                assert not any(i["code"] == "ASSET_INVENTORY_EMPTY" for i in report["issues"])
                assert any(i["code"].endswith("_PIXEL_COUNT_LARGE") for i in report["issues"])
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            if baseline:
                assert raw == run(baseline, base, command + ["--json"], code)
                assert text_result(binary, base, command, code, name == "missing") == text_result(
                    baseline, base, command, code, name == "missing")
                assert remove_summary(html) == run(baseline, base, command + ["--html"], code)
                comparisons += 3
            if pixels_baseline:
                assert raw == run(pixels_baseline, base, command + ["--json"], code)
                for mode in ([], ["--summary"]):
                    assert text_result(binary, base, command + mode, code, name == "missing") == text_result(
                        pixels_baseline, base, command + mode, code, name == "missing")
                assert remove_pixels(html) == run(pixels_baseline, base, command + ["--html"], code)
                comparisons += 4
            output = base / f"formats-{index}.html"
            output.write_bytes(html)
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850},
                                            color_scheme=appearance, device_scale_factor=1)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    expect(page.locator("#scan-status")).to_have_text(status)
                    expect(page.locator("#inventory tbody tr")).to_have_count(len(report["assets"]))
                    assert_palette(page, appearance)
                    lowest[appearance] = min(lowest[appearance], assert_totals(page, report))
                    if settings is not None:
                        assert_settings(page, settings, report)
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    assert_totals(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    lowest["print"] = min(lowest["print"], assert_totals(page, report))
                    if settings is not None:
                        assert_settings(page, settings, report)
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_totals(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests), requests
                    assert not errors, errors
                    assert snapshot(tree) == before, "source tree changed"
                    count += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} actual format states, "
              f"{count} pages (320/1280 × light/dark) + print, precise record counts/byte/pixel sums, "
              f"minimum text contrast light {lowest['light']:.2f}:1 dark {lowest['dark']:.2f}:1 "
              f"print {lowest['print']:.2f}:1, "
              f"keyboard/rank/print, no requests/writes; {comparisons} baseline comparisons")
        browser.close()


if __name__ == "__main__":
    main()
