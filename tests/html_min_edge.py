"""Actual offline minimum-edge findings and prior format interactions in Chromium.
After cargo build --release:
    python tests/html_min_edge.py --chromium-executable PATH
"""
import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect,sync_playwright
from html_appearance import assert_palette,assert_text_contrast,assert_focus,keyboard_and_hover
from html_format_summary import assert_totals
from html_finding_codes import assert_breakdown,assert_detail_rows,assert_details_visible
from html_path_note import check_path
from html_report import assert_rankings,display_path,format_label,png
from webp_contract import fixtures,decode,call,snapshot,put

def main():
    root=Path(__file__).resolve().parents[1]
    target=Path(os.environ.get("CARGO_TARGET_DIR",root/"target"))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",nargs="?",type=Path,default=target/"release"/("toris-asset-doctor.exe" if os.name=="nt" else "toris-asset-doctor"))
    parser.add_argument("--chromium-executable",type=Path)
    args=parser.parse_args()
    options={"executable_path":str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    binary=args.binary.resolve()
    findings="FINDINGS · review required (exit 1)"
    passed="PASS · no findings (exit 0)"
    incomplete="INCOMPLETE · scan could not finish (exit 2)"
    views=small_rows=cards=rank_rows=notes=returns=code_rows=small_code_rows=small_code_findings=0
    min_ratio={"light":100.0,"dark":100.0}
    expected_notes={"he\u200bro.webp":"component 1: 1 zero-width space (U+200B) at 1-based scalar position 3"}
    with tempfile.TemporaryDirectory(prefix="asset-min-edge-html-") as tmp,sync_playwright() as pw:
      base=Path(tmp);fixtures(base)
      put(base/"equal","icon.png",png(16,16))
      put(base/"small","icon.png",png(8,16))
      put(base/"opposite","sheet.png",png(8,64))
      budget=["--require-assets","--min-edge-pixels","16","--max-edge-pixels","32","--max-file-bytes","1","--max-image-pixels","1","--dimension-multiple","16x8","--aspect-ratio","1:1","--max-total-file-bytes","1"]
      cases=[
          ("equal",["--min-edge-pixels","16","--max-edge-pixels","16"],0,passed),
          ("small",["--min-edge-pixels","16"],1,findings),
          ("opposite",["--min-edge-pixels","16","--max-edge-pixels","32"],1,findings),
          ("jpeg-only",["--jpeg","--min-edge-pixels","900"],1,findings),
          ("one",["--webp","--min-edge-pixels","16"],0,passed),
          ("catalog",["--webp","--min-edge-pixels","16"],1,findings),
          ("long",["--webp","--jpeg",*budget],1,findings),
          ("empty",["--min-edge-pixels","16"],0,"COMPLETE · no PNG metadata records (exit 0)"),
          ("empty",["--webp","--require-assets","--min-edge-pixels","16"],1,findings),
          ("partial",["--webp","--max-entries","2","--min-edge-pixels","32","--require-assets","--max-total-file-bytes","1"],2,incomplete),
          ("capped",["--webp","--min-edge-pixels","32","--require-assets","--max-total-file-bytes","1"],2,incomplete),
          ("bad-only",["--webp","--min-edge-pixels","16"],1,findings),
          ("missing",["--webp","--jpeg","--min-edge-pixels","16"],2,incomplete),
      ]
      browser=pw.chromium.launch(**options)
      for index,(name,flags,code,status) in enumerate(cases):
        tree=base/name;before=snapshot(tree)
        cmd=["scan",name,*flags]
        report=decode(call(binary,base,cmd,code))
        want_schema=4 if "--webp" in flags else 3 if "--jpeg" in flags else 1
        assert report["schema_version"]==want_schema
        minimum=int(flags[flags.index("--min-edge-pixels")+1])
        expected=sorted((a["path"],a.get("format","png").upper()+"_DIMENSION_SMALL") for a in report["assets"] if min(a["width"],a["height"])<minimum)
        actual=sorted((i["path"],i["code"]) for i in report["issues"] if i["code"].endswith("_DIMENSION_SMALL"))
        assert expected==actual
        if name=="opposite":
            assert {(i["path"],i["code"]) for i in report["issues"]}=={
                ("sheet.png","PNG_DIMENSION_SMALL"),("sheet.png","PNG_DIMENSION_LARGE")}
        if not report["complete"]:
            assert not any(i["code"] in ("ASSET_INVENTORY_EMPTY","ASSET_TOTAL_FILE_BYTES_LARGE") for i in report["issues"])
        html=call(binary,base,cmd,code,"--html")
        assert html==call(binary,base,cmd,code,"--html")
        output=base/f"min-edge-report-{index}.html";output.write_bytes(html)
        url=output.as_uri()
        for width in (320,1280):
         for appearance in ("light","dark"):
            page=browser.new_page(viewport={"width":width,"height":850},color_scheme=appearance,device_scale_factor=1)
            requests=[];errors=[]
            page.on("request",lambda req:requests.append(req.url))
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(url)
            expect(page.locator("#scan-status")).to_have_text(status)
            assert_palette(page,appearance)
            min_ratio[appearance]=min(min_ratio[appearance],assert_totals(page,report),assert_text_contrast(page))
            cards+=page.locator(".format-card").count()
            assert_detail_rows(page,report)
            small_rows+=len(actual)
            finding_contrast,rendered_codes=assert_breakdown(page,report)
            if finding_contrast is not None:
                min_ratio[appearance]=min(min_ratio[appearance],finding_contrast)
            code_rows+=rendered_codes
            small_code_counts={row.locator("dt code").text_content():int(row.locator("dd").text_content())
                for row in page.locator(".finding-code-block.warning .finding-code-row").all()
                if row.locator("dt code").text_content().endswith("_DIMENSION_SMALL")}
            independently_counted={}
            for _,code_name in expected:
                independently_counted[code_name]=independently_counted.get(code_name,0)+1
            assert small_code_counts==independently_counted
            small_code_rows+=len(small_code_counts)
            small_code_findings+=sum(small_code_counts.values())
            assert_rankings(page,report)
            keyboard_and_hover(page,url,appearance)
            assert_breakdown(page,report);assert_details_visible(page,report)
            for row,i in zip(page.locator("#warning-findings .entry").all(),[i for i in report["issues"] if i["severity"]=="warning"]):
                if i["path"] in expected_notes:notes+=check_path(row,i["path"],expected_notes)
            for row,a in zip(page.locator("#inventory tbody tr").all(),report["assets"]):
                assert row.locator(".path").text_content()==display_path(a["path"])
                assert row.locator(".dimensions").text_content()==f'{a["width"]} × {a["height"]} px'
                if want_schema in (3,4):
                    assert row.locator(".badge.format").text_content()==format_label(a["format"])
                if a["path"] in expected_notes:notes+=check_path(row,a["path"],expected_notes)
            rank=page.locator("#inventory .rank-details")
            if rank.count():
                summary=rank.locator("summary");summary.click();assert rank.evaluate("el=>el.open")
                rank_rows+=rank.locator(".rank-list > li").count()
                summary.click();assert not rank.evaluate("el=>el.open")
            for selector in ("#warning-findings","#inventory"):
                group=page.locator(selector);link=group.locator(".section-return a")
                if link.count():
                    summary=group.locator("summary").last if selector=="#inventory" else group.locator("summary")
                    summary.focus();page.keyboard.press("Tab");assert_focus(link,appearance)
                    page.keyboard.press("Enter");expect(page).to_have_url(url+"#report-title")
                    assert_focus(page.locator("#report-title"),appearance);returns+=1
            page.emulate_media(media="print",color_scheme="dark")
            assert_palette(page,"light");assert_totals(page,report)
            assert_breakdown(page,report);assert_details_visible(page,report)
            for link in page.locator(".section-return a").all():expect(link).to_be_hidden()
            page.emulate_media(media="screen",color_scheme=appearance)
            assert_palette(page,appearance);assert_breakdown(page,report);assert_details_visible(page,report)
            expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
            assert not errors and all(req==url for req in requests)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert snapshot(tree)==before
            page.close();views+=1
      browser.close()
    print(f"PASS: {views} actual minimum-edge Chromium screens and light print states, {small_rows} exact minimum detail rows, {code_rows} exact code summary rows ({small_code_rows} minimum-code groups / {small_code_findings} minimum findings), {cards} selected cards, {rank_rows} rank rows, {notes} adjacent path notes, {returns} native returns, text contrast light {min_ratio['light']:.2f}:1 dark {min_ratio['dark']:.2f}:1, no requests/writes")
if __name__=="__main__":
    main()
