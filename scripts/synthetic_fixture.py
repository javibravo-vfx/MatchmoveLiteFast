"""Generate a deterministic multi-depth synthetic test shot."""
import json
from pathlib import Path
import sys
import numpy as np
from PIL import Image

root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
plates=root/"plates";plates.mkdir()
rng=np.random.default_rng(22)
w,h,f=960,640,720
pts=[]
for _ in range(1500):
    z=rng.uniform(4,10)
    x,y=rng.uniform(-4.5,4.5),rng.uniform(-3.5,3.5)
    patch=Image.fromarray(rng.integers(0,256,(13,13,3),dtype=np.uint8)).resize((19,19))
    pts.append((x,y,z,patch))
for i,c in enumerate(np.linspace(-1.6,1.6,10)):
    im=Image.new("RGB",(w,h),(55,55,55))
    for x,y,z,p in sorted(pts,key=lambda t:-t[2]):
        u=int(f*(x-c)/z+w/2);v=int(f*y/z+h/2)
        if 10<u<w-10 and 10<v<h-10:im.paste(p,(u-9,v-9))
    im.save(plates/f"frame.{i+1:04d}.png")
(root/"guide.json").write_text(json.dumps({"reference_image":"frame.0001.png","width":w,"height":h,"fx":f,"fy":f,"camera_to_world":[[1,0,0,-1.6],[0,1,0,0],[0,0,1,0],[0,0,0,1]]}))
