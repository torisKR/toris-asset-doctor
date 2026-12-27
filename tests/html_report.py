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


def assert_rankings(page, report):
    details = page.locator("#inventory .rank-details")
    assets = report["assets"]
    expect(details).to_have_count(int(len(assets) > 5))
    if len(assets) <= 5:
        expect(page.locator(".rank-context")).to_have_count(0)
        return
    expect(details.locator("summary")).to_have_text("Largest metadata records (top 5 per metric)")
    hint = details.locator(".rank-hint").text_content()
    assert "Ties use relative path order" in hint
    assert "not decoded memory" in hint
    assert ("Observed subset only" in hint) == (not report["complete"])
    def encoded_dimensions(a):
        pixels = a["width"] * a["height"]
        unit = "pixel" if pixels == 1 else "pixels"
        return f'{a["width"]} × {a["height"]} px ({pixels} {unit})'

    for title, sort_key, label, context_label, context_value in (
        ("largest-files-title", lambda a: a["bytes"], lambda a: f'{a["bytes"]} bytes',
         "Encoded dimensions:", encoded_dimensions),
        ("largest-areas-title", lambda a: a["width"] * a["height"],
         lambda a: f'{a["width"] * a["height"]} pixels ({a["width"]} × {a["height"]} px)',
         "File size:", lambda a: f'{a["bytes"]} bytes'),
    ):
        # Independent full sort over the actual CLI JSON, rather than replaying
        # the renderer's bounded top-five insertion algorithm.
        expected = sorted(assets, key=lambda a: (-sort_key(a), a["path"]))[:5]
        rows = details.locator(f'section[aria-labelledby="{title}"] ol > li')
        expect(rows).to_have_count(5)
        for row, asset in zip(rows.all(), expected):
            assert row.locator(".path").text_content() == display_path(asset["path"])
            assert row.locator(".rank-value").text_content() == label(asset)
            context = row.locator(".rank-context")
            expect(context).to_have_count(1)
            assert context.text_content() == f"{context_label} {context_value(asset)}"
            assert context.locator(".number").text_content() == context_value(asset)
            if report["schema_version"] in (3, 4):
                assert row.locator(".badge.format").text_content() == format_label(asset["format"])
            else:
                expect(row.locator(".badge.format")).to_have_count(0)
            if "\u200b" in asset["path"]:
                expect(row.locator(".path-note")).to_have_count(1)
    assert details.locator("a, button, input, [tabindex]").count() == 0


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
        *(["#finding-code-title"] if report["issues"] else [])]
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
                *(["#report-title"] * sum(count >= 20 for count in counts)),
            ]
            # Combine the new ranking disclosure and original return action
            # in the same real long report. There are no focus stops in rank
            # rows; Tab moves straight to the full inventory's summary.
            assert_rankings(page, report)
            rank = page.locator("#inventory .rank-details")
            rank_summary = rank.locator("summary")
            assert not rank.evaluate("el => el.open")
            rank_summary.focus()
            page.keyboard.press("Space")
            assert rank.evaluate("el => el.open")
            expect(rank.locator(".rank-list > li").last).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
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


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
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
        browser.close()


if __name__ == "__main__":
    main()
