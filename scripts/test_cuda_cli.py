"""Verify the official Windows CUDA package can run and shares PyCOLMAP's DB.
CI has no NVIDIA GPU: this test deliberately uses the package's CPU path.
"""
import tempfile
from pathlib import Path
import numpy as np
from PIL import Image
import pycolmap as pc
from mlf.engines import install
from mlf.colmap import commands, execute

with tempfile.TemporaryDirectory(prefix="mlf-engine-") as tmp:
    root=Path(tmp)
    exe=install(root/"data","cuda")
    job=root/"job";job.mkdir();images=job/"images";images.mkdir()
    masks=job/"masks";masks.mkdir()
    rgb=np.random.default_rng(17).integers(0,256,(192,256,3),dtype=np.uint8)
    for i in range(3):
        name=f"{i:08}.png"
        Image.fromarray(rgb).save(images/name)
        mask=np.zeros((192,256),dtype=np.uint8);mask[:,128:]=255
        Image.fromarray(mask).save(masks/(name+".png"))
    extract,match,_=commands(str(exe),job,None,[],True)
    extract+=["--FeatureExtraction.use_gpu","0","--ImageReader.mask_path",str(masks)]
    match+=["--FeatureMatching.use_gpu","0","--SiftMatching.cpu_brute_force_matcher","1"]
    with (job/"engine.log").open("w",encoding="utf-8") as log:
        execute(extract,log);execute(match,log)
        pairs=job/"pairs.txt";pairs.write_text("00000000.png 00000002.png\n")
        execute([str(exe),"matches_importer","--database_path",str(job/"database.db"),
                 "--match_list_path",str(pairs),"--match_type","pairs",
                 "--FeatureMatching.use_gpu","0","--SiftMatching.cpu_brute_force_matcher","1"],log)
    with pc.Database.open(job/"database.db") as db:
        frames=db.read_all_images()
        assert len(frames)==3
        for frame in frames:
            pts=db.read_keypoints(frame.image_id)
            assert len(pts)>0 and np.all(pts[:,0]>=127)
print("Official CUDA executable, mask input, matcher and shared database verified (CPU path).")
