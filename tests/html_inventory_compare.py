"""Actual offline comparator HTML in the existing pinned Chromium harness.

After cargo build --release:
    python tests/html_inventory_compare.py --chromium-executable PATH
"""
import argparse
import json
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

import inventory_compare as contract
from html_appearance import CONTRAST_JS, contrast_between


LABELS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
GROUPS = ("added", "removed", "metadata_changed")
HEADINGS = ("added-title", "removed-title", "metadata-changed-title")


def fixtures(base):
    roots, maps = contract.fixtures(base)
    reports = base / "comparison reports"
    reports.mkdir()
    caller = base / "empty caller"
    caller.mkdir()
    cases = []
    pairs = []
    zeros = []
    for i, (flags, schema, formats) in enumerate(contract.SCOPES):
        before, after, zero = [reports / f"{i}-{label}.json" for label in ("before", "after", "zero")]
        contract.scan(roots[0], flags, before, 0)
        contract.scan(roots[1], flags, after, 1)
        contract.scan(caller, flags, zero, 0)
        pairs.append((before, after))
        zeros.append(zero)
        cases.append((f"scope-{i}", before, after, (schema, formats, maps)))
        cases.append((f"zero-{i}", zero, zero, None))
    cases += [("mixed-reverse", pairs[-1][1], pairs[-1][0], None),
              ("mixed-identical-metadata", pairs[-1][0], pairs[-1][0], None)]

    # Actual release scan of max encoded dimensions in tiny, header-only PNGs.
    big = base / "actual-wide"
    big.mkdir()
    for i in range(5):
        (big / f"tile-{i}.png").write_bytes(contract.max_png_header())
    wide = reports / "actual-wide.json"
    actual = contract.scan(big, [], wide, 1)
    assert actual["complete"] and len(actual["assets"]) == 5
    cases += [("wide-positive", zeros[0], wide, None), ("wide-negative", wide, zeros[0], None)]

    # Synthetic validated metadata controls only: no real files of these
    # sizes, no inference from the literal label about the record's format.
    peak = [{"path": f"opaque-{i}", "format": "png", "width": 1, "height": 1,
             "bytes": contract.U64_MAX} for i in range(5)]
    a = {"path": "same opaque label", "format": "png", "width": 1, "height": 1, "bytes": 33}
    b = dict(a, format="jpeg", bytes=15)
    synthetic_old, synthetic_new = reports / "synthetic-before.json", reports / "synthetic-after.json"
    contract.write_report(synthetic_old, contract.report(4, [a, *peak], ["png", "jpeg", "webp"]))
    contract.write_report(synthetic_new, contract.report(4, [b], ["png", "jpeg", "webp"]))
    cases.append(("synthetic-wide-bytes-format", synthetic_old, synthetic_new, None))

    # Browser harness is Linux; two distinct scan roots preserve path spelling
    # without requiring a filesystem to allow visually equivalent names in a
    # single directory. The native synthetic test separately covers all hosts.
    literal_before, literal_after = base / "literal before", base / "literal after"
    old_names = ["hero.png", " folder /tail.png", "b\ufeffom.png", "e\u0301.png", "meta <svg onload=\"x\"> & '.png"]
    new_names = ["he\u200bro.png", "hero\u200b.png", "é.png", "👩\u200d💻.png", "sprites/" + "long-name-" * 20 + "한글.png"]
    for root, names in ((literal_before, old_names), (literal_after, new_names)):
        for path in names:
            pair = root / path
            pair.parent.mkdir(parents=True, exist_ok=True)
            pair.write_bytes(contract.png(1, 1, (30, 60, 90, 255)))
    literal_old, literal_new = reports / "private literal-before $.json", reports / "private literal-after $.json"
    contract.scan(literal_before, [], literal_old, 1)
    contract.scan(literal_after, [], literal_new, 0)
    cases.append(("literal", literal_old, literal_new, None))

    # Exactly 1,000 distinct changed rows, with 330 removals, 340 additions
    # and 330 same-path metadata changes. Two native scanned directories.
    long_before, long_after = base / "long before", base / "long after"
    small = contract.png(1, 1, (30, 60, 90, 255))
    large = contract.png(2, 1, (30, 60, 90, 255))
    for root, group, count, data in ((long_before, "removed", 330, small),
                                    (long_after, "added", 340, small),
                                    (long_before, "changed", 330, small),
                                    (long_after, "changed", 330, large)):
        for i in range(count):
            path = root / group / f"tile-{i:04}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    long_old, long_new = reports / "long-before.json", reports / "long-after.json"
    contract.scan(long_before, [], long_old, 0)
    contract.scan(long_after, [], long_new, 0)
    cases.append(("long-1000", long_old, long_new, None))
    return caller, cases


def assert_dom(page, comparison, appearance):
    expect(page.locator("#comparison-title")).to_have_text("Inventory metadata comparison")
    assert page.locator("html").evaluate("el => getComputedStyle(el).colorScheme") == appearance
    keys = ("asset_count", "file_bytes", "encoded_pixels")
    assert page.locator(".metric-before").all_text_contents() == [str(comparison["before"][k]) for k in keys]
    assert page.locator(".metric-after").all_text_contents() == [str(comparison["after"][k]) for k in keys]
    assert page.locator(".metric-delta").all_text_contents() == [f"+{comparison['delta'][k]}" if comparison["delta"][k] > 0
                                                                else str(comparison["delta"][k]) for k in keys]
    assert page.locator(".count-card dd").all_text_contents() == [str(len(comparison[k])) for k in GROUPS] + [str(comparison["unchanged_count"])]
    assert page.locator("#selected-formats").text_content() == ", ".join(LABELS[x] for x in comparison["selected_formats"])
    assert page.locator("#source-schema").text_content() == str(comparison["source_schema_version"])
    gate = comparison.get("byte_growth_gate")
    gate_section = page.get_by_role("region", name="Net file-byte growth gate", exact=True)
    expect(gate_section).to_have_count(int(gate is not None))
    if gate is not None:
        expect(gate_section).to_be_visible()
        expected_delta = comparison["delta"]["file_bytes"]
        expect(gate_section.locator("#byte-growth-verdict")).to_have_text("Passed" if gate["passed"] else "Exceeded")
        expect(gate_section.locator("#byte-growth-limit")).to_have_text(str(gate["limit_bytes"]))
        expect(gate_section.locator("#byte-growth-delta")).to_have_text(f"+{expected_delta}" if expected_delta > 0 else str(expected_delta))
        assert gate["passed"] == (expected_delta <= gate["limit_bytes"])
        assert gate_section.locator("dt").all_text_contents() == ["Maximum permitted growth (bytes)", "Actual net change (bytes)"]
        assert gate_section.locator("dt,dd").evaluate_all("cells => cells.every(el => el.scrollWidth <= el.clientWidth + 1)")
        assert gate_section.bounding_box()["y"] < page.locator("#changes-title").bounding_box()["y"]
        expect(gate_section.locator("a,button,input,[tabindex]")).to_have_count(0)
    for heading, group in zip(HEADINGS, GROUPS):
        section = page.locator(f'section[aria-labelledby="{heading}"]')
        expect(section).to_have_count(1)
        table = section.get_by_role("table")
        rows = comparison[group]
        expect(table).to_have_count(int(bool(rows)))
        if not rows:
            expect(section.locator(".empty-note")).to_be_visible()
            continue
        expect(table).to_be_visible()
        name = section.locator("h2").text_content()
        expect(table).to_have_accessible_name(name)
        expect(table).to_have_accessible_description(section.locator(".hint").first.text_content())
        assert table.locator("tbody th[scope=row] .path").all_text_contents() == [r["path"].replace("\ufeff", r"\u{feff}") for r in rows]
        assert table.locator("tbody tr").count() == len(rows)
        records = rows if group != "metadata_changed" else [side for row in rows for side in (row["before"], row["after"])]
        assert table.locator("tbody .record-format").all_text_contents() == [LABELS[r["format"]] for r in records]
        assert table.locator("tbody .record-dimensions").all_text_contents() == [f"{r['width']} × {r['height']} px" for r in records]
        assert table.locator("tbody .record-bytes").all_text_contents() == [str(r["bytes"]) for r in records]
        if group == "metadata_changed":
            expected = []
            for row in rows:
                before, after = row["before"], row["after"]
                fields = [label for label, keys in (("format", ("format",)), ("encoded dimensions", ("width", "height")), ("file bytes", ("bytes",)))
                          if any(before[key] != after[key] for key in keys)]
                expected.append("Changed: " + ", ".join(fields))
            assert table.locator(".change-fields").all_text_contents() == expected
        assert table.locator("tbody tr").evaluate_all("rows => rows.every(r => r.getClientRects().length > 0)")
        assert table.locator("th,td").evaluate_all("cells => cells.every(el => el.scrollWidth <= el.clientWidth + 1)")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal overflow"
    assert page.locator("a[href]").evaluate_all("links => links.every(a => a.getAttribute('href').startsWith('#'))")
    expect(page.locator("script,img,svg,iframe,object,embed,link,form")).to_have_count(0)
    ids = page.locator("[id]").evaluate_all("nodes => nodes.map(el => el.id)")
    assert len(ids) == len(set(ids))
    ratios = page.evaluate(CONTRAST_JS, "h1,h2,h3,.eyebrow,.lead,.scope,.hint,.path-note,.notes p,.metric-values dt,.metric-values dd,#byte-growth-verdict,.count-card dt,.count-card dd,.record-values dt,.record-values dd,.path,.side-label,thead th,.empty-note,.jump a,.section-return a")
    assert ratios and all(v >= 4.5 for _, v in ratios), ratios
    return min(v for _, v in ratios)


def check_arrival(page, url, href):
    expect(page).to_have_url(url + href)
    target = page.locator(href)
    expect(target).to_be_focused()
    box = target.bounding_box()
    assert box and -1 <= box["y"] < page.viewport_size["height"]
    outline = target.evaluate("el => [getComputedStyle(el).outlineStyle,getComputedStyle(el).outlineWidth,getComputedStyle(el).outlineColor,getComputedStyle(el.closest('header,section')).backgroundColor]")
    assert outline[:2] == ["solid", "3px"] and contrast_between(*outline[2:]) >= 3


def keyboard_and_touch(page, url, comparison, width):
    nav = page.locator(".jump a")
    expect(nav).to_have_count(3)
    for link in nav.all():
        assert link.bounding_box()["height"] >= 44
        page.keyboard.press("Tab")
        expect(link).to_be_focused()
    page.keyboard.press("Enter")
    check_arrival(page, url, "#metadata-changed-title")
    jumps = 1
    if len(comparison["metadata_changed"]) >= 20:
        back = page.locator('section[aria-labelledby="metadata-changed-title"] .section-return a')
        expect(back).to_have_count(1)
        page.keyboard.press("Tab")
        expect(back).to_be_focused()
        page.keyboard.press("Enter")
        check_arrival(page, url, "#comparison-title")
        page.keyboard.press("Tab")
        expect(nav.first).to_be_focused()
        jumps += 1
    if width == 320:
        nav.first.tap()
    else:
        nav.first.click()
    check_arrival(page, url, "#added-title")
    return jumps + 1


def check_literal(page, comparison):
    paths = [row["path"] for group in GROUPS for row in comparison[group]]
    labels = page.locator("tbody th[scope=row]")
    expect(labels).to_have_count(len(paths))
    cdp = page.context.new_cdp_session(page)
    doc = cdp.send("DOM.getDocument")["root"]["nodeId"]
    nodes = cdp.send("DOM.querySelectorAll", {"nodeId": doc, "selector": "tbody th[scope=row]"})["nodeIds"]
    notes = 0
    for row, path, node_id in zip(labels.all(), paths, nodes):
        code = row.locator("code.path")
        text = path.replace("\ufeff", r"\u{feff}")
        assert code.text_content() == text
        selected = code.evaluate("""node => { const r=document.createRange();r.selectNodeContents(node);const s=getSelection();s.removeAllRanges();s.addRange(r);const t=s.toString();s.removeAllRanges();return t; }""")
        assert selected == text
        note = row.locator(".path-note")
        if note.count():
            expect(note).to_be_visible()
            n = cdp.send("Accessibility.getPartialAXTree", {"nodeId": node_id, "fetchRelatives": False})["nodes"][0]
            assert n["role"]["value"] == "rowheader" and not n["ignored"]
            normalize = lambda x: " ".join(x.replace("\u200b", "").split())
            assert normalize(note.text_content()) in normalize(n["name"]["value"]), n
            notes += 1
    cdp.detach()
    assert notes == 3
    return notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=contract.DOCTOR)
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    contract.DOCTOR = args.binary.resolve()
    browser_options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    views = jumps = notes = gate_views = 0
    minimum = {"light": 100.0, "dark": 100.0, "print": 100.0}
    with tempfile.TemporaryDirectory(prefix="inventory-comparison-html-") as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        caller, cases = fixtures(base)
        # Extend, never replace, the original HTML cases. Exercise both
        # equality and one-byte-over on real mixed-format reports; shrink,
        # empty/equal zero and exact widened metadata also reach the DOM.
        by_label = {label: (before, after) for label, before, after, _ in cases}
        def growing_pair(label):
            first, second = by_label[label]
            delta = contract.invoke(caller, first, second)[0]["delta"]["file_bytes"]
            assert delta != 0
            return (first, second, delta) if delta > 0 else (second, first, -delta)
        first, second, growth = growing_pair("scope-3")
        wide_first, wide_second, wide_growth = growing_pair("synthetic-wide-bytes-format")
        assert wide_growth > contract.U64_MAX
        zero_first, zero_second = by_label["zero-3"]
        cases = [(label, before, after, exact, None) for label, before, after, exact in cases]
        cases.extend([
            ("growth-equal", first, second, None, growth),
            ("growth-exceeded", first, second, None, growth - 1),
            ("growth-shrink", second, first, None, 0),
            ("growth-zero", zero_first, zero_second, None, 0),
            ("growth-wide-equal", wide_first, wide_second, None, wide_growth),
            ("growth-wide-exceeded", wide_first, wide_second, None, wide_growth - 1),
            ("growth-max-limit", wide_first, wide_second, None, 20000 * contract.U64_MAX),
        ])
        browser = pw.chromium.launch(**browser_options)
        for index, (label, before, after, exact, limit) in enumerate(cases):
            untouched = contract.snapshot(base)
            comparison, _ = contract.invoke(caller, before, after)
            if exact:
                contract.assert_real_comparison(comparison, *exact)
            if label == "long-1000":
                assert [len(comparison[k]) for k in GROUPS] == [340, 330, 330]
            if label.startswith("wide-"):
                assert abs(comparison["delta"]["encoded_pixels"]) > contract.U64_MAX
            if label == "synthetic-wide-bytes-format":
                assert abs(comparison["delta"]["file_bytes"]) > contract.U64_MAX
            if label.startswith("zero-"):
                assert len(comparison["selected_formats"]) >= 1 and not any(comparison[k] for k in GROUPS)
                assert all(v == 0 for v in comparison["delta"].values())
            if limit is not None:
                passed = comparison["delta"]["file_bytes"] <= limit
                expected = dict(comparison, byte_growth_gate={"limit_bytes": limit, "passed": passed})
                comparison, _ = contract.invoke(caller, before, after, 0 if passed else 1,
                                                ("--max-byte-growth", str(limit)))
                assert comparison == expected
                assert passed == ("exceeded" not in label)
            html = contract.invoke_html(caller, before, after, comparison)
            assert html == contract.invoke_html(caller, before, after, comparison, form="before")
            assert str(base).encode() not in html and before.name.encode() not in html and after.name.encode() not in html
            assert contract.snapshot(base) == untouched
            output = base / f"comparison-{index}.html"
            output.write_bytes(html)
            rendered_snapshot = contract.snapshot(base)
            url = output.as_uri()
            for width in (320, 1280):
                for theme in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850}, color_scheme=theme, has_touch=width == 320)
                    requests, errors, dialogs = [], [], []
                    page.on("request", lambda r: requests.append(r.url))
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
                    page.goto(url)
                    minimum[theme] = min(minimum[theme], assert_dom(page, comparison, theme))
                    if args.screenshots and label == "scope-3":
                        page.screenshot(path=args.screenshots / f"comparison-{width}-{theme}.png")
                    jumps += keyboard_and_touch(page, url, comparison, width)
                    if label == "literal":
                        notes += check_literal(page, comparison)
                    page.emulate_media(media="print", color_scheme="dark")
                    expect(page.locator(".jump")).to_be_hidden()
                    for link in page.locator(".section-return").all():
                        expect(link).to_be_hidden()
                    minimum["print"] = min(minimum["print"], assert_dom(page, comparison, "light"))
                    page.emulate_media(media="screen", color_scheme=theme)
                    assert_dom(page, comparison, theme)
                    assert requests == [url] and not errors and not dialogs, (requests, errors, dialogs)
                    page.close()
                    views += 1
                    gate_views += int(limit is not None)
            assert contract.snapshot(base) == rendered_snapshot and output.read_bytes() == html
        browser.close()
        print(f"PASS: {len(cases)} actual comparator states, {views} Chromium {browser.version} screens + light print ({gate_views} gated); {jumps} native keyboard/touch/click section jumps, {notes} literal accessible row-header notes, exact values and order, 1000 full rows, contrast {minimum}, no requests/writes")


if __name__ == "__main__":
    main()
