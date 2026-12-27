"""Actual offline finding-code totals and unchanged detail rows in Chromium.

After cargo build --release:
    python tests/html_finding_codes.py --chromium-executable /path/to/chromium
Optional --baseline verifies text/JSON byte parity and HTML with the
additive finding-code summary and its navigation removed. Optional
--navigation-baseline checks the immediate pre-navigation CLI (including
minimum-edge support), removing only the new link, heading focus attribute
and associated CSS. The historical --baseline retains the original 12 cases.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import (
    CONTRAST_JS, assert_focus, assert_palette, computed_style, keyboard_and_hover,
)
from html_format_summary import assert_totals, text_result
from html_report import assert_rankings, display_path, fixtures, run, snapshot
from webp_contract import fixtures as webp_fixtures


def cases(base, *, include_min_edge=True):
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
    if include_min_edge:
        selected.extend([
            ("webp/one", ["--webp", "--min-edge-pixels", "16"], 0,
             "PASS · no findings (exit 0)"),
            ("webp/catalog", ["--webp", "--jpeg", "--min-edge-pixels", "16",
                              "--aspect-ratio", "16:9", "--max-total-file-bytes", "1",
                              "--require-assets"], 1,
             "FINDINGS · review required (exit 1)"),
            ("webp/partial", ["--webp", "--jpeg", "--max-entries", "2",
                              "--min-edge-pixels", "32", "--require-assets",
                              "--max-total-file-bytes", "1"], 2,
             "INCOMPLETE · scan could not finish (exit 2)"),
        ])
    assert len(selected) == (15 if include_min_edge else 12), selected
    return selected


def remove_navigation(html):
    # Exact inverse of the additive navigation change, including only
    # the heading-specific focus and print/scroll CSS. No general parsing
    # or removal of existing HTML, controls, or finding data.
    for new, previous, expected in (
        (b",#finding-code-title:focus{", b"{", 3),
        (b",#finding-code-title{scroll-margin-top:", b"{scroll-margin-top:", 1),
        (b",.jump .finding-code-jump{display:none}", b"{display:none}", 1),
    ):
        assert html.count(new) == expected, new
        html = html.replace(new, previous)
    link = b'<a class="finding-code-jump" href="#finding-code-title">Finding codes</a>'
    target = b'id="finding-code-title" tabindex="-1"'
    assert html.count(link) == html.count(target) <= 1
    return html.replace(link, b"").replace(target, b'id="finding-code-title"')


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
    # No sequential tab stops are introduced inside the summary. Only the
    # heading is a native fragment focus destination, not a tabbable control.
    expect(region.locator("a, button, input, summary")).to_have_count(0)
    expect(region.locator("[tabindex]")).to_have_count(1)
    expect(region.locator("#finding-code-title")).to_have_attribute("tabindex", "-1")
    ratios = page.evaluate(
        CONTRAST_JS,
        ".finding-code-summary h3, .finding-code-summary h4, "
        ".finding-code-row dt, .finding-code-row code, .finding-code-count, #finding-code-hint",
    )
    assert len(ratios) == 2 + len(blocks) + 3 * observed_codes, ratios
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return min(ratio for _, ratio in ratios), observed_codes


def assert_code_navigation(page, report, url, appearance):
    links = page.locator(".jump a")
    shortcut = page.get_by_role("link", name="Finding codes", exact=True)
    title = page.locator("#finding-code-title")
    observed = bool(report["issues"])
    assert [a.get_attribute("href") for a in links.all()] == [
        "#error-findings", "#warning-findings", "#inventory",
        *(["#finding-code-title"] if observed else []),
    ]
    expect(shortcut).to_have_count(int(observed))
    expect(title).to_have_count(int(observed))
    if not observed:
        return 0
    expect(shortcut).to_be_visible()
    expect(title).to_have_attribute("tabindex", "-1")
    assert shortcut.bounding_box()["height"] >= 44

    def arrived():
        expect(page).to_have_url(url + "#finding-code-title")
        assert_focus(title, appearance)
        box = title.bounding_box()
        assert box and box["y"] >= 0 and box["y"] + box["height"] <= page.viewport_size["height"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Start with the established first link; actual Tab navigation retains
    # the first three order, then reaches the new conditional fourth link.
    links.first.focus()
    for link in links.all()[1:]:
        page.keyboard.press("Tab")
        assert_focus(link, appearance)
    expect(shortcut).to_be_focused()
    page.keyboard.press("Enter")
    arrived()
    # The focus target is not in the sequential tab order. Native backward
    # navigation reaches the preceding source link; forward goes straight
    # to the existing error group summary (no intervening fake controls).
    page.keyboard.press("Shift+Tab")
    assert_focus(shortcut, appearance)
    page.keyboard.press("Enter")
    arrived()
    page.keyboard.press("Tab")
    assert_focus(page.locator("#error-findings summary"), appearance)

    # Real pointer/touch activation, not a hash assigned by test code.
    if page.viewport_size["width"] == 320:
        shortcut.tap()
    else:
        shortcut.click()
    arrived()
    return 3


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--chromium-executable", type=Path)
    baseline_options = parser.add_mutually_exclusive_group()
    baseline_options.add_argument("--baseline", type=Path)
    baseline_options.add_argument("--navigation-baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    reference = args.navigation_baseline or args.baseline
    baseline = reference.resolve() if reference else None
    options = ({"executable_path": str(args.chromium_executable.resolve())}
               if args.chromium_executable else {})
    lowest = {"light": 100.0, "dark": 100.0}
    views = comparisons = rendered_codes = jumps = 0
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        # The historical baseline predates minimum-edge support; retain
        # every original case there. Current CI and the immediate navigation
        # baseline also exercise all three new integrated policy contexts.
        selected = cases(base, include_min_edge=not bool(args.baseline))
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
                previous_html = remove_navigation(html)
                if args.baseline:
                    previous_html = remove_summary(previous_html)
                assert previous_html == run(baseline, base, command + ["--html"], code)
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
            if "--min-edge-pixels" in flags:
                limit = int(flags[flags.index("--min-edge-pixels") + 1])
                expected_small = sorted(
                    (a["path"], a["format"].upper() + "_DIMENSION_SMALL")
                    for a in report["assets"] if min(a["width"], a["height"]) < limit
                )
                actual_small = sorted(
                    (i["path"], i["code"]) for i in issues if i["code"].endswith("_DIMENSION_SMALL")
                )
                assert actual_small == expected_small
                if name == "webp/one":
                    assert not issues and not expected_small
                else:
                    assert expected_small
            output = base / f"finding-codes-{index}.html"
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
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_breakdown(page, report)
                    assert_details_visible(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_breakdown(page, report)
                    assert_details_visible(page, report)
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
                    assert_breakdown(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests) and not errors, (requests, errors)
                    assert snapshot(tree) == before, "source tree changed"
                    views += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} finding states, "
              f"{views} pages (320/1280 × light/dark), {rendered_codes} exact code rows, "
              f"minimum contrast light {lowest['light']:.2f}:1 dark {lowest['dark']:.2f}:1, "
              f"detail rows/keyboard/rank/print, {jumps} native code-summary jumps "
              f"(keyboard + pointer/touch), no requests/writes; {comparisons} baseline comparisons")
        browser.close()


if __name__ == "__main__":
    main()
