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
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_report import display_path, png, put, run, snapshot, strip_rank_note_labels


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

    # The pinned hosted browser gate uses Linux, where these distinct native
    # filenames can coexist. The portable pure Rust test covers the metadata
    # model independently of filesystem normalization on other hosts.
    if sys.platform.startswith("linux"):
        confusable = base / "ranked-confusable"
        for path in (" leading.png", "hero.png", "hero\u200b.png", "he\u200bro.png", "tile-a.png", "tile-b.png"):
            put(confusable, path, png(1, 1))

    expected = {
        " leading.png": "component 1: 1 leading ASCII space (U+0020)",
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
    if sys.platform.startswith("linux"):
        cases.append(("ranked-confusable", [], 1))
    return cases, expected


def check_path(row, raw, expected):
    code = row.locator("code.path")
    visible = display_path(raw or "(scan root)")
    assert code.text_content() == visible
    # A ranked path is inside the native fragment link; its explanatory
    # note is still immediately adjacent, outside the clickable content.
    link = code.locator("xpath=parent::a[@class='rank-link']")
    adjacent = link if link.count() else code
    note = adjacent.locator("xpath=following-sibling::*[1][self::p and contains(concat(' ', normalize-space(@class), ' '), ' path-note ')]")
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


def assert_rank_accessible_names(page, report, expected, url):
    # CDP reports the browser-computed accessibility-tree names. In practice
    # invisible characters and whitespace may not be announced; compare after
    # removing U+200B and normalizing whitespace, not by claiming it is spoken.
    normalize = lambda text: " ".join(text.replace("\u200b", "").split())
    ranked = [asset for key in (lambda a: a["bytes"], lambda a: a["width"] * a["height"])
              for asset in sorted(report["assets"], key=lambda a: (-key(a), a["path"]))[:5]]
    links = page.locator(".rank-details .rank-link")
    cdp = page.context.new_cdp_session(page)
    doc = cdp.send("DOM.getDocument")["root"]["nodeId"]
    nodes = cdp.send("DOM.querySelectorAll", {"nodeId": doc, "selector": ".rank-details .rank-link"})["nodeIds"]
    assert len(nodes) == len(ranked) == 10
    names, annotated = [], 0
    for occurrence, (node_id, asset, link) in enumerate(zip(nodes, ranked, links.all()), 1):
        node = cdp.send("Accessibility.getPartialAXTree", {"nodeId": node_id, "fetchRelatives": False})["nodes"][0]
        assert node["role"]["value"] == "link" and not node["ignored"]
        raw = asset["path"]
        wanted = display_path(raw) + " View in inventory"
        if raw in expected:
            wanted += " Path note: " + expected[raw]
            expect(link).to_have_attribute("id", f"rank-link-{occurrence}")
            expect(link).to_have_attribute("aria-labelledby", f"rank-link-{occurrence} rank-path-note-{occurrence}")
            expect(page.locator(f"#rank-path-note-{occurrence}")).to_have_text("Path note: " + expected[raw])
            expect(page.locator(f"#rank-path-note-{occurrence}")).to_be_visible()
            annotated += 1
        else:
            assert link.get_attribute("id") is None and link.get_attribute("aria-labelledby") is None
        name = normalize(node["name"]["value"])
        assert name == normalize(wanted), (repr(raw), name, wanted)
        assert not node.get("description", {}).get("value"), node
        names.append(name)
    cdp.detach()
    # Both lists intentionally repeat assets, but each annotated occurrence
    # refers only to its own visible note. The three confusable *paths* must
    # have distinct computed names even with U+200B removed.
    confusable = [i for i, asset in enumerate(ranked[:5]) if asset["path"].replace("\u200b", "") == "hero.png"]
    jumps = 0
    if len(confusable) == 3:
        assert len({names[i] for i in confusable}) == 3
        assert len({names[i + 5] for i in confusable}) == 3
        assert annotated == 6  # two zero-width and one ASCII-edge note per list
        inventory = page.locator(".inventory-details")
        summary = inventory.locator("summary")
        for index in confusable:
            summary.focus()
            if inventory.evaluate("el => el.open"):
                page.keyboard.press("Space")
            assert not inventory.evaluate("el => el.open")
            link = links.nth(index)
            link.focus()
            page.keyboard.press("Enter")
            href = link.get_attribute("href")
            expect(page).to_have_url(url + href)
            assert inventory.evaluate("el => el.open")
            row = page.locator(href)
            expect(row).to_be_focused()
            assert row.locator("code.path").text_content() == display_path(ranked[index]["path"])
            page.keyboard.press("Shift+Tab")
            expect(summary).to_be_focused()
            jumps += 1
        page.emulate_media(media="print")
        for link in links.all():
            expect(link.locator("code.path")).to_be_visible()
            expect(link.locator(".rank-jump-label")).to_be_hidden()
        for note in page.locator(".rank-details p.path-note").all():
            expect(note).to_be_visible()
        page.emulate_media(media="screen")
    return len(names), annotated, jumps


def check_page(page, report, expected, url, code):
    expect(page.locator("#scan-status")).to_contain_text(f"(exit {code})")
    notes = 0
    ax_names = annotated = jumps = 0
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
        ax_names, annotated, jumps = assert_rank_accessible_names(page, report, expected, url)
        rank_summary.click()
    expect(page.locator(".path-note")).to_have_count(notes)
    expect(page.locator(".path-note [tabindex], .path-note[tabindex], script")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Existing natural tab order while ranks are closed; targeted table rows add no tab stops.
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
    return notes, ax_names, annotated, jumps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--rank-note-baseline", type=Path,
                        help="Executable before rank note names; compare all prior report bytes")
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    candidate = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    rank_baseline = args.rank_note_baseline.resolve() if args.rank_note_baseline else None
    browser_options = ({"executable_path": str(args.chromium_executable.resolve())}
                       if args.chromium_executable else {})
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        cases, expected = fixtures(base)
        browser = pw.chromium.launch(**browser_options)
        total = ax_names = annotated = jumps = comparisons = 0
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
            if name == "ranked-confusable":
                assert len(report["assets"]) == 6
                assert {a["path"] for a in report["assets"]} >= {"hero.png", "he\u200bro.png", "hero\u200b.png", " leading.png"}
            if rank_baseline:
                assert strip_rank_note_labels(html, report) == run(rank_baseline, base, command + ["--html"], code)
                for mode in ([], ["--json"], ["--summary"], ["--dimensions"]):
                    old = subprocess.run([str(rank_baseline), *command, *mode], cwd=base, capture_output=True, timeout=30)
                    new = subprocess.run([str(candidate), *command, *mode], cwd=base, capture_output=True, timeout=30)
                    assert old.returncode == new.returncode == code
                    assert old.stdout == new.stdout and old.stderr == new.stderr
                comparisons += 1
            if baseline:
                if text is not None:
                    assert text == run(baseline, base, command, code)
                assert raw_json == run(baseline, base, command + ["--json"], code)
                # The renderer only inserts standalone explanatory paragraphs.
                stripped = re.sub(
                    rb'<p class="hint path-note"><strong>Path note:</strong> [^<]*</p>',
                    b"", strip_rank_note_labels(html, report),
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
                n, a, b, j = check_page(page, report, expected, url, code)
                total += n
                ax_names += a
                annotated += b
                jumps += j
                assert all(req == url for req in requests) and not errors
                page.close()
        if sys.platform.startswith("linux"):
            assert jumps == 6
        print(f"PASS: {len(cases)} path-note states × 320/1280, {total} adjacent labels, raw path selections, "
              f"{ax_names} computed accessible names ({annotated} annotated), {jumps} exact confusable rank jumps, "
              f"{comparisons} prior-rank comparisons, keyboard order, source unchanged; Chromium {browser.version}")
        browser.close()


if __name__ == "__main__":
    main()
