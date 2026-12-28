"""Regression of actual standalone CLI output in Chromium, not a mock report.

After cargo build --release and installing Playwright Chromium:
    python tests/html_report.py [PATH_TO_CLI] [--screenshots DIR]
An installed alternative Chromium can be supplied with --chromium-executable.
No network access or production artwork at test time.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

from playwright.sync_api import expect, sync_playwright

from jpeg_contract import FIXTURES as JPEG_FIXTURES, frame as jpeg_frame


def png(width, height, header_only=False):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    head = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",
            struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)))
    if header_only:
        return head
    raw = (b"\0" + b"\x20\x40\x60\xff" * width) * height
    return head + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def put(root, rel, payload):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): (
            p.stat().st_mtime_ns,
            p.stat().st_mode,
            p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None,
        ) for p in root.rglob("*")
    }


def run(binary, cwd, args, exit_code):
    result = subprocess.run([str(binary), *args], cwd=cwd, capture_output=True, timeout=30)
    assert result.returncode == exit_code, (args, result.returncode, result.stdout, result.stderr)
    assert not result.stderr, result.stderr
    return result.stdout


def fixtures(base):
    empty = base / "empty"
    empty.mkdir()
    clean = base / "clean"
    put(clean, "sprites/한글 hero.png", png(12, 8))
    put(clean, "ui/portrait.png", png(4, 2))
    # The scanner can inventory a BOM in an otherwise valid filename, but
    # the human-readable HTML must not hide that character.
    put(clean, "ui/b\ufeffom.png", png(2, 3))
    problems = base / "problems"
    put(problems, "assets/a.png", png(1, 1))
    put(problems, "not-an-image.png", b"not a PNG")
    hostile = "bad <svg onload=\"alert(1)\">&'.png" if os.name != "nt" else "bad & name.png"
    put(problems, hostile, png(4097, 1))
    # Header-only large dimensions: this is a metadata/header checker, not a decoder.
    long_name = "sprites/" + "very-long-sprite-name-" * 7 + "끝.png"
    put(problems, long_name, png(2147483647, 1234567890, header_only=True))
    if os.name != "nt":
        put(problems, "UI/Banner.png", png(2, 2))
        put(problems, "ui/banner.PNG", png(2, 2))
    partial = base / "partial"
    put(partial, "a-known.png", png(4097, 1))
    put(partial, "z-subfolder/b.png", png(2, 2))
    # Enumerate two root entries then hit the cap in the child directory,
    # leaving a real observed PNG and warning alongside the incomplete error.
    mixed = base / "mixed"
    put(mixed, "art/one.jpg", (JPEG_FIXTURES / "orientation-1.jpg").read_bytes())
    put(mixed, "art/six.JPEG", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    put(mixed, "tile.png", png(2, 3))
    put(mixed, "b\ufeffom.jpg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    mixed_problems = base / "mixed-problems"
    put(mixed_problems, "a.png", png(3, 4))
    jpeg_hostile = "bad <svg onload=\"alert(1)\">&'.jpg" if os.name != "nt" else "bad & name.jpg"
    put(mixed_problems, jpeg_hostile, b"\xff\xd8" + jpeg_frame(4097, 1))
    put(mixed_problems, "truncated.jpg", b"\xff\xd8")
    put(mixed_problems, "unsupported.JPG", b"\xff\xd8\xff\xf7")
    mixed_partial = base / "mixed-partial"
    put(mixed_partial, "a-known.jpg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    put(mixed_partial, "z-child/b.png", png(2, 2))
    jpeg_capped = base / "jpeg-capped"
    put(jpeg_capped, "a-known.png", png(1, 1))
    put(jpeg_capped, "capped.jpg", b"\xff\xd8" + b"\xff" * 4097 + jpeg_frame(1, 1))
    # Rankings use opposite byte/area orders and ties at the inclusion boundary.
    # These are metadata controls; the large headers are not decoded pictures.
    boundary = base / "rank-boundary"
    for i in range(5):
        put(boundary, f"small-{i}.png", png(1, 1))
    ranking = base / "rankings"
    entries = (
        ("a-low.png", 1, 1, 81),
        ("b-tie.png", 2, 3, 100),
        ("c-tie.png", 3, 2, 100),
        ("d-large-area.png", 2147483647, 2147483647, 33),
        ("e-" + "long-texture-" * 12 + "한글\u200b.png", 4, 4, 1000),
        ("f-second-area.png", 1000, 1000, 50),
        ("g-small.png", 3, 3, 33),
    )
    for name, w, h, size in reversed(entries):
        payload = png(w, h, header_only=True)
        put(ranking, name, payload + bytes(size - len(payload)))
    put(ranking, "h-photo.JPG", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    put(ranking, "i-invalid.png", b"bad")
    put(ranking, "z-child/otherwise.png", png(4, 5))
    return [
        ("rank-boundary", [], 0, "PASS · no findings (exit 0)"),
        ("rankings", [], 1, "FINDINGS · review required (exit 1)"),
        ("rankings", ["--jpeg"], 1, "FINDINGS · review required (exit 1)"),
        ("rankings", ["--jpeg", "--max-entries", "10"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("empty", [], 0, "COMPLETE · no PNG metadata records (exit 0)"),
        ("clean", [], 0, "PASS · no findings (exit 0)"),
        ("problems", [], 1, "FINDINGS · review required (exit 1)"),
        ("partial", ["--max-entries", "2"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("missing", [], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("empty", ["--jpeg"], 0, "COMPLETE · no PNG/JPEG metadata records (exit 0)"),
        ("mixed", ["--jpeg"], 0, "PASS · no findings (exit 0)"),
        ("mixed-problems", ["--jpeg"], 1, "FINDINGS · review required (exit 1)"),
        ("mixed-partial", ["--jpeg", "--max-entries", "2"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("missing", ["--jpeg"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("jpeg-capped", ["--jpeg"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
    ]


def display_path(path):
    return path.replace("\ufeff", r"\u{feff}")


def format_label(kind):
    return "WebP" if kind == "webp" else kind.upper()


def rank_hrefs(report):
    assets = report["assets"]
    if len(assets) <= 5:
        return []
    return [f"#inventory-row-{i + 1}" for key in (
        lambda a: a["bytes"], lambda a: a["width"] * a["height"],
    ) for i, _ in sorted(enumerate(assets), key=lambda pair: (-key(pair[1]), pair[1]["path"]))[:5]]


def rank_note_occurrences(report):
    # Independent full-rank order and exact documented note predicate.
    occurrences = []
    for occurrence, href in enumerate(rank_hrefs(report), 1):
        asset = report["assets"][int(href.rsplit("-", 1)[1]) - 1]
        if any(c.startswith(" ") or c.endswith(" ") or "\u200b" in c for c in asset["path"].split("/")):
            occurrences.append(occurrence)
    return occurrences


def assert_rankings(page, report):
    details = page.locator("#inventory .rank-details")
    assets = report["assets"]
    expect(details).to_have_count(int(len(assets) > 5))
    hrefs = rank_hrefs(report)
    # Only the exact union of ranked records may receive a generated ID and
    # negative tabindex; every other existing table row remains untouched.
    targets = set(hrefs)
    actual = page.locator("#inventory tbody tr").evaluate_all(
        "rows => rows.map(row => [row.getAttribute('id'), row.getAttribute('tabindex')])")
    assert actual == [[f"inventory-row-{i+1}", "-1"] if f"#inventory-row-{i+1}" in targets
                      else [None, None] for i in range(len(assets))]
    note_occurrences = rank_note_occurrences(report)
    expect(page.locator('p.path-note[id]')).to_have_count(len(note_occurrences))
    expect(page.locator('a.rank-link[id]')).to_have_count(len(note_occurrences))
    if len(assets) <= 5:
        expect(page.locator(".rank-context, .rank-link, .rank-jump-label")).to_have_count(0)
        return
    expect(details.locator("summary")).to_have_text("Largest metadata records (top 5 per metric)")
    hint = details.locator(".rank-hint").text_content()
    assert "Ties use relative path order" in hint
    assert "not decoded memory" in hint
    assert "Use View in inventory to jump to a ranked record's exact row." in hint
    assert ("Observed subset only" in hint) == (not report["complete"])
    def encoded_dimensions(a):
        pixels = a["width"] * a["height"]
        unit = "pixel" if pixels == 1 else "pixels"
        return f'{a["width"]} × {a["height"]} px ({pixels} {unit})'

    occurrence = 0
    for title, sort_key, label, context_label, context_value in (
        ("largest-files-title", lambda a: a["bytes"], lambda a: f'{a["bytes"]} bytes',
         "Encoded dimensions:", encoded_dimensions),
        ("largest-areas-title", lambda a: a["width"] * a["height"],
         lambda a: f'{a["width"] * a["height"]} pixels ({a["width"]} × {a["height"]} px)',
         "File size:", lambda a: f'{a["bytes"]} bytes'),
    ):
        # Independent full sort over the actual CLI JSON, rather than replaying
        # the renderer's bounded top-five insertion algorithm.
        expected = sorted(enumerate(assets), key=lambda pair: (-sort_key(pair[1]), pair[1]["path"]))[:5]
        rows = details.locator(f'section[aria-labelledby="{title}"] ol > li')
        expect(rows).to_have_count(5)
        for row, (index, asset) in zip(rows.all(), expected):
            occurrence += 1
            assert row.locator(".path").text_content() == display_path(asset["path"])
            link = row.locator("a.rank-link")
            expect(link).to_have_count(1)
            expect(link).to_have_attribute("href", f"#inventory-row-{index + 1}")
            assert link.locator("code.path").text_content() == display_path(asset["path"])
            assert link.locator(".rank-jump-label").text_content() == "View in inventory"
            expect(link.locator(".path-note")).to_have_count(0)
            note = row.locator("p.path-note")
            expect(note).to_have_count(int(occurrence in note_occurrences))
            assert link.get_attribute("aria-describedby") is None
            if occurrence in note_occurrences:
                link_id = f"rank-link-{occurrence}"
                note_id = f"rank-path-note-{occurrence}"
                expect(link).to_have_attribute("id", link_id)
                expect(link).to_have_attribute("aria-labelledby", f"{link_id} {note_id}")
                expect(note).to_have_attribute("id", note_id)
                expect(page.locator(f"#{link_id}")).to_have_count(1)
                expect(page.locator(f"#{note_id}")).to_have_count(1)
            else:
                assert link.get_attribute("id") is None and link.get_attribute("aria-labelledby") is None
            target = page.locator(f"#inventory-row-{index + 1}")
            expect(target).to_have_count(1)
            assert target.locator("code.path").text_content() == display_path(asset["path"])
            assert target.locator(".dimensions").text_content() == f'{asset["width"]} × {asset["height"]} px'
            assert target.locator(".byte-size").text_content() == f'{asset["bytes"]} bytes'
            assert row.locator(".rank-value").text_content() == label(asset)
            context = row.locator(".rank-context")
            expect(context).to_have_count(1)
            assert context.text_content() == f"{context_label} {context_value(asset)}"
            assert context.locator(".number").text_content() == context_value(asset)
            if report["schema_version"] in (3, 4):
                assert row.locator(".badge.format").text_content() == format_label(asset["format"])
            else:
                expect(row.locator(".badge.format")).to_have_count(0)
            expect(target.locator("p.path-note[id]")).to_have_count(0)
    assert [a.get_attribute("href") for a in details.locator("a").all()] == hrefs
    assert details.locator("button, input, [tabindex]").count() == 0


def assert_dom(page, report, status):
    mixed = report["schema_version"] == 3
    scope = "PNG/JPEG" if mixed else "PNG"
    expect(page.locator("#scan-status")).to_have_text(status)
    expect(page.locator("#inventory-title")).to_have_text(f"{scope} metadata inventory")
    assert f"LOCAL {scope} PREFLIGHT" in page.locator(".eyebrow").text_content()
    if mixed:
        assert "EXIF orientation is not applied" in page.locator("#inventory-hint").text_content()
        assert "no complete pixel decoding" in page.locator(".notes").text_content()
    errors = [x for x in report["issues"] if x["severity"] == "error"]
    warnings = [x for x in report["issues"] if x["severity"] == "warning"]
    assert page.locator(".metric dt").all_text_contents() == [
        "Directory entries checked", f"{scope} metadata records", "Errors", "Warnings"]
    assert page.locator(".metric dd").all_text_contents() == [
        str(report["entries_seen"]), str(len(report["assets"])), str(len(errors)), str(len(warnings))]
    for severity, issues in (("error", errors), ("warning", warnings)):
        group = page.locator(f"#{severity}-findings")
        expect(group.locator("summary")).to_have_text(
            f"{'Errors' if severity == 'error' else 'Warnings'} ({len(issues)})")
        rows = group.locator(".entry")
        expect(rows).to_have_count(len(issues))
        for row, item in zip(rows.all(), issues):
            assert row.locator(".badge").text_content() == severity
            assert row.locator(".issue-code").text_content() == item["code"]
            assert row.locator(".path").text_content() == display_path(item["path"] or "(scan root)")
            assert row.locator(".message").text_content() == item["message"]
    assert_rankings(page, report)
    rows = page.locator("#inventory table tbody tr")
    expect(rows).to_have_count(len(report["assets"]))
    if report["assets"]:
        assert page.locator("#inventory th").all_text_contents() == [
            "Format / relative path" if mixed else "Relative path",
            "Encoded width × height / bytes" if mixed else "Width × height / bytes"]
        for row, item in zip(rows.all(), report["assets"]):
            assert row.locator(".path").text_content() == display_path(item["path"])
            if mixed:
                assert row.locator(".badge.format").text_content() == item["format"].upper()
            else:
                assert row.locator(".badge.format").count() == 0
            assert row.locator(".dimensions").text_content() == f'{item["width"]} × {item["height"]} px'
            assert row.locator(".byte-size").text_content() == f'{item["bytes"]} bytes'
    else:
        expect(page.locator("#inventory .empty-note")).to_have_text(f"No {scope} metadata records in this report.")
    if not report["complete"]:
        assert "Observed subset only" in page.locator("#inventory-hint").text_content()
        assert "observed subset" in page.locator(".scope").text_content()
    # All dynamic values must have remained text, even the hostile filename.
    expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
    assert page.locator("style").count() == 1
    assert [a.get_attribute("href") for a in page.locator("a[href]").all()] == [
        "#error-findings", "#warning-findings", "#inventory",
        *(["#finding-code-title"] if report["issues"] else []), *rank_hrefs(report)]
    assert page.locator('meta[name="referrer"]').get_attribute("content") == "no-referrer"
    assert "\ufeff" not in page.locator("main").text_content()
    assert page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content") == (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal page overflow"


def keyboard_check(page, page_url, has_assets, mixed):
    first = page.get_by_role("link", name="Errors", exact=False)
    page.keyboard.press("Tab")
    expect(first).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(page_url + "#error-findings")
    summary = page.locator("#error-findings summary")
    summary.focus()
    expect(summary).to_be_focused()
    page.keyboard.press("Space")
    assert not page.locator("#error-findings").evaluate("node => node.open")
    expect(summary).to_be_focused()
    page.keyboard.press("Enter")
    assert page.locator("#error-findings").evaluate("node => node.open")
    inventory = page.get_by_role("link", name="PNG/JPEG inventory" if mixed else "PNG inventory", exact=False)
    inventory.focus()
    expect(inventory).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(page_url + "#inventory")
    if has_assets:
        inventory_detail = page.locator("#inventory .inventory-details")
        inventory_summary = inventory_detail.locator("summary")
        rank_detail = page.locator("#inventory .rank-details")
        if rank_detail.count():
            rank_summary = rank_detail.locator("summary")
            assert not rank_detail.evaluate("node => node.open")
            rank_summary.focus()
            page.keyboard.press("Space")
            assert rank_detail.evaluate("node => node.open")
            expect(rank_summary).to_be_focused()
            expect(rank_detail.locator(".rank-list > li").last).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            cols = rank_detail.locator(".rank-grid").evaluate(
                "node => getComputedStyle(node).gridTemplateColumns.split(' ').length")
            assert cols == (1 if page.viewport_size["width"] <= 640 else 2)
            for link in rank_detail.locator("a.rank-link").all():
                page.keyboard.press("Tab")
                expect(link).to_be_focused()
            page.keyboard.press("Tab")
            expect(inventory_summary).to_be_focused()
            rank_summary.focus()
            page.keyboard.press("Enter")
            assert not rank_detail.evaluate("node => node.open")
            expect(rank_detail.locator(".rank-list > li").last).to_be_hidden()
            # The same native disclosure works with a pointing device.
            rank_summary.click()
            assert rank_detail.evaluate("node => node.open")
            rank_summary.click()
            assert not rank_detail.evaluate("node => node.open")
        inventory_summary.focus()
        page.keyboard.press("Space")
        assert not inventory_detail.evaluate("node => node.open")
        expect(inventory_summary).to_be_focused()
        page.keyboard.press("Enter")
        assert inventory_detail.evaluate("node => node.open")


def long_navigation_fixtures(base):
    cases = []
    for count in (19, 20, 220):
        name = f"navigation-{count}"
        root = base / name
        for i in range(count):
            # Real scanner output: each oversized PNG is one warning and one
            # metadata record, and the capped JPEG is an incomplete error.
            put(root, f"assets/characters/unit-{i//12:02d}/textures/frame-{i:04d}.png",
                png(4097, 1, header_only=True))
            put(root, f"imports/photos/background-{i:04d}.jpg",
                b"\xff\xd8" + b"\xff" * 4097 + jpeg_frame(1, 1))
        cases.append((name, ["--jpeg"], 2, (count, count, count)))
    root = base / "navigation-clean"
    for i in range(20):
        put(root, f"ui/icons/icon-{i:02d}.png", png(2, 3))
    cases.append(("navigation-clean", [], 0, (0, 0, 20)))
    return cases


def summary_return_check(page, url):
    title = page.locator("#report-title")
    expect(page).to_have_url(url + "#report-title")
    expect(title).to_be_focused()
    bounds = title.bounding_box()
    assert bounds and bounds["y"] >= 6
    assert bounds["y"] + bounds["height"] <= page.viewport_size["height"]
    assert title.evaluate("el => getComputedStyle(el).outlineStyle") == "solid"
    assert title.evaluate("el => getComputedStyle(el).outlineWidth") == "3px"
    page.keyboard.press("Tab")
    expect(page.locator(".jump a").first).to_be_focused()


def check_long_navigation(browser, base, binary):
    activations = 0
    rank_returns = 0
    cases = long_navigation_fixtures(base)
    for name, flags, code, counts in cases:
        tree = base / name
        before = snapshot(tree)
        command = ["scan", name, *flags]
        report = json.loads(run(binary, base, command + ["--json"], code))
        html = run(binary, base, command + ["--html"], code)
        errors = [x for x in report["issues"] if x["severity"] == "error"]
        warnings = [x for x in report["issues"] if x["severity"] == "warning"]
        assert (len(errors), len(warnings), len(report["assets"])) == counts
        output = base / (name + ".html")
        output.write_bytes(html)
        url = output.as_uri()
        for width in (320, 1280):
            page = browser.new_page(viewport={"width": width, "height": 850},
                                    device_scale_factor=1, has_touch=width == 320)
            requests, page_errors = [], []
            page.on("request", lambda req: requests.append(req.url))
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.goto(url)
            expect(page.locator("#report-title")).to_have_attribute("tabindex", "-1")
            groups = [
                ("#error-findings", ".entry", errors),
                ("#warning-findings", ".entry", warnings),
                ("#inventory .inventory-details", "tbody tr", report["assets"]),
            ]
            assert [a.get_attribute("href") for a in page.locator("a[href]").all()] == [
                "#error-findings", "#warning-findings", "#inventory",
                *(["#finding-code-title"] if report["issues"] else []),
                *(["#report-title"] * sum(count >= 20 for count in counts[:2])),
                *rank_hrefs(report), *(["#report-title"] if counts[2] >= 20 else []),
            ]
            # Combine the new ranking disclosure and original return action
            # in the same real long report. The ten rank links are reached in
            # list order; Tab then reaches the full inventory's summary.
            assert_rankings(page, report)
            rank = page.locator("#inventory .rank-details")
            rank_summary = rank.locator("summary")
            assert not rank.evaluate("el => el.open")
            rank_summary.focus()
            page.keyboard.press("Space")
            assert rank.evaluate("el => el.open")
            expect(rank.locator(".rank-list > li").last).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            for link in rank.locator("a.rank-link").all():
                page.keyboard.press("Tab")
                expect(link).to_be_focused()
            page.keyboard.press("Tab")
            inventory_summary = page.locator("#inventory .inventory-details > summary")
            expect(inventory_summary).to_be_focused()
            if counts[2] >= 20:
                page.keyboard.press("Tab")
                inventory_return = page.locator("#inventory .inventory-details > .section-return > a")
                expect(inventory_return).to_be_focused()
                page.keyboard.press("Enter")
                summary_return_check(page, url)
                rank_returns += 1
            rank_summary.focus()
            page.keyboard.press("Space")
            assert not rank.evaluate("el => el.open")
            expect(rank_summary).to_be_focused()
            for selector, rows_selector, items in groups:
                detail = page.locator(selector)
                rows = detail.locator(rows_selector)
                expect(rows).to_have_count(len(items))
                if items:
                    for row, item in ((rows.first, items[0]), (rows.last, items[-1])):
                        path = row.locator("code.path")
                        expected = display_path(item["path"])
                        assert path.text_content() == expected
                        # A selection of the exact code text, with no link or
                        # hidden navigation text included.
                        selected = path.evaluate("""node => {
                            const selection = getSelection();
                            const range = document.createRange();
                            range.selectNodeContents(node);
                            selection.removeAllRanges();
                            selection.addRange(range);
                            const text = selection.toString();
                            selection.removeAllRanges();
                            return text;
                        }""")
                        assert selected == expected
                link = detail.locator(":scope > .section-return > a")
                expect(link).to_have_count(int(len(items) >= 20))
                if len(items) < 20:
                    continue
                expect(link).to_have_text("Back to report summary")
                expect(detail.locator(":scope > :last-child")).to_have_class("section-return")
                expect(link).to_have_attribute("href", "#report-title")
                # Real keyboard navigation: from the native summary through
                # the sole end-of-section action to the focusable title.
                page.goto(url)
                summary = detail.locator(":scope > summary")
                summary.focus()
                page.keyboard.press("Tab")
                expect(link).to_be_focused()
                page.keyboard.press("Enter")
                summary_return_check(page, url)
                activations += 1
                # Real touch/click from the final record without relying on
                # Playwright to scroll a remote control into view.
                page.goto(url)
                rows.last.evaluate("el => el.scrollIntoView({block:'center'})")
                bounds = link.bounding_box()
                assert bounds and bounds["height"] >= 44
                assert 0 <= bounds["y"] and bounds["y"] + bounds["height"] <= 850
                x, y = bounds["x"] + bounds["width"]/2, bounds["y"] + bounds["height"]/2
                if width == 320:
                    page.touchscreen.tap(x, y)
                else:
                    page.mouse.click(x, y)
                summary_return_check(page, url)
                activations += 1
                # No sticky overlay or changed disclosure semantics. A
                # closed group hides its final action with the rest of it.
                summary.focus()
                page.keyboard.press("Space")
                assert not detail.evaluate("el => el.open")
                expect(summary).to_be_focused()
                expect(link).to_be_hidden()
                page.keyboard.press("Space")
                assert detail.evaluate("el => el.open")
                expect(link).to_be_visible()
            title = page.locator("#report-title")
            title.focus()
            expect(title).to_be_focused()
            page.emulate_media(media="print")
            assert title.evaluate("el => getComputedStyle(el).outlineStyle") == "none"
            for link in page.locator(".section-return a").all():
                expect(link).to_be_hidden()
            for selector, rows_selector, items in groups:
                if items:
                    expect(page.locator(selector).locator(rows_selector).last).to_be_visible()
            page.emulate_media(media="screen")
            assert title.evaluate("el => getComputedStyle(el).outlineStyle") == "solid"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
            assert all(req == url for req in requests), requests
            assert not page_errors, page_errors
            assert snapshot(tree) == before, "source tree was changed"
            page.close()
    assert activations == 28
    assert rank_returns == 6
    print(f"PASS: {len(cases)} long-navigation states × 320/1280, {activations} native returns "
          f"(keyboard + touch/click), {rank_returns} ranking-to-inventory returns, "
          "threshold, focus, print, raw paths, no requests or changes")


# Compatibility oracle: remove exactly the added presentation, never a whole
# ranked item or table row. Reports with at most five rows need no inversion.
RANK_LINK_STYLE = b'''.rank-link{display:block;min-height:44px;padding:4px 0;color:var(--teal);overflow-wrap:anywhere;text-decoration:underline}
.rank-link .rank-jump-label{display:block;font-size:.87rem;font-weight:650}
tr[id^="inventory-row-"]{scroll-margin-top:12px}
tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline:3px solid #1f5bbb;outline-offset:-3px}
@media screen and (prefers-color-scheme:dark){tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline-color:#8fbeff}}
@media print{.rank-link{color:var(--ink);text-decoration:none;padding:0;min-height:0}.rank-link:focus-visible,tr[id^="inventory-row-"]:focus,tr[id^="inventory-row-"]:target{outline:none}.rank-link .rank-jump-label,.rank-jump-instruction{display:none}}
'''


def strip_rank_note_labels(html, report):
    # Remove only the bounded new attributes, preserving every visible byte
    # of the original link, note, row and report. Each occurrence is unique.
    for occurrence in rank_note_occurrences(report):
        link_id = f"rank-link-{occurrence}"
        note_id = f"rank-path-note-{occurrence}"
        attrs = f' id="{link_id}" aria-labelledby="{link_id} {note_id}"'.encode()
        note = f'<p class="hint path-note" id="{note_id}">'.encode()
        assert html.count(attrs) == 1 and html.count(note) == 1
        html = html.replace(attrs, b"", 1).replace(note, b'<p class="hint path-note">', 1)
    assert b'aria-labelledby="rank-link-' not in html and b'<p class="hint path-note" id="rank-path-note-' not in html
    return html


def strip_rank_navigation(html, report):
    html = strip_rank_note_labels(html, report)
    hrefs = rank_hrefs(report)
    if not hrefs:
        assert b'href="#inventory-row-' not in html and b'<tr id="inventory-row-' not in html
        assert RANK_LINK_STYLE not in html
        return html
    hint = b'<span class="rank-jump-instruction"> Use View in inventory to jump to a ranked record\'s exact row.</span>'
    for added in (RANK_LINK_STYLE, hint):
        assert html.count(added) == 1
        html = html.replace(added, b"", 1)
    html, links = re.subn(
        rb'<a class="rank-link" href="#inventory-row-[1-9][0-9]*">'
        rb'(<code class="path" dir="ltr">[^<]*</code>)'
        rb'<span class="rank-jump-label">View in inventory</span></a>', rb'\1', html)
    html, targets = re.subn(rb'<tr id="inventory-row-[1-9][0-9]*" tabindex="-1">', b'<tr>', html)
    assert links == len(hrefs) and targets == len(set(hrefs))
    return html


def compare_rank_baseline(binary, baseline, base, command, code, report, html):
    if baseline is None:
        return
    assert strip_rank_navigation(html, report) == run(baseline, base, command + ["--html"], code)
    # Missing-root text can legitimately include a diagnostic on stderr.
    # Compare all three observable results without suppressing that diagnostic.
    for mode in ([], ["--json"], ["--summary"], ["--dimensions"]):
        prior = subprocess.run([str(baseline), *command, *mode], cwd=base, capture_output=True, timeout=30)
        current = subprocess.run([str(binary), *command, *mode], cwd=base, capture_output=True, timeout=30)
        assert current.returncode == prior.returncode == code
        assert current.stdout == prior.stdout and current.stderr == prior.stderr


def rank_navigation_fixtures(base):
    # Six records: duplicate targets across metrics and a very long path that
    # must wrap at 320px. Twelve: two disjoint lists plus two unranked rows.
    for count in (6, 12):
        name = f"rank-nav-{count}"
        for index in range(count):
            if count == 6:
                path = "z-" + "long-sprite-" * 14 + "한글\u200b & hero.png" if index == 5 else f"a-{index}.png"
                w, h = (2048, 2048) if index == 0 else (index + 2, index + 2)
                size = 6000 if index == 5 else 33
            else:
                path = f"tile-{index:02}.png"
                w, h = (100 + index, 100 + index) if 5 <= index < 10 else (1, 1)
                size = 1000 + index if index < 5 else 33
            data = png(w, h, header_only=True)
            put(base / name, path, data + bytes(size - len(data)))
    # A real mixed PNG/JPEG/static-WebP path-ordered catalog, with first and
    # last ranked targets far apart. The original scan policies remain active.
    mixed = base / "rank-nav-mixed"
    for i in range(216):
        path = f"assets/tile-{i:04}.png"
        if i == 0:
            path = "a/ encoded-area.png"
        elif i == 215:
            path = "z/" + "long-sprite-" * 13 + "한글\u200b & hero.png"
        w, h = (2147483647, 2147483647) if i == 0 else (i % 31 + 1, i % 29 + 1)
        data = png(w, h, header_only=True)
        put(mixed, path, data + bytes(22000 if i == 215 else 0))
    put(mixed, "photo-a.jpg", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    put(mixed, "photo-b.jpg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    webp = Path(__file__).parent / "fixtures/webp"
    put(mixed, "sprite-a.webp", (webp / "aligned.webp").read_bytes())
    put(mixed, "sprite-b.webp", (webp / "extended-metadata.webp").read_bytes())
    put(mixed, "not-a-record.png", b"bad")
    return [
        ("rank-nav-6", [], 0, 6),
        ("rank-nav-12", [], 0, 12),
        ("rank-nav-mixed", ["--jpeg", "--webp", "--power-of-two", "--min-assets", "1",
                            "--max-assets", "300", "--max-total-file-bytes", "1000000",
                            "--max-total-image-pixels", "18446744073709551615"], 1, 220),
        ("rankings", ["--jpeg", "--max-entries", "10"], 2, None),
    ]


def check_rank_navigation(browser, base, binary, baseline):
    # Use this lazily: the shared appearance suite itself imports html_report.
    from html_appearance import CONTRAST_JS, contrast_between
    views = activations = comparisons = 0
    minimum = {"light": 100.0, "dark": 100.0}
    cases = rank_navigation_fixtures(base)
    for number, (name, flags, code, count) in enumerate(cases):
        tree = base / name
        before = snapshot(tree)
        command = ["scan", name, *flags]
        report = json.loads(run(binary, base, command + ["--json"], code))
        html = run(binary, base, command + ["--html"], code)
        assets = report["assets"]
        if count is None:
            assert len(assets) > 5 and not report["complete"]
        else:
            assert len(assets) == count and report["complete"]
        if name == "rank-nav-12":
            assert len(set(rank_hrefs(report))) == 10
        if name == "rank-nav-6":
            assert len(set(rank_hrefs(report))) == 6
        compare_rank_baseline(binary, baseline, base, command, code, report, html)
        comparisons += int(baseline is not None)
        output = base / f"rank-nav-report-{number}.html"
        output.write_bytes(html)
        url = output.as_uri()
        for width in (320, 1280):
            for theme in ("light", "dark"):
                page = browser.new_page(viewport={"width": width, "height": 850},
                                        color_scheme=theme, has_touch=width == 320)
                requests, errors = [], []
                page.on("request", lambda req: requests.append(req.url))
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(url)
                assert_rankings(page, report)
                rank = page.locator(".rank-details")
                rsum = rank.locator("summary")
                inventory = page.locator(".inventory-details")
                isum = inventory.locator("summary")
                links = rank.locator("a.rank-link")
                assert not rank.evaluate("el => el.open")
                expect(links.first).to_be_hidden()
                # With rank closed, its links are absent from natural tab order.
                rsum.focus()
                page.keyboard.press("Tab")
                expect(isum).to_be_focused()
                page.keyboard.press("Space")
                assert not inventory.evaluate("el => el.open")
                rsum.focus()
                page.keyboard.press("Enter")
                assert rank.evaluate("el => el.open")
                ratios = page.evaluate(CONTRAST_JS, ".rank-link,.rank-link .path,.rank-jump-label")
                assert len(ratios) == 30 and min(v for _, v in ratios) >= 4.5, ratios
                minimum[theme] = min(minimum[theme], min(v for _, v in ratios))
                assert all(link.bounding_box()["height"] >= 44 for link in links.all())
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                for link in links.all():
                    page.keyboard.press("Tab")
                    expect(link).to_be_focused()
                page.keyboard.press("Tab")
                expect(isum).to_be_focused()

                def arrived(link):
                    target_id = link.get_attribute("href")
                    index = int(target_id.rsplit("-", 1)[1]) - 1
                    target = page.locator(target_id)
                    expect(page).to_have_url(url + target_id)
                    assert inventory.evaluate("el => el.open")
                    expect(target).to_be_focused()
                    expect(target).to_be_visible()
                    assert target.locator("code.path").text_content() == display_path(assets[index]["path"])
                    b = target.bounding_box()
                    assert b and -1 <= b["y"] < 850 and b["x"] >= -1 and b["x"] + b["width"] <= width + 1
                    outline = target.evaluate("el => [getComputedStyle(el).outlineStyle, getComputedStyle(el).outlineWidth, getComputedStyle(el).outlineColor, getComputedStyle(el.closest('.panel')).backgroundColor]")
                    assert outline[:2] == ["solid", "3px"] and contrast_between(*outline[2:]) >= 3
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    return target

                # Native keyboard navigation into a closed disclosure, with
                # exact row focus. Shift+Tab reaches the inventory summary.
                first = links.first
                for _ in range(2):
                    # Repeat the identical fragment after re-closing the inventory.
                    rsum.focus()
                    page.keyboard.press("Tab")
                    expect(first).to_be_focused()
                    page.keyboard.press("Enter")
                    arrived(first)
                    activations += 1
                    page.keyboard.press("Shift+Tab")
                    expect(isum).to_be_focused()
                    page.keyboard.press("Space")
                    assert not inventory.evaluate("el => el.open")
                other = links.nth(5)
                if width == 320:
                    other.tap()
                else:
                    other.click()
                target = arrived(other)
                activations += 1
                page.emulate_media(media="print", color_scheme="dark")
                expect(other.locator("code.path")).to_be_visible()
                expect(other.locator(".rank-jump-label")).to_be_hidden()
                expect(rank.locator(".rank-jump-instruction")).to_be_hidden()
                assert target.evaluate("el => getComputedStyle(el).outlineStyle") == "none"
                assert target.locator(".dimensions").is_visible() and target.locator(".byte-size").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.emulate_media(media="screen", color_scheme=theme)
                expect(target).to_be_focused()
                expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                assert requests == [url] and not errors, (requests, errors)
                page.close()
                views += 1
        assert snapshot(tree) == before and output.read_bytes() == html
    print(f"PASS: {views} actual rank-navigation screens + print, {activations} native fragments "
          f"(keyboard, repeated hash, touch/click); exact row focus, bounded targets; "
          f"text contrast light {minimum['light']:.2f}:1 dark {minimum['dark']:.2f}:1; "
          f"{comparisons} baseline comparisons, no requests/writes")


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--rank-navigation-baseline", type=Path,
                        help="Executable before rank links; check exact old HTML inversion and other reports")
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.rank_navigation_baseline.resolve() if args.rank_navigation_baseline else None
    browser_options = ({"executable_path": str(args.chromium_executable.resolve())}
                       if args.chromium_executable else {})
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        cases = fixtures(base)
        browser = pw.chromium.launch(**browser_options)
        for name, flags, code, status in cases:
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            json_bytes = run(binary, base, command + ["--json"], code)
            report = json.loads(json_bytes)
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            compare_rank_baseline(binary, baseline, base, command, code, report, html)
            assert str(base).encode() not in html
            assert b"alert(1)" not in html or b"&lt;svg onload=&quot;alert(1)&quot;" in html
            output = base / f"{name}.html"
            output.write_bytes(html)
            assert snapshot(tree) == before, "source tree was changed"
            for width in (320, 1280):
                page = browser.new_page(viewport={"width": width, "height": 850}, device_scale_factor=1)
                requests, errors, dialogs = [], [], []
                page.on("request", lambda request: requests.append(request.url))
                page.on("pageerror", lambda error: errors.append(str(error)))
                def on_dialog(dialog):
                    dialogs.append(dialog.message)
                    dialog.dismiss()
                page.on("dialog", on_dialog)
                url = output.as_uri()
                page.goto(url)
                assert_dom(page, report, status)
                if args.screenshots and name in ("problems", "mixed-problems"):
                    page.screenshot(path=args.screenshots / f"{name}-report-{width}.png")
                keyboard_check(page, url, bool(report["assets"]), report["schema_version"] == 3)
                assert_dom(page, report, status)
                if args.screenshots and name in ("problems", "mixed-problems"):
                    page.screenshot(path=args.screenshots / f"{name}-inventory-{width}.png")
                assert all(request == url for request in requests), requests
                assert not errors and not dialogs, (errors, dialogs)
                page.close()
        print(f"PASS: actual Chromium {browser.version} file:// HTML; {len(cases)} PNG/mixed states × 320/1280, JSON parity, keyboard, escaped names, no requests or changes")
        check_long_navigation(browser, base, binary)
        check_rank_navigation(browser, base, binary, baseline)
        browser.close()


if __name__ == "__main__":
    main()
