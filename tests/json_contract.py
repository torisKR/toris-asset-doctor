"""Independent stdlib JSON check of the released command, from a fresh directory.

Run after cargo build --release: python tests/json_contract.py [PATH_TO_CLI].
No network, third-party package, actual artwork or persistent file changes.
"""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

def require(ok, message):
    if not ok:
        raise AssertionError(message)

def png(width, height):
    def chunk(kind, data):
        return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    header=struct.pack('>IIBBBBB',width,height,8,6,0,0,0)
    raw=(b'\0'+b'\x20\x40\x60\xff'*width)*height
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',header)+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b'')

def run(binary, cwd, args, code):
    r=subprocess.run([str(binary),*args],cwd=cwd,capture_output=True,timeout=15)
    require(r.returncode==code, (args,r.returncode,r.stdout,r.stderr))
    return r.stdout

def report(binary, cwd, args, code):
    wire=run(binary,cwd,args,code)
    def no_dupes(pairs):
        obj={}
        for k,v in pairs:
            require(k not in obj, ('duplicate JSON field',k))
            obj[k]=v
        return obj
    def nonfinite(value):
        raise AssertionError(f'unexpected non-finite JSON literal {value}')
    obj=json.loads(wire.decode('utf-8','strict'),object_pairs_hook=no_dupes,parse_constant=nonfinite)
    require(type(obj)==dict and set(obj)=={'schema_version','complete','entries_seen','assets','issues'},obj)
    require(type(obj['schema_version'])==int and obj['schema_version']==1,obj)
    require(type(obj['complete'])==bool and type(obj['entries_seen'])==int and obj['entries_seen']>=0,obj)
    for a in obj['assets']:
        require(set(a)=={'path','width','height','bytes'} and type(a['path'])==str,a)
        require(all(type(a[k])==int and a[k]>0 for k in ('width','height','bytes')),a)
    for issue in obj['issues']:
        require(set(issue)=={'severity','code','path','message'} and issue['severity'] in ('warning','error'),issue)
        require(all(isinstance(issue[k],str) for k in ('code','path','message')),issue)
    return wire,obj

def main():
    root=Path(__file__).resolve().parents[1]
    target=Path(os.environ.get('CARGO_TARGET_DIR',root/'target'))
    binary=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else (target/'release'/('toris-asset-doctor.exe' if os.name=='nt' else 'toris-asset-doctor')).resolve()
    names=['z/revision.PNG','a/reference.png','공유 스프라이트.png']
    source={n:png(i+1,2) for i,n in enumerate(names)}
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        # Creation order deliberately disagrees. A deterministic report has no
        # volatile timestamps, absolute root names, or directory-order artifacts.
        for copy,items in [('one',list(source.items())),('two',list(source.items())[::-1])]:
            project=base/copy/'assets';project.mkdir(parents=True)
            for name,image in items:
                path=project/name;path.parent.mkdir(exist_ok=True);path.write_bytes(image)
            (project/'ordinary.txt').write_bytes(b'not part of the inventory')
        args=['scan','assets','--json']
        w,good=report(binary,base/'one',args,0)
        w2,_=report(binary,base/'two',args,0)
        require(w==w2 and good['complete'] and good['issues']==[],(w,w2))
        expected=[{'path':name,'width':i+1,'height':2,'bytes':len(source[name])} for i,name in enumerate(names)]
        require(good['assets']==sorted(expected,key=lambda x:x['path']),good)
        require(run(binary,base/'one',['assets','--json'],0)==w, 'bare root differed from scan command')
        # Decode the exact same schema when opt-in thresholds change findings.
        budget=['--max-edge-pixels','2','--max-file-bytes','1','--max-image-pixels','4']
        _,review=report(binary,base/'one',args+budget,1)
        require(review['complete'] and review['assets']==good['assets'],review)
        require(review['entries_seen']==good['entries_seen'],review)
        expected=[]
        for a in good['assets']:
            codes=['PNG_FILE_LARGE']
            if max(a['width'],a['height'])>2:
                codes.append('PNG_DIMENSION_LARGE')
            if a['width']*a['height']>4:
                codes.append('PNG_PIXEL_COUNT_LARGE')
            expected.extend((a['path'],code) for code in codes)
        require([(i['path'],i['code']) for i in review['issues']]==sorted(expected),review)
        require(all(i['severity']=='warning' for i in review['issues']),review)
        require(run(binary,base/'one',args+['--max-edge-pixels','4096','--max-file-bytes','8388608'],0)==w, 'explicit defaults differed')
        # The tool promises header preflight only, not IDAT verification:
        # an intact 33-byte header is sufficient input to its scope.
        asset=base/'one'/'assets'/'header-only.png'
        asset.write_bytes(png(7,1)[:33])
        _,partial_image=report(binary,base/'one',args,0)
        require({'path':'header-only.png','width':7,'height':1,'bytes':33} in partial_image['assets'],partial_image)
        # Same size as a complete I(HDR) but bad signature: completed finding,
        # which is different from an interrupted or invalid root scan.
        asset.write_bytes(b'X'*33)
        _,bad=report(binary,base/'one',args,1)
        require(bad['complete'] and len(bad['issues'])==1,bad)
        issue=bad['issues'][0]
        require((issue['severity'],issue['code'],issue['path'])==('warning','PNG_HEADER_INVALID','header-only.png'),issue)
        if os.name!='nt':
            # A legal Unix filename remains exact JSON evidence and keeps
            # its PNG metadata, but now intentionally warns on Windows
            # portability. Don't weaken escaping coverage to make it pass.
            quoted='literal "quote".png'
            asset.write_bytes(png(7,1))
            (base/'one'/'assets'/quoted).write_bytes(png(2,1))
            _,nonportable=report(binary,base/'one',args,1)
            require(nonportable['complete'] and len(nonportable['issues'])==1,nonportable)
            issue=nonportable['issues'][0]
            require((issue['severity'],issue['code'],issue['path'])==('warning','PNG_PATH_WINDOWS_INCOMPATIBLE',quoted),issue)
            require(any(a['path']==quoted and a['width']==2 and a['height']==1 for a in nonportable['assets']),nonportable)
        _,cap=report(binary,base/'one',args+['--max-entries','1'],2)
        require(not cap['complete'] and cap['entries_seen']==1 and any(i['severity']=='error' for i in cap['issues']),cap)
        _,missing=report(binary,base/'one',['scan','unavailable','--json'],2)
        require(not missing['complete'] and missing['assets']==[] and missing['entries_seen']==0,missing)
    print('PASS: independent JSON decoder, creation order, UTF-8, metadata, exit 0/1/2, header-only scope and caps')
if __name__=='__main__':
    main()
