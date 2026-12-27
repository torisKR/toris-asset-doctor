"""Generate tiny original WebP fixtures (optional developer tool; not a runtime dependency).
Usage: python generate.py NEW_OUTPUT_DIRECTORY
Pillow with WebP support is needed only for regeneration.
"""
import sys
from pathlib import Path
from PIL import Image, features

output=Path(sys.argv[1])
output.mkdir(parents=True,exist_ok=True)
assert features.check("webp")
def texture(w,h,seed,mode):
    image=Image.new(mode,(w,h))
    pixels=[]
    for y in range(h):
        for x in range(w):
            rgb=((seed*17+x*11+y*3)%256,(seed*5+x*7+y*13)%256,(seed*29+x*2+y*19)%256)
            pixels.append(rgb+((seed+x*13+y*17)%256,) if mode=="RGBA" else rgb)
    image.putdata(pixels)
    return image

cases=[
    ("simple-lossy.webp",13,9,1,"RGB",{}),
    ("simple-lossless.webp",17,11,2,"RGBA",{"lossless":True}),
    ("extended-alpha.webp",16,8,3,"RGBA",{}),
    ("extended-metadata.webp",19,7,4,"RGB",{"lossless":True,"xmp":b"<metadata>original fixture</metadata>"}),
    ("aligned.webp",32,16,5,"RGB",{"lossless":True}),
]
for name,w,h,seed,mode,flags in cases:
    if name.startswith("extended-metadata"):
        exif=Image.Exif();exif[274]=6
        flags=dict(flags,exif=exif.tobytes())
    target=output/name
    if target.exists(): raise FileExistsError(target)
    texture(w,h,seed,mode).save(target,format="WEBP",quality=85,**flags)
    with Image.open(target) as im:
        im.load()
        assert im.size==(w,h) and not im.is_animated
    print(name,w,h,target.stat().st_size,target.read_bytes()[12:16].decode("ascii"))

frames=[texture(8,8,8+i,"RGBA") for i in range(3)]
target=output/"animated.webp"
if target.exists(): raise FileExistsError(target)
frames[0].save(target,format="WEBP",save_all=True,append_images=frames[1:],duration=[100,120,140],loop=0,lossless=True)
with Image.open(target) as im:
    assert im.is_animated and im.n_frames==3 and im.size==(8,8)
    for i in range(im.n_frames): im.seek(i);im.load()
print("animated.webp",8,8,target.stat().st_size,target.read_bytes()[12:16].decode("ascii"))
