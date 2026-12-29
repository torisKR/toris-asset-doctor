"""Offline HTML for a project-specific raw UTF-8 relative asset key budget."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from playwright.sync_api import expect,sync_playwright
from html_appearance import assert_palette,keyboard_and_hover
from html_finding_codes import assert_breakdown,assert_code_navigation,assert_detail_rows,assert_details_visible
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS,assert_settings
from html_report import assert_rankings,png,put,run,snapshot

FLAG="--max-relative-path-bytes"
CODE="ASSET_RELATIVE_PATH_BYTES_LARGE"


def cases(base):
    fixtures=Path(__file__).resolve().parent/"fixtures"
    put(base,"unicode/a/漢.png",png(16,16))
    put(base,"unicode/b/🙂.png",png(32,16))
    put(base,"unicode/folder/deep/tile.png",png(32,16))
    put(base,"unicode/c/写真.jpg",(fixtures/"jpeg/orientation-6.jpg").read_bytes())
    put(base,"unicode/d/絵.webp",(fixtures/"webp/aligned.webp").read_bytes())
    put(base,"equal/a/漢.png",png(16,16))
    put(base,"partial/a-over.png",png(16,16))
    put(base,"partial/z/deep/late.png",png(16,16))
    put(base,"broken/long-invalid.png",b"invalid metadata")
    for i in range(12):put(base,f"rank/folder-{i}/hero.png",png(32+i,16))
    put(base,"rank/ edge /hero\u200b.png",png(96,128))
    (base/"empty").mkdir()
    return [
        ("unicode",["--jpeg","--webp"],0,None),
        ("equal",[FLAG,"9"],0,{FLAG:"9"}),
        ("unicode",[FLAG,"9"],1,{FLAG:"9"}),
        ("unicode",["--jpeg","--webp",FLAG,"9"],1,{FLAG:"9"}),
        ("unicode",["--jpeg","--webp",FLAG,"18446744073709551615"],0,{FLAG:"18446744073709551615"}),
        ("partial",["--max-depth","1",FLAG,"5"],2,{"--max-depth":"1",FLAG:"5"}),
        ("broken",[FLAG,"1"],1,{FLAG:"1"}),
        ("empty",[FLAG,"1"],0,{FLAG:"1"}),
        ("missing",[FLAG,"5"],2,{FLAG:"5"}),
        ("rank",[FLAG,"10","--require-unique-filenames"],1,{FLAG:"10","--require-unique-filenames":"Enabled"}),
    ]


def main():
    source=Path(__file__).resolve().parents[1]
    target=Path(os.environ.get("CARGO_TARGET_DIR",source/"target"))
    binary=target/"release"/("toris-asset-doctor.exe" if os.name=="nt" else "toris-asset-doctor")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",nargs="?",type=Path,default=binary)
    parser.add_argument("--baseline",type=Path)
    parser.add_argument("--chromium-executable",type=Path)
    args=parser.parse_args()
    binary=args.binary.resolve();baseline=args.baseline.resolve() if args.baseline else binary
    opts={"executable_path":str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views=findings=jumps=exact=0;contrast=float("inf")
    with tempfile.TemporaryDirectory(prefix="asset-relative-key-html-") as tmp,sync_playwright() as pw:
        base=Path(tmp).resolve();selected=cases(base);browser=pw.chromium.launch(**opts)
        for i,(name,flags,status,changed) in enumerate(selected):
            root=base/name;before=snapshot(root)
            report=json.loads(run(binary,base,["scan",name,*flags,"--json"],status))
            enabled=FLAG in flags;previous=flags.copy();expected={}
            if enabled:
                off=flags.index(FLAG);limit=int(flags[off+1])
                expected={a["path"]:len(a["path"].encode("utf-8")) for a in report["assets"] if len(a["path"].encode("utf-8"))>limit}
                del previous[off:off+2]
            actual=[x for x in report["issues"] if x["code"]==CODE]
            assert [x["path"] for x in actual]==sorted(expected)
            for issue in actual:
                assert issue["severity"]=="warning" and f"{expected[issue['path']]} UTF-8 bytes" in issue["message"]
            prior_status=2 if not report["complete"] else int(any(x["code"]!=CODE for x in report["issues"]))
            old=json.loads(run(baseline,base,["scan",name,*previous,"--json"],prior_status))
            assert {**report,"issues":[x for x in report["issues"] if x["code"]!=CODE]}==old
            html=run(binary,base,["scan",name,*flags,"--html"],status)
            assert html==run(binary,base,["scan",name,*flags,"--html"],status)
            prior=run(baseline,base,["scan",name,*previous,"--html"],prior_status)
            if not enabled:assert html==prior
            for marker,end in ((b'<section class="format-summary"',b"</section>"),(b'<details class="rank-details">',b"</details>"),(b'<details class="inventory-details" open>',b"</details>")):
                if marker in html:assert html.split(marker,1)[1].split(end,1)[0]==prior.split(marker,1)[1].split(end,1)[0]
            exact+=1
            settings=list({**DEFAULTS,**changed}.items()) if changed else None
            out=base/f"key-report-{i}.html";out.write_bytes(html);url=out.as_uri()
            for width in (320,1280):
                for theme in ("light","dark"):
                    page=browser.new_page(viewport={"width":width,"height":850},color_scheme=theme,device_scale_factor=1,has_touch=width==320)
                    requests=[];errors=[]
                    page.on("request",lambda r:requests.append(r.url));page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(url);assert_palette(page,theme)
                    low,_=assert_settings(page,settings,report)
                    if low is not None:contrast=min(contrast,low)
                    hint=" ".join(page.locator("#policy-settings-hint").all_text_contents())
                    assert ("Relative asset-key bytes count raw UTF-8 relative paths" in hint)==enabled
                    assert ("Only observed paths are reviewed" in hint)==(enabled and not report["complete"])
                    assert_detail_rows(page,report);assert_totals(page,report);assert_rankings(page,report);assert_breakdown(page,report)
                    keyboard_and_hover(page,url,theme);jumps+=assert_code_navigation(page,report,url,theme);assert_details_visible(page,report)
                    page.emulate_media(media="print",color_scheme="dark");assert_palette(page,"light")
                    low,_=assert_settings(page,settings,report)
                    if low is not None:contrast=min(contrast,low)
                    assert_details_visible(page,report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(r==url for r in requests) and not errors and snapshot(root)==before
                    findings+=len(actual);views+=1;page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} states, {views} screen+print, {findings} rendered key findings, {jumps} native jumps, {exact} prior region matches, min contrast {contrast:.3f}, no requests/writes")
        browser.close()


if __name__=="__main__":
    main()
