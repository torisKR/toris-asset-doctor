"""Actual offline finding-code totals and unchanged detail rows in Chromium.

After cargo build --release:
    python tests/html_finding_codes.py --chromium-executable /path/to/chromium
Optional --baseline verifies text/JSON byte parity and HTML with only this
additive summary section and CSS removed.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_palette, keyboard_and_hover
from html_format_summary import assert_totals, text_result
from html_report import assert_rankings, display_path, fixtures, run, snapshot
from webp_contract import fixtures as webp_fixtures


def cases(base):
    basic = base / "basic"
    basic.mkdir()
    selected = [
        ("basic/" + name, flags, code, status)
        for name, flags, code, status in fixtures(basic)
        if name in ("problems", "partial", "mixed-problems")
        or name in ("empty", "missing") and not flags
    ]
    webp = base / "webp"
    webp.mkdir()
    selected.extend(
        ("webp/" + name, flags, code, status)
        for name, flags, code, status in webp_fixtures(webp)
        if name in ("bad-only", "partial", "long")
        or name == "one" and "--jpeg" not in flags
        or name == "catalog" and "--dimension-multiple" in flags
        or name == "empty" and "--require-assets" in flags
    )
    assert len(selected) == 12, selected
    return selected


def remove_summary(html):
    start = html.index(b".finding-code-summary{")
    end = html.index(b".entry{", start)
    html = html[:start] + html[end:]
    marker = b'<section class="finding-code-summary"'
    if marker in html:
        start = html.index(marker)
        end = html.index(b"</section>\n", start) + len(b"</section>\n")
        html = html[:start] + html[end:]
    return html


def assert_detail_rows(page, report):
    for severity, label in (("error", "Errors"), ("warning", "Warnings")):
        issues = [i for i in report["issues"] if i["severity"] == severity]
        group = page.locator(f"#{severity}-findings")
        expect(group.locator("summary")).to_have_text(f"{label} ({len(issues)})")
        rows = group.locator(".entry")
        expect(rows).to_have_count(len(issues))
        for row, issue in zip(rows.all(), issues):
            assert row.locator(".badge").text_content() == severity
            assert row.locator(".issue-code").text_content() == issue["code"]
            assert row.locator(".path").text_content() == display_path(issue["path"] or "(scan root)")
            assert row.locator(".message").text_content() == issue["message"]


def assert_details_visible(page, report):
    # Full text/path order is checked on initial load and exact baseline
    # bytes. Re-check disclosure visibility after keyboard/print without
    # rescanning every text node in long finding lists.
    for severity in ("error", "warning"):
        expected = sum(i["severity"] == severity for i in report["issues"])
        rows = page.locator(f"#{severity}-findings .entry")
        expect(rows).to_have_count(expected)
        if expected:
            expect(rows.first).to_be_visible()
            expect(rows.last).to_be_visible()


def assert_breakdown(page, report):
    region = page.get_by_role("region", name="Observed findings by code")
    expect(region).to_have_count(int(bool(report["issues"])))
    if not report["issues"]:
        return None, 0
    expect(region).to_be_visible()
    note = region.locator("#finding-code-hint")
    hint = note.text_content()
    assert region.get_attribute("aria-describedby") == note.get_attribute("id")
    expect(region).to_have_accessible_description(" ".join(hint.split()))
    assert "finding records, not unique files" in hint
    assert "scan-root findings are included" in hint
    assert "higher counts come first; ties use code order" in hint
    assert ("Observed subset only" in hint) == (not report["complete"])

    # Independently count actual CLI JSON records, including duplicate paths
    # and root findings. Preserve separation by severity even for same code.
    expected = {}
    for severity in ("error", "warning"):
        counts = Counter(i["code"] for i in report["issues"] if i["severity"] == severity)
        if counts:
            expected[severity] = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    blocks = region.locator(".finding-code-block").all()
    assert len(blocks) == len(expected)
    observed_sum = observed_codes = 0
    for block, (severity, codes) in zip(blocks, expected.items()):
        label = "Errors" if severity == "error" else "Warnings"
        total = sum(count for _, count in codes)
        heading = f"{label} ({total})"
        expect(region.get_by_role("group", name=heading)).to_have_count(1)
        assert block.locator("h4").text_content() == heading
        rows = block.locator("dl.finding-code-list > .finding-code-row").all()
        assert len(rows) == len(codes)
        assert [(row.locator("dt code").text_content(), int(row.locator("dd").text_content()))
                for row in rows] == codes
        for row, (_, count) in zip(rows, codes):
            expect(row.locator("dt code")).to_be_visible()
            expect(row.locator("dd")).to_have_text(str(count))
            expect(row.locator("dd")).to_be_visible()
            assert row.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            observed_sum += count
            observed_codes += 1
        assert block.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert observed_sum == len(report["issues"])
    if len(blocks) == 2:
        first, second = (block.bounding_box() for block in blocks)
        assert first and second
        if page.viewport_size["width"] == 320:
            assert second["y"] >= first["y"] + first["height"]
        else:
            assert abs(first["y"] - second["y"]) < 1
            assert second["x"] >= first["x"] + first["width"]
    bounds = region.bounding_box()
    group = page.locator("#error-findings").bounding_box()
    assert bounds and group and bounds["y"] + bounds["height"] <= group["y"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(region.locator("a, button, input, summary, [tabindex]")).to_have_count(0)
    ratios = page.evaluate(
        CONTRAST_JS,
        ".finding-code-summary h3, .finding-code-summary h4, "
        ".finding-code-row dt, .finding-code-row code, .finding-code-count, #finding-code-hint",
    )
    assert len(ratios) == 2 + len(blocks) + 3 * observed_codes, ratios
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return min(ratio for _, ratio in ratios), observed_codes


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
    lowest = {"light": 100.0, "dark": 100.0}
    views = comparisons = rendered_codes = 0
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, code, status) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw = run(binary, base, command + ["--json"], code)
            report = json.loads(raw)
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            if baseline:
                assert raw == run(baseline, base, command + ["--json"], code)
                assert text_result(binary, base, command, code, not tree.exists()) == text_result(
                    baseline, base, command, code, not tree.exists())
                assert remove_summary(html) == run(baseline, base, command + ["--html"], code)
                comparisons += 3
            issues = report["issues"]
            if name == "webp/empty":
                assert [(i["code"], i["path"]) for i in issues] == [("ASSET_INVENTORY_EMPTY", "")]
            if name == "webp/catalog":
                assert sum(i["code"] == "ASSET_TOTAL_FILE_BYTES_LARGE" and i["path"] == ""
                           for i in issues) == 1
            if name == "webp/partial":
                assert not report["complete"]
                assert not any(i["code"] in ("ASSET_INVENTORY_EMPTY", "ASSET_TOTAL_FILE_BYTES_LARGE")
                               for i in issues)
            if name == "webp/long":
                assert len(issues) > len({i["path"] for i in issues})
                assert Counter(i["code"] for i in issues).most_common(1)[0][1] >= 22
            output = base / f"finding-codes-{index}.html"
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
                    assert_palette(page, appearance)
                    ratio, count = assert_breakdown(page, report)
                    if ratio is not None:
                        lowest[appearance] = min(lowest[appearance], ratio)
                    rendered_codes += count
                    assert_detail_rows(page, report)
                    assert_totals(page, report)
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    assert_breakdown(page, report)
                    assert_details_visible(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_breakdown(page, report)
                    assert_details_visible(page, report)
                    for link in page.locator(".section-return a").all():
                        expect(link).to_be_hidden()
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_breakdown(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests) and not errors, (requests, errors)
                    assert snapshot(tree) == before, "source tree changed"
                    views += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} finding states, "
              f"{views} pages (320/1280 × light/dark), {rendered_codes} exact code rows, "
              f"minimum contrast light {lowest['light']:.2f}:1 dark {lowest['dark']:.2f}:1, "
              f"detail rows/keyboard/rank/print, no requests/writes; {comparisons} baseline comparisons")
        browser.close()


if __name__ == "__main__":
    main()
