"""Focused path-note regression in actual Chromium, without production assets.

After a release build and Playwright Chromium installation:
    python tests/html_path_note.py [PATH_TO_CLI] [--baseline OLD_CLI]
An installed alternative Chromium can be supplied with --chromium-executable.
"""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_report import display_path, png, put, run, snapshot


def fixtures(base):
    first = base / "first"
    second = base / "second"
    # Separate roots are portable even where visually identical native names
    # cannot coexist in the same filesystem directory.
    put(first, "he\u200bro.png", png(1, 1))
    put(second, "hero\u200b.png", png(1, 1))
    controls = base / "controls"
    for name in (
        "hero.png",
        "ordinary two words.png",
        "\u00a0nb\u00a0.png",
        "👩\u200d💻.png",
        "فارسی\u200cنام.png",
        "x\u0301.png",
        "✦\ufe0f.png",
        "b\ufeffom.png",
    ):
        put(controls, name, png(1, 1))
    findings = base / "findings"
    put(findings, "🦊\u200b\u200b.png", png(1, 1))
    put(findings, "fo\u200blder/bad\u200b.png", b"bad")
    put(findings, "folder/name\u200b-\u200b.png", png(1, 1))
    if os.name != "nt":
        put(findings, "  /tile.png", png(1, 1))
        put(findings, " folder / leading.png", png(1, 1))
        put(findings, "folder /tile.png", png(1, 1))
        put(findings, "trim.png ", png(1, 1))
    partial = base / "partial"
    put(partial, "a\u200b.png", png(1, 1))
    put(partial, "z-child/tile.png", png(1, 1))
    # Use the existing real synthetic JPEG fixture. The shared path helper
    # must behave the same in PNG-only and opted-in PNG/JPEG reports.
    jpeg = (Path(__file__).resolve().parent / "fixtures/jpeg/baseline-exif.jpg").read_bytes()
    mixed = base / "mixed"
    put(mixed, "photo\u200b.JPG", jpeg)
    put(mixed, "bad\u200b.jpeg", b"bad")
    put(mixed, "he\u200bro.png", png(1, 1))
    ordinary_mixed = base / "ordinary-mixed"
    put(ordinary_mixed, "photo.JPG", jpeg)
    put(ordinary_mixed, "two words.png", png(1, 1))
    # Ensure the same literal path/adjacent note is preserved when a record
    # appears in both rankings and the full inventory.
    ranked = base / "ranked"
    put(ranked, "he\u200bro.png", png(1, 1))
    for i in range(6):
        put(ranked, f"tile-{i:02}.png", png(1, 1))

    expected = {
        "he\u200bro.png": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 3",
        "hero\u200b.png": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 5",
        "🦊\u200b\u200b.png": "component 1: 2 zero-width spaces (U+200B) at 1-based scalar positions 2–3",
        "fo\u200blder/bad\u200b.png": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 3; component 2: 1 zero-width space (U+200B) at 1-based scalar position 4",
        "folder/name\u200b-\u200b.png": "component 2: 2 zero-width spaces (U+200B) at 1-based scalar positions 5, 7",
        "a\u200b.png": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 2",
        "photo\u200b.JPG": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 6",
        "bad\u200b.jpeg": "component 1: 1 zero-width space (U+200B) at 1-based scalar position 4",
        "  /tile.png": "component 1: entire component is 2 ASCII spaces (U+0020)",
        " folder / leading.png": "component 1: 1 leading ASCII space (U+0020), 1 trailing ASCII space (U+0020); component 2: 1 leading ASCII space (U+0020)",
        "folder /tile.png": "component 1: 1 trailing ASCII space (U+0020)",
        "trim.png ": "component 1: 1 trailing ASCII space (U+0020)",
    }
    cases = [
        ("first", [], 0),
        ("second", [], 0),
        ("controls", [], 0),
        ("findings", [], 1),
        ("partial", ["--max-entries", "2"], 2),
        ("missing", [], 2),
        ("mixed", [], 0),
        ("mixed", ["--jpeg"], 1),
        ("ordinary-mixed", ["--jpeg"], 0),
        ("ranked", [], 0),
    ]
    return cases, expected


def check_path(row, raw, expected):
    code = row.locator("code.path")
    visible = display_path(raw or "(scan root)")
    assert code.text_content() == visible
    note = code.locator("xpath=following-sibling::*[1][self::p and contains(concat(' ', normalize-space(@class), ' '), ' path-note ')]")
    label = expected.get(raw)
    assert note.count() == (1 if label is not None else 0), (raw, label)
    if label is not None:
        expect(note).to_be_visible()
        assert note.text_content() == f"Path note: {label}"
        assert note.evaluate("el => getComputedStyle(el).display") == "block"
        assert note.get_attribute("tabindex") is None
    # Select the literal code node *only*. Adjacent explanatory text must
    # never be in that selection, and wrapping must not drop edge spaces.
    selected = code.evaluate("""node => {
        const range = document.createRange();
        const selection = getSelection();
        range.selectNodeContents(node);
        selection.removeAllRanges();
        selection.addRange(range);
        const selected = selection.toString();
        selection.removeAllRanges();
        return selected;
    }""")
    assert selected == visible, (repr(raw), repr(selected), repr(visible))
    return int(label is not None)


def check_page(page, report, expected, url, code):
    expect(page.locator("#scan-status")).to_contain_text(f"(exit {code})")
    notes = 0
    for severity in ("error", "warning"):
        issues = [x for x in report["issues"] if x["severity"] == severity]
        rows = page.locator(f"#{severity}-findings .entry")
        expect(rows).to_have_count(len(issues))
        for row, item in zip(rows.all(), issues):
            notes += check_path(row, item["path"], expected)
            assert row.locator(".issue-code").text_content() == item["code"]
    assets = page.locator("#inventory tbody tr")
    expect(assets).to_have_count(len(report["assets"]))
    for row, item in zip(assets.all(), report["assets"]):
        notes += check_path(row, item["path"], expected)
        format_badge = row.locator(".badge.format")
        if report["schema_version"] == 3:
            assert format_badge.text_content() == item["format"].upper()
            assert row.locator(".dimensions").text_content() == f'{item["width"]} × {item["height"]} px'
            assert row.locator(".byte-size").text_content() == f'{item["bytes"]} bytes'
        else:
            expect(format_badge).to_have_count(0)
    rank_details = page.locator("#inventory .rank-details")
    if rank_details.count():
        # New ranking rows duplicate only presentation, not inventory entries.
        # Keep the exact raw-selection and adjacent-note checks for them too.
        rank_summary = rank_details.locator("summary")
        rank_summary.click()
        for title, key in (
            ("largest-files-title", lambda a: a["bytes"]),
            ("largest-areas-title", lambda a: a["width"] * a["height"]),
        ):
            ranked = sorted(report["assets"], key=lambda a: (-key(a), a["path"]))[:5]
            rows = rank_details.locator(f'section[aria-labelledby="{title}"] ol > li')
            expect(rows).to_have_count(len(ranked))
            for row, item in zip(rows.all(), ranked):
                notes += check_path(row, item["path"], expected)
        rank_summary.click()
    expect(page.locator(".path-note")).to_have_count(notes)
    expect(page.locator(".path-note [tabindex], .path-note[tabindex], script")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Existing natural tab order, no per-path focus stops.
    inventory = "PNG/JPEG inventory" if report["schema_version"] == 3 else "PNG inventory"
    targets = [page.get_by_role("link", name=label, exact=False)
               for label in ("Errors", "Warnings", inventory)]
    if report["issues"]:
        targets.append(page.get_by_role("link", name="Finding codes", exact=True))
    targets += [page.locator("#error-findings summary"), page.locator("#warning-findings summary")]
    if rank_details.count():
        targets += [rank_details.locator("summary")]
    if report["assets"]:
        targets += [page.locator("#inventory .inventory-details summary")]
    page.locator("body").click(position={"x": 1, "y": 1})
    for target in targets:
        page.keyboard.press("Tab")
        expect(target).to_be_focused()
    return notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    candidate = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    browser_options = ({"executable_path": str(args.chromium_executable.resolve())}
                       if args.chromium_executable else {})
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        cases, expected = fixtures(base)
        browser = pw.chromium.launch(**browser_options)
        total = 0
        for name, flags, code in cases:
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            text = run(candidate, base, command, code) if name != "missing" else None
            raw_json = run(candidate, base, command + ["--json"], code)
            report = json.loads(raw_json)
            html = run(candidate, base, command + ["--html"], code)
            if name == "mixed":
                if "--jpeg" in flags:
                    assert report["schema_version"] == 3
                    assert {x["format"] for x in report["assets"]} == {"png", "jpeg"}
                    assert any(x["code"] == "JPEG_HEADER_INVALID" for x in report["issues"])
                else:
                    assert report["schema_version"] == 1
                    assert [x["path"] for x in report["assets"]] == ["he\u200bro.png"]
            if name == "ordinary-mixed":
                assert report["schema_version"] == 3
                assert {x["format"] for x in report["assets"]} == {"png", "jpeg"}
                assert b'class="hint path-note"' not in html
            if baseline:
                if text is not None:
                    assert text == run(baseline, base, command, code)
                assert raw_json == run(baseline, base, command + ["--json"], code)
                # The renderer only inserts standalone explanatory paragraphs.
                stripped = re.sub(
                    rb'<p class="hint path-note"><strong>Path note:</strong> [^<]*</p>',
                    b"", html,
                )
                assert stripped == run(baseline, base, command + ["--html"], code)
            assert snapshot(tree) == before
            document = base / f"{name}-{len(flags)}.html"
            document.write_bytes(html)
            url = document.as_uri()
            for width in (320, 1280):
                page = browser.new_page(viewport={"width": width, "height": 850})
                requests = []
                errors = []
                page.on("request", lambda req: requests.append(req.url))
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(url)
                total += check_page(page, report, expected, url, code)
                assert all(req == url for req in requests) and not errors
                page.close()
        print(f"PASS: {len(cases)} path-note states × 320/1280, {total} adjacent labels, raw path selections, keyboard order, source unchanged; Chromium {browser.version}")
        browser.close()


if __name__ == "__main__":
    main()
