import json
import math
from pathlib import Path
import tempfile
import unittest
import numpy as np
from PIL import Image
from mlf.camera import Guide, anchor_transform, colmap_c2w
from mlf.colmap import commands, read_model
from mlf.plates import prepare, linear_proxy


class Tests(unittest.TestCase):
    def test_camera_convention(self):
        m=colmap_c2w([1,0,0,0],[1,2,3])
        np.testing.assert_allclose(m[:3,3],[-1,-2,-3])
        rotated=colmap_c2w([math.sqrt(.5),0,0,math.sqrt(.5)],[0,0,0])
        np.testing.assert_allclose(rotated[:3,:3]@np.array([1,0,0]),[0,-1,0],atol=1e-8)
        target=np.eye(4); target[:3,3]=[5,2,7]
        np.testing.assert_allclose(anchor_transform(m,target)@m,target)

    def test_guide_and_overscan(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"guide.json"
            p.write_text(json.dumps({"reference_image":"a.png","width":1000,"height":500,"horizontal_fov_degrees":90}))
            g=Guide.read(p)
            self.assertAlmostEqual(g.fx,500)
            np.testing.assert_allclose(list(map(float,g.params((-50,-20,1100,540)).split(","))),[500,500,550,270])
            cs=commands("colmap",Path(d),g,[{"window":[-50,-20,1100,540]}])
            self.assertEqual(cs[2][cs[2].index("--Mapper.ba_refine_focal_length")+1],"0")
            self.assertNotIn("--ImageReader.camera_params",commands("colmap",Path(d),None,[{}])[0])

    def test_proxy_order(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); src=root/"source"; src.mkdir()
            for n in [10,1,2]:
                Image.new("RGB",(8,6)).save(src/f"frame.{n}.png")
            frames=prepare(src,root/"images")
            self.assertEqual([x["source"] for x in frames],["frame.1.png","frame.2.png","frame.10.png"])
            self.assertEqual(frames[0]["display"],[8,6])

    def test_colmap_read(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"cameras.txt").write_text("1 PINHOLE 8 6 4 4 4 3\n")
            (p/"images.txt").write_text("# header\n1 1 0 0 0 0 0 0 1 00000000.png\n\n2 1 0 0 0 1 0 0 1 00000001.png\n4 3 1\n")
            (p/"points3D.txt").write_text("1 1 2 3 255 0 0 0.5 2 0\n")
            images,pts=read_model(p)
            self.assertEqual(len(images),2)
            self.assertEqual(images[1]["observations"],1)
            self.assertEqual(pts[0]["error"],.5)

    def test_exr_overscan(self):
        try:
            import OpenEXR
        except ImportError:
            self.skipTest("OpenEXR optional dependency unavailable")
        from mlf.plates import read_plate
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"frame.exr"
            header={"dataWindow":(np.array([-2,-1],np.int32),np.array([7,6],np.int32)),
                    "displayWindow":(np.array([0,0],np.int32),np.array([5,5],np.int32))}
            channels={k:np.ones((8,10),np.float32)*.18 for k in "RGB"}
            with OpenEXR.File(header,channels) as f:
                f.write(str(path))
            rgb,window,display=read_plate(path,"acescg",0)
            self.assertEqual(rgb.shape,(8,10,3))
            self.assertEqual(window,(-2,-1,10,8))
            self.assertEqual(display,(6,6))

    def test_linear_proxy(self):
        # Mid grey is untouched; 1.0 keeps headroom thanks to the highlight rolloff.
        result=linear_proxy(np.array([[[0,.18,1]]]),"linear-srgb",0)
        np.testing.assert_allclose(result,[ [[0,118,237]] ],atol=1)
        bright=linear_proxy(np.array([[[1,2,8]]]),"linear-srgb",0)[0,0]
        self.assertTrue(bright[0]<bright[1]<bright[2]<=255)


if __name__=="__main__":
    unittest.main()
