"""Actual offline format totals, checked against CLI JSON and file lengths.

After cargo build --release:
    python tests/html_format_summary.py --chromium-executable /path/to/chromium
Optional --baseline checks text/JSON byte parity and HTML with only the
additive format-summary styles and section removed.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_palette, keyboard_and_hover
from html_report import (
    JPEG_FIXTURES, assert_rankings, fixtures, format_label, png, put, run, snapshot,
)


def cases(base):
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
        ]
        expect(card.locator(".format-count")).to_be_visible()
        expect(card.locator(".format-bytes")).to_be_visible()
        assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert sum(int(c.locator(".format-count").text_content()) for c in cards) == len(records)
    assert sum(int(c.locator(".format-bytes").text_content()) for c in cards) == sum(
        a["bytes"] for a in records)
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
                           ".format-card dd, .format-count, .format-bytes")
    assert len(ratios) == 2 + 5 * len(cards), ratios
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return min(ratio for _, ratio in ratios)


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    options = ({"executable_path": str(args.chromium_executable.resolve())}
               if args.chromium_executable else {})
    lowest = {"light": 100, "dark": 100}
    count = comparisons = 0
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        browser = pw.chromium.launch(**options)
        selected = cases(base)
        for index, (name, flags, code, status) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw = run(binary, base, command + ["--json"], code)
            report = json.loads(raw)
            # Confirm the file-length semantics independently of the report
            # arithmetic. Only selected observed records count.
            for asset in report["assets"]:
                assert asset["bytes"] == (tree / asset["path"]).stat().st_size, asset
            if name == "jpeg-only":
                assert len(report["assets"]) == (2 if "--jpeg" in flags else 0)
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
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    assert_totals(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_totals(page, report)
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_totals(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests), requests
                    assert not errors, errors
                    assert snapshot(tree) == before, "source tree changed"
                    count += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} actual format states, "
              f"{count} pages (320/1280 × light/dark), precise record counts/byte sums, "
              f"minimum text contrast light {lowest['light']:.2f}:1 dark {lowest['dark']:.2f}:1, "
              f"keyboard/rank/print, no requests/writes; {comparisons} baseline comparisons")
        browser.close()


if __name__ == "__main__":
    main()
