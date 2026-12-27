"""Independent stdlib JSON contract for actual --webp release reports.
Run after cargo build --release: python tests/webp_contract.py [CLI]
Uses only original checked-in synthetic fixtures, no image decoder dependency.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

REPO=Path(__file__).resolve().parents[1]
WEBP_FIXTURES=REPO/"tests/fixtures/webp"
JPEG_FIXTURES=REPO/"tests/fixtures/jpeg"
STATIC={
    "simple-lossy.webp":(13,9),
    "simple-lossless.webp":(17,11),
    "extended-alpha.webp":(16,8),
    "extended-metadata.webp":(19,7),
    "aligned.webp":(32,16),
}
STATIC_BYTES={name:(WEBP_FIXTURES/name).read_bytes() for name in STATIC}
PNG=(REPO/"examples/demo/clean/gem.png").read_bytes()
JPEG=(JPEG_FIXTURES/"orientation-6.jpg").read_bytes()
PNG_DIMS=struct.unpack(">II",PNG[16:24])
KNOWN={data:("webp",*STATIC[name]) for name,data in STATIC_BYTES.items()}
KNOWN.update({PNG:("png",*PNG_DIMS),JPEG:("jpeg",1200,800)})
ANIMATED=(WEBP_FIXTURES/"animated.webp").read_bytes()

def put(root,rel,data):
    p=root/rel
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(data)

def cap_file():
    data=bytearray(STATIC_BYTES["aligned.webp"])
    data.extend(b"JUNK\0\0\0\0"*128)
    data[4:8]=struct.pack("<I",len(data)-8)
    return bytes(data)

def snapshot(root):
    return {p.relative_to(root).as_posix():(p.stat().st_mtime_ns,p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in root.rglob("*")}

def fixtures(base):
    (base/"empty").mkdir()
    put(base/"one","sprite.WEBP",STATIC_BYTES["aligned.webp"])
    put(base/"jpeg-only","photo.JPG",JPEG)
    put(base/"catalog","gem.png",PNG)
    put(base/"catalog","photo.JPG",JPEG)
    for name,data in STATIC_BYTES.items():
        put(base/"catalog",name,data)
    put(base/"catalog","notes.webp.txt",STATIC_BYTES["aligned.webp"])
    put(base/"catalog","build/pruned.webp",STATIC_BYTES["simple-lossy.webp"])
    put(base/"bad-only","animated.webp",ANIMATED)
    put(base/"bad-only","trailing.webp",STATIC_BYTES["aligned.webp"]+b"ordinary suffix")
    put(base/"bad-only","truncated.webp",STATIC_BYTES["simple-lossy.webp"][:-1])
    put(base/"bad-only","not-image.webp",b"ordinary text")
    put(base/"partial","a.webp",STATIC_BYTES["aligned.webp"])
    put(base/"partial","z-child/b.webp",STATIC_BYTES["extended-metadata.webp"])
    put(base/"capped","a.webp",STATIC_BYTES["aligned.webp"])
    put(base/"capped","z-limit.webp",cap_file())
    for i in range(22):
        put(base/"long",f"sheet-{i:02d}.webp",STATIC_BYTES["simple-lossy.webp"])
    put(base/"long","he\u200bro.webp",STATIC_BYTES["extended-metadata.webp"])
    put(base/"long","gem.png",PNG)
    put(base/"long","photo.JPG",JPEG)
    budget=["--require-assets","--max-edge-pixels","1","--max-file-bytes","1",
            "--max-image-pixels","1","--dimension-multiple","16x8","--max-total-file-bytes","1"]
    incomplete="INCOMPLETE · scan could not finish (exit 2)"
    findings="FINDINGS · review required (exit 1)"
    passed="PASS · no findings (exit 0)"
    return [
        ("one",["--webp"],0,passed),
        ("one",["--webp","--jpeg"],0,passed),
        ("jpeg-only",["--webp"],0,"COMPLETE · no PNG/WebP metadata records (exit 0)"),
        ("jpeg-only",["--webp","--jpeg"],0,passed),
        ("catalog",["--webp"],0,passed),
        ("catalog",["--webp","--jpeg"],0,passed),
        ("catalog",["--webp","--jpeg",*budget],1,findings),
        ("empty",["--webp"],0,"COMPLETE · no PNG/WebP metadata records (exit 0)"),
        ("empty",["--webp","--jpeg"],0,"COMPLETE · no PNG/JPEG/WebP metadata records (exit 0)"),
        ("empty",["--webp","--require-assets"],1,findings),
        ("bad-only",["--webp","--require-assets"],1,findings),
        ("partial",["--webp","--max-entries","2",*budget],2,incomplete),
        ("partial",["--webp","--jpeg","--max-entries","1","--require-assets"],2,incomplete),
        ("capped",["--webp","--max-total-file-bytes","1","--require-assets"],2,incomplete),
        ("missing",["--webp"],2,incomplete),
        ("missing",["--webp","--jpeg"],2,incomplete),
        ("long",["--webp","--jpeg",*budget],1,findings),
    ]

def decode(wire):
    def unique(pairs):
        result={}
        for key,value in pairs:
            assert key not in result,("duplicate key",key)
            result[key]=value
        return result
    def nonfinite(s):
        raise AssertionError(s)
    return json.loads(wire.decode("utf-8","strict"),object_pairs_hook=unique,parse_constant=nonfinite)

def call(binary,base,args,code,fmt="--json"):
    r=subprocess.run([str(binary),*args,fmt],cwd=base,capture_output=True,timeout=30)
    assert r.returncode==code and not r.stderr,(args,fmt,r)
    return r.stdout

def expected_assets(base,name,flags):
    selected=["png","jpeg","webp"] if "--jpeg" in flags else ["png","webp"]
    out=[]
    for p in (base/name).rglob("*"):
        if not p.is_file(): continue
        rel=p.relative_to(base/name)
        if "build" in rel.parts: continue
        if name=="partial" and "--max-entries" in flags:
            if flags[flags.index("--max-entries")+1]=="1" or rel.as_posix()!="a.webp": continue
        ext=p.suffix.lower()
        fmt={".png":"png",".jpg":"jpeg",".jpeg":"jpeg",".webp":"webp"}.get(ext)
        if fmt not in selected: continue
        known=KNOWN.get(p.read_bytes())
        if known is None: continue
        actual,w,h=known
        assert fmt==actual
        out.append({"path":rel.as_posix(),"format":fmt,"width":w,"height":h,"bytes":p.stat().st_size})
    return sorted(out,key=lambda a:a["path"])

def assert_contract(report,base,name,flags,code):
    assert set(report)=={"schema_version","complete","entries_seen","selected_formats","assets","issues"}
    assert type(report["schema_version"]) is int and report["schema_version"]==4
    assert type(report["complete"]) is bool and report["complete"]==(code!=2)
    assert type(report["entries_seen"]) is int and 0<=report["entries_seen"]<=20000
    selected=["png","jpeg","webp"] if "--jpeg" in flags else ["png","webp"]
    assert report["selected_formats"]==selected
    assert report["assets"]==expected_assets(base,name,flags),(name,report)
    for a in report["assets"]:
        assert set(a)=={"path","format","width","height","bytes"} and a["format"] in selected
        assert type(a["path"]) is str and all(type(a[k]) is int and a[k]>0 for k in ("width","height","bytes"))
        if a["format"]=="webp": assert max(a["width"],a["height"])<=16384 and 26<=a["bytes"]<=4294967294
    for i in report["issues"]:
        assert set(i)=={"severity","code","path","message"} and i["severity"] in ("warning","error")
        assert all(type(i[k]) is str for k in i)
    assert report["issues"]==sorted(report["issues"],key=lambda x:(x["path"],x["code"],x["severity"],x["message"]))
    assert (code==0)==(report["complete"] and not report["issues"])
    presence=[i for i in report["issues"] if i["code"]=="ASSET_INVENTORY_EMPTY"]
    assert len(presence)==int("--require-assets" in flags and report["complete"] and not report["assets"])
    aggregate=[i for i in report["issues"] if i["code"]=="ASSET_TOTAL_FILE_BYTES_LARGE"]
    total=sum(a["bytes"] for a in report["assets"])
    if "--max-total-file-bytes" in flags:
        limit=int(flags[flags.index("--max-total-file-bytes")+1])
        assert len(aggregate)==int(report["complete"] and total>limit)
        if aggregate:
            scope="PNG/JPEG/WebP" if "--jpeg" in flags else "PNG/WebP"
            assert aggregate[0]["path"]=="" and aggregate[0]["severity"]=="warning"
            assert f"Inventoried {scope} file sizes total {total} bytes" in aggregate[0]["message"]
    else: assert not aggregate
    if name=="bad-only":
        assert sum(i["code"]=="WEBP_HEADER_INVALID" for i in report["issues"])==2
        assert sum(i["code"]=="WEBP_HEADER_UNSUPPORTED" for i in report["issues"])==2
    if name=="capped": assert any(i["code"]=="WEBP_HEADER_LIMIT" and i["severity"]=="error" for i in report["issues"])
    if "--dimension-multiple" in flags:
        want=sorted((a["path"],a["format"].upper()+"_DIMENSION_MISALIGNED") for a in report["assets"]
                    if a["width"]%16 or a["height"]%8)
        have=sorted((i["path"],i["code"]) for i in report["issues"] if i["code"].endswith("_DIMENSION_MISALIGNED"))
        assert have==want,(name,have,want)

def main():
    target=Path(os.environ.get("CARGO_TARGET_DIR",REPO/"target"))
    default=target/"release"/("toris-asset-doctor.exe" if os.name=="nt" else "toris-asset-doctor")
    binary=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else default.resolve()
    with tempfile.TemporaryDirectory(prefix="webp-contract-") as tmp:
        base=Path(tmp)
        cases=fixtures(base)
        before=snapshot(base)
        for name,flags,code,_ in cases:
            args=["scan",name,*flags]
            wire=call(binary,base,args,code)
            report=decode(wire)
            assert_contract(report,base,name,flags,code)
            # Selection order is canonical, even if CLI flag order changes.
            if "--jpeg" in flags:
                swapped=["--jpeg","--webp"]+[f for f in flags if f not in ("--jpeg","--webp")]
                assert wire==call(binary,base,["scan",name,*swapped],code)
        for flags,version in [([],1),(["--jpeg"],3)]:
            old=decode(call(binary,base,["catalog",*flags],0))
            assert old["schema_version"]==version and "selected_formats" not in old
            assert not any(a.get("format")=="webp" or a["path"].lower().endswith(".webp") for a in old["assets"])
        for args in (["missing","--webp","--webp","--json"],["missing","--webp","--duplicates","--json"]):
            bad=subprocess.run([str(binary),*args],cwd=base,capture_output=True,timeout=30)
            assert bad.returncode==2 and not bad.stdout and bad.stderr
        assert snapshot(base)==before
    print(f"PASS: {len(cases)} actual schema 4 cases, static source dimensions/file bytes, scope/order, invalid/unsupported/cap/incomplete, prior schemas 1/3, no writes")
if __name__=="__main__":
    main()
