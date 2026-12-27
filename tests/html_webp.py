"""Actual opt-in static WebP HTML reports in pinned real Chromium.
Run after cargo build --release: python tests/html_webp.py --chromium-executable PATH
Only checked-in original synthetic fixtures are used. No decoder dependency.
"""
import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect,sync_playwright
from html_appearance import assert_palette,assert_text_contrast,assert_focus,keyboard_and_hover
from html_format_summary import assert_totals
from html_report import assert_rankings,display_path,format_label
from html_path_note import check_path
from webp_contract import fixtures,decode,call,assert_contract,snapshot

def main():
    root=Path(__file__).resolve().parents[1]
    target=Path(os.environ.get("CARGO_TARGET_DIR",root/"target"))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",nargs="?",type=Path,default=target/"release"/("toris-asset-doctor.exe" if os.name=="nt" else "toris-asset-doctor"))
    parser.add_argument("--chromium-executable",type=Path)
    args=parser.parse_args()
    options={"executable_path":str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    binary=args.binary.resolve()
    views=cards=warning_rows=inventory_rows=rank_rows=notes=returns=0
    minimum={"light":100.0,"dark":100.0}
    expected_notes={"he\u200bro.webp":"component 1: 1 zero-width space (U+200B) at 1-based scalar position 3"}
    with tempfile.TemporaryDirectory(prefix="webp-html-") as tmp,sync_playwright() as pw:
      base=Path(tmp);cases=fixtures(base)
      browser=pw.chromium.launch(**options)
      for index,(name,flags,code,status) in enumerate(cases):
        tree=base/name;before=snapshot(tree)
        command=["scan",name,*flags]
        report=decode(call(binary,base,command,code))
        assert_contract(report,base,name,flags,code)
        html=call(binary,base,command,code,"--html")
        assert html==call(binary,base,command,code,"--html")
        output=base/f"webp-report-{index}.html";output.write_bytes(html)
        url=output.as_uri()
        scope="PNG/JPEG/WebP" if "--jpeg" in flags else "PNG/WebP"
        for width in (320,1280):
         for appearance in ("light","dark"):
            page=browser.new_page(viewport={"width":width,"height":850},color_scheme=appearance,device_scale_factor=1)
            requests=[];errors=[]
            page.on("request",lambda req:requests.append(req.url))
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(url)
            expect(page.locator("#scan-status")).to_have_text(status)
            expect(page.locator("#inventory-title")).to_have_text(f"{scope} metadata inventory")
            assert f"LOCAL {scope} PREFLIGHT" in page.locator(".eyebrow").text_content()
            assert "Animated WebP is not inventoried" in page.locator("#inventory-hint").text_content()
            assert "no animation validation" in page.locator(".notes").text_content()
            errs=[x for x in report["issues"] if x["severity"]=="error"]
            warns=[x for x in report["issues"] if x["severity"]=="warning"]
            assert page.locator(".metric dt").all_text_contents()==[
                "Directory entries checked",f"{scope} metadata records","Errors","Warnings"]
            assert page.locator(".metric dd").all_text_contents()==[
                str(report["entries_seen"]),str(len(report["assets"])),str(len(errs)),str(len(warns))]
            assert_palette(page,appearance)
            minimum[appearance]=min(minimum[appearance],assert_totals(page,report),assert_text_contrast(page))
            # Cards expose selected formats exactly, including zero JPEG only
            # when explicitly selected, and sums equal the actual JSON lengths.
            card=page.locator(".format-card")
            assert [c.locator("dt").text_content() for c in card.all()]==[format_label(k) for k in report["selected_formats"]]
            assert sum(int(c.locator(".format-bytes").text_content()) for c in card.all())==sum(a["bytes"] for a in report["assets"])
            cards+=card.count()
            for severity,issues in (("error",errs),("warning",warns)):
                rows=page.locator(f"#{severity}-findings .entry")
                expect(rows).to_have_count(len(issues))
                for row,i in zip(rows.all(),issues):
                    assert row.locator(".issue-code").text_content()==i["code"]
                    assert row.locator(".path").text_content()==display_path(i["path"] or "(scan root)")
                    assert row.locator(".message").text_content()==i["message"]
                warning_rows+=len(issues)
            inv=page.locator("#inventory tbody tr")
            expect(inv).to_have_count(len(report["assets"]))
            for row,a in zip(inv.all(),report["assets"]):
                assert row.locator(".badge.format").text_content()==format_label(a["format"])
                assert row.locator(".path").text_content()==display_path(a["path"])
                assert row.locator(".dimensions").text_content()==f'{a["width"]} × {a["height"]} px'
                assert row.locator(".byte-size").text_content()==f'{a["bytes"]} bytes'
            inventory_rows+=inv.count()
            if not report["assets"]:
                expect(page.locator("#inventory .empty-note")).to_have_text(f"No {scope} metadata records in this report.")
            if not report["complete"]:
                assert "Observed subset only" in page.locator("#inventory-hint").text_content()
                assert "observed subset" in page.locator(".scope").text_content()
            assert_rankings(page,report)
            keyboard_and_hover(page,url,appearance)
            # Path-note text and raw path-only copy remain distinct in all
            # WebP warning, ranking and inventory presentations.
            for row,i in zip(page.locator("#warning-findings .entry").all(),warns):
                if i["path"] in expected_notes: notes+=check_path(row,i["path"],expected_notes)
            for row,a in zip(inv.all(),report["assets"]):
                if a["path"] in expected_notes: notes+=check_path(row,a["path"],expected_notes)
            rank=page.locator("#inventory .rank-details")
            if rank.count():
                summary=rank.locator("summary")
                assert not rank.evaluate("el=>el.open")
                summary.click();assert rank.evaluate("el=>el.open")
                for title,key in (
                  ("largest-files-title",lambda a:a["bytes"]),
                  ("largest-areas-title",lambda a:a["width"]*a["height"]),
                ):
                    expected=sorted(report["assets"],key=lambda a:(-key(a),a["path"]))[:5]
                    rows=rank.locator(f'section[aria-labelledby="{title}"] ol > li')
                    rank_rows+=rows.count()
                    for row,a in zip(rows.all(),expected):
                        if a["path"] in expected_notes: notes+=check_path(row,a["path"],expected_notes)
                summary.click();assert not rank.evaluate("el=>el.open")
            for group_selector in ("#error-findings","#warning-findings","#inventory"):
                group=page.locator(group_selector)
                link=group.locator(".section-return a")
                if link.count():
                    summary=group.locator("summary").last if group_selector=="#inventory" else group.locator("summary")
                    summary.focus();page.keyboard.press("Tab");assert_focus(link,appearance)
                    page.keyboard.press("Enter")
                    expect(page).to_have_url(url+"#report-title")
                    assert_focus(page.locator("#report-title"),appearance)
                    returns+=1
            assert_totals(page,report)
            page.emulate_media(media="print",color_scheme="dark")
            assert_palette(page,"light");assert_totals(page,report)
            for link in page.locator(".section-return a").all(): expect(link).to_be_hidden()
            page.emulate_media(media="screen",color_scheme=appearance)
            assert_palette(page,appearance)
            expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert all(req==url for req in requests) and not errors,(requests,errors)
            assert snapshot(tree)==before
            page.close();views+=1
      browser.close()
    print(f"PASS: {views} actual WebP Chromium views and light print states; {cards} selected format cards, {warning_rows} exact findings, {inventory_rows} inventory rows, {rank_rows} rank rows, {notes} adjacent path notes, {returns} native returns; min text contrast light {minimum['light']:.2f}:1 dark {minimum['dark']:.2f}:1; no requests/writes")

if __name__=="__main__":
    main()
