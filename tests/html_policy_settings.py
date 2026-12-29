"""Review the exact effective configured values in offline Chromium reports.

After cargo build --release:
    python tests/html_policy_settings.py --chromium-executable PATH
Optional --baseline compares exact previous text, JSON and HTML with only
the additive non-default settings panel removed. Entire default HTML must
remain byte-identical, including equivalent explicit defaults and formats.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_palette, keyboard_and_hover
from html_finding_codes import (
    assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible,
)
from html_format_summary import assert_totals, text_result
from html_report import assert_rankings, jpeg_frame, png, put, run, snapshot

DEFAULTS = {
    "--max-entries": "20000", "--max-depth": "32",
    "--max-edge-pixels": "4096", "--max-file-bytes": "8388608",
}
ORDER = [
    *DEFAULTS, "--min-edge-pixels", "--max-image-pixels",
    "--max-total-file-bytes", "--dimension-multiple", "--aspect-ratio",
    "--exact-dimensions", "--require-assets",
]


def effective(changed):
    values = {**DEFAULTS, **changed}
    return [(name, values[name]) for name in ORDER if name in values]


def flags_for(values):
    flags = []
    for name, value in values.items():
        flags.append(name)
        if name != "--require-assets":
            flags.append(value)
    return flags


def cases(base):
    clean = base / "clean"
    put(clean, "tile.png", png(32, 16))
    empty = base / "empty"
    empty.mkdir()
    mixed = base / "mixed"
    webp = Path(__file__).resolve().parent / "fixtures" / "webp" / "aligned.webp"
    assets = (
        ("tile.png", png(32, 16)),
        ("frame.jpg", b"\xff\xd8" + jpeg_frame(32, 16)),
        ("sheet.webp", webp.read_bytes()),
    )
    for name, payload in assets:
        put(mixed, name, payload)
    partial = base / "partial"
    put(partial, "a-known.png", png(32, 16))
    put(partial, "z-child/b.png", png(32, 16))
    max_bytes = str(max(len(payload) for _, payload in assets))
    total_bytes = str(sum(len(payload) for _, payload in assets))
    pass_settings = {
        "--max-entries": "3", "--max-depth": "1",
        "--max-edge-pixels": "32", "--max-file-bytes": max_bytes,
        "--min-edge-pixels": "16", "--max-image-pixels": "512",
        "--max-total-file-bytes": total_bytes, "--dimension-multiple": "16x8",
        "--aspect-ratio": "4:2", "--exact-dimensions": "32x16", "--require-assets": "Enabled",
    }
    fail_settings = {
        "--max-entries": "4", "--max-depth": "2",
        "--max-edge-pixels": "24", "--max-file-bytes": "1",
        "--min-edge-pixels": "17", "--max-image-pixels": "1",
        "--max-total-file-bytes": "1", "--dimension-multiple": "17x9",
        "--aspect-ratio": "1:1", "--exact-dimensions": "16x32", "--require-assets": "Enabled",
    }
    partial_settings = {
        "--max-entries": "2", "--min-edge-pixels": "32",
        "--exact-dimensions": "16x32", "--max-total-file-bytes": "1", "--require-assets": "Enabled",
    }
    missing_settings = {
        "--min-edge-pixels": "1", "--exact-dimensions": "16x16", "--require-assets": "Enabled",
    }
    extreme = {
        "--max-edge-pixels": "4294967295", "--max-file-bytes": "18446744073709551615",
        "--min-edge-pixels": "4294967295", "--max-image-pixels": "18446744073709551615",
        "--max-total-file-bytes": "18446744073709551615",
        "--dimension-multiple": "4294967295x4294967295",
        "--aspect-ratio": "4294967295:4294967294",
        "--exact-dimensions": "4294967295x4294967295",
    }
    return [
        ("default", "clean", [], 0, None),
        ("equivalent", "clean", ["--max-entries", "020000", "--max-depth", "032",
                                 "--max-edge-pixels", "04096", "--max-file-bytes", "08388608"], 0, None),
        ("format-only", "mixed", ["--jpeg", "--webp"], 0, None),
        ("empty-default", "empty", [], 0, None),
        ("all-pass", "mixed", ["--jpeg", "--webp", *flags_for(pass_settings)], 0,
         effective(pass_settings)),
        ("all-fail", "mixed", ["--jpeg", "--webp", *flags_for(fail_settings)], 1,
         effective(fail_settings)),
        ("partial", "partial", flags_for(partial_settings), 2, effective(partial_settings)),
        ("missing", "missing", ["--jpeg", "--webp", *flags_for(missing_settings)], 2,
         effective(missing_settings)),
        ("require-empty", "empty", ["--require-assets"], 1, effective({"--require-assets": "Enabled"})),
        ("traversal-only", "empty", ["--max-depth", "1"], 0, effective({"--max-depth": "1"})),
        ("extreme", "clean", flags_for(extreme), 1, effective(extreme)),
    ]


def remove_settings(html):
    marker = b'<section class="panel policy-settings"'
    assert html.count(marker) <= 1
    if marker not in html:
        return html
    start = html.index(marker)
    end = html.index(b"</section>\n", start) + len(b"</section>\n")
    return html[:start] + html[end:]


BYTE_FLAG = "--max-total-file-bytes"
BYTE_ID = "total-file-bytes-summary"
BYTE_NOTE = ("Sum of file lengths for each successfully inventoried selected path, "
             "not unique disk storage or installed size.")


def byte_summary_values(report, maximum):
    total = sum(asset["bytes"] for asset in report["assets"])
    if not report["complete"]:
        label = "subtotal"
        result = "Observed subset only — scan incomplete; no final total-budget result."
    elif total > maximum:
        label = "total"
        result = "Above the configured maximum for this rule."
    elif total == maximum:
        label = "total"
        result = "At the configured maximum (equality allowed for this rule)."
    else:
        label = "total"
        result = "Below the configured maximum for this rule."
    return total, label, result


def without_byte_summary(html, report, maximum):
    marker = f'id="{BYTE_ID}"'.encode()
    assert html.count(marker) == int(maximum is not None)
    if maximum is None:
        return html
    total, label, result = byte_summary_values(report, maximum)
    paragraph = (
        f'<p class="hint" id="{BYTE_ID}"><strong>Observed file-byte {label}:</strong> '
        f'<code class="number observed-total-file-bytes">{total}</code> bytes. '
        f'<strong>Configured maximum:</strong> '
        f'<code class="number configured-total-file-bytes">{maximum}</code> bytes. '
        f'{result} {BYTE_NOTE}</p>'
    ).encode()
    assert html.count(paragraph) == 1
    return html.replace(paragraph, b"", 1)


def assert_byte_summary(page, report, maximum):
    summary = page.locator(f".policy-settings #{BYTE_ID}")
    count = int(maximum is not None)
    expect(page.locator(f"#{BYTE_ID}")).to_have_count(count)
    expect(summary).to_have_count(count)
    if maximum is None:
        return
    total, label, result = byte_summary_values(report, maximum)
    expect(summary).to_be_visible()
    assert summary.locator("strong").all_text_contents() == [
        f"Observed file-byte {label}:", "Configured maximum:"]
    expect(summary.locator(".observed-total-file-bytes")).to_have_text(str(total))
    expect(summary.locator(".configured-total-file-bytes")).to_have_text(str(maximum))
    expect(summary).to_have_text(
        f"Observed file-byte {label}: {total} bytes. Configured maximum: {maximum} bytes. "
        f"{result} {BYTE_NOTE}"
    )
    expect(summary.locator("a, button, input, summary, [tabindex]")).to_have_count(0)
    assert summary.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def assert_settings(page, expected, report):
    panel = page.get_by_role("region", name="Configured scan settings")
    expect(panel).to_have_count(int(expected is not None))
    maximum = next((int(value) for name, value in (expected or []) if name == BYTE_FLAG), None)
    assert_byte_summary(page, report, maximum)
    if expected is None:
        return None, 0
    expect(panel).to_be_visible()
    table = panel.get_by_role("table", name="Configured scan settings")
    expect(table).to_be_visible()
    heading = panel.locator("h2")
    hint = panel.locator("#policy-settings-hint").text_content()
    expect(heading).to_have_text("Configured scan settings")
    assert "Effective option values" in hint
    assert "Unlisted optional rules are off" in hint
    assert "not decoded memory" in hint
    assert "Enabled flags take no value" in hint
    assert ("The scan was incomplete" in hint) == (not report["complete"])
    if not report["complete"]:
        assert "do not show that all checks ran" in hint
        assert "require a completed scan" in hint
    expect(table).to_have_accessible_description(" ".join(hint.split()))
    assert table.locator("thead th").all_text_contents() == ["Option", "Effective value"]
    rows = table.locator("tbody tr").all()
    assert len(rows) == len(expected)
    assert [(row.locator("th[scope=row] code").text_content(), row.locator("td code").text_content())
            for row in rows] == expected
    for row in rows:
        expect(row.locator("th[scope=row]")).to_be_visible()
        expect(row.locator("td")).to_be_visible()
        assert row.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    expect(panel.locator("a, button, input, summary, [tabindex]")).to_have_count(0)
    assert not panel.locator("script, img, svg, iframe, object, embed, link").count()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    ratios = page.evaluate(
        CONTRAST_JS, ".policy-settings h2, .policy-settings .hint, "
        ".policy-settings th, .policy-settings td, .policy-settings code",
    )
    # Each selected aggregate rule has one additional hint and two number
    # codes; keep exact coverage of every existing setting and all extra text.
    extra = 3 * sum(name in (BYTE_FLAG, "--max-total-image-pixels", "--max-format-total-file-bytes") for name, _ in expected)
    assert len(ratios) == 4 + 4 * len(rows) + extra, ratios
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return min(ratio for _, ratio in ratios), len(rows)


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
    views = comparisons = settings_rows = jumps = 0
    default_html = None
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (tag, name, flags, code, expected) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw = run(binary, base, command + ["--json"], code)
            report = json.loads(raw)
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            if tag == "default":
                default_html = html
            if tag == "equivalent":
                assert html == default_html
            if expected is None:
                assert b'<section class="panel policy-settings"' not in html
            else:
                panel = html.split(b'<section class="panel policy-settings"', 1)[1].split(b"</section>\n", 1)[0]
                assert str(base).encode() not in panel and str(tree).encode() not in panel
                assert name.encode() + b"/" not in panel
            if baseline:
                assert raw == run(baseline, base, command + ["--json"], code)
                assert text_result(binary, base, command, code, not tree.exists()) == text_result(
                    baseline, base, command, code, not tree.exists())
                previous_html = run(baseline, base, command + ["--html"], code)
                assert remove_settings(html) == previous_html
                if expected is None:
                    assert html == previous_html
                comparisons += 3
            if tag == "all-pass":
                assert report["complete"] and len(report["assets"]) == 3 and not report["issues"]
            if tag == "all-fail":
                assert report["complete"] and len(report["assets"]) == 3 and report["issues"]
            if tag in ("partial", "missing"):
                assert not report["complete"]
                assert not any(i["code"] in ("ASSET_INVENTORY_EMPTY", "ASSET_TOTAL_FILE_BYTES_LARGE")
                               for i in report["issues"])
            output = base / f"settings-{index}.html"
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
                    ratio, count = assert_settings(page, expected, report)
                    if ratio is not None:
                        lowest[appearance] = min(lowest[appearance], ratio)
                    settings_rows += count
                    assert_detail_rows(page, report)
                    assert_totals(page, report)
                    assert_rankings(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_breakdown(page, report)
                    assert_details_visible(page, report)
                    assert_settings(page, expected, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, expected, report)
                    assert_details_visible(page, report)
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_settings(page, expected, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests) and not errors, (requests, errors)
                    assert snapshot(tree) == before, "source tree changed"
                    views += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} policy states, {views} actual pages, "
              f"{settings_rows} exact typed setting rows, minimum contrast light {lowest['light']:.2f}:1 "
              f"dark {lowest['dark']:.2f}:1, detail/keyboard/rank/light print, {jumps} original nav jumps, "
              f"no requests/writes; "
              f"{comparisons} exact baseline comparisons")
        browser.close()


if __name__ == "__main__":
    main()
