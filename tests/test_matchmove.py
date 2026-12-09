"""Matchmove tuning, known lens, keyframes and pipeline exports."""
import math
from pathlib import Path
import tempfile
import unittest
import numpy as np
from mlf.camera import Lens
from mlf.colmap import commands, keyframe_names, MATCHMOVE, Settings
from mlf.plates import highlight_rolloff
from mlf import export


def flag(cmd, name):
    return cmd[cmd.index(name)+1]


class LensTests(unittest.TestCase):
    def test_lens_values(self):
        lens=Lens.from_values((4000,2000),focal_mm=36,sensor_mm=36)
        self.assertAlmostEqual(lens.fx,4000)
        self.assertAlmostEqual(Lens.from_values((1000,500),hfov=90).fx,500)
        self.assertEqual(Lens.from_values((1000,500),fx=777).fx,777)
        self.assertIsNone(Lens.from_values((1000,500)))
        with self.assertRaises(ValueError):Lens.from_values((1000,500),focal_mm=35)
        with self.assertRaises(ValueError):Lens.from_values((1000,500),hfov=180)
        # Overscan: principal point relative to the data window.
        self.assertEqual(list(map(float,lens.params((-100,-50,4200,2100)).split(","))),[4000,2100,1050,0])

    def test_lens_commands_lock_focal_but_solve_distortion(self):
        lens=Lens.from_values((1000,500),fx=800)
        extract,match,mapper=commands("colmap",Path("job"),None,[{"window":[0,0,1000,500]}],True,lens)
        self.assertEqual(flag(extract,"--ImageReader.camera_model"),"SIMPLE_RADIAL")
        self.assertEqual(flag(extract,"--ImageReader.camera_params"),"800.0,500.0,250.0,0.0")
        self.assertEqual(flag(mapper,"--Mapper.ba_refine_focal_length"),"0")
        self.assertEqual(flag(mapper,"--Mapper.ba_refine_extra_params"),"1")


class MatchmoveTests(unittest.TestCase):
    def test_matchmove_thresholds_and_fast_matching(self):
        extract,match,mapper=commands("colmap",Path("job"),None,[],True)
        self.assertEqual(float(flag(mapper,"--Mapper.init_min_tri_angle")),MATCHMOVE["init_min_tri_angle"])
        self.assertLess(float(flag(mapper,"--Mapper.tri_min_angle")),1.5)
        self.assertEqual(flag(extract,"--SiftExtraction.max_num_features"),"4096")
        self.assertNotIn("--SiftMatching.cpu_brute_force_matcher",match)
        _,exact,_=commands("colmap",Path("job"),None,[],True,exact=True)
        self.assertEqual(flag(exact,"--SiftMatching.cpu_brute_force_matcher"),"1")
        with self.assertRaises(ValueError):Settings(quality="ultra")

    def test_keyframes(self):
        for n in (49,240,1000):
            frames=[{"proxy":f"{i:08}.png"} for i in range(n)]
            keys=keyframe_names(frames)
            self.assertEqual(keys[0],frames[0]["proxy"]);self.assertEqual(keys[-1],frames[-1]["proxy"])
            self.assertLessEqual(len(keys),42);self.assertGreaterEqual(len(keys),20)
            self.assertEqual(keys,sorted(set(keys)))

    def test_highlight_rolloff(self):
        x=np.linspace(0,20,2001)
        y=highlight_rolloff(x)
        self.assertTrue(np.all(np.diff(y)>=0));self.assertTrue(np.all(y<1))
        np.testing.assert_allclose(y[x<=.7],x[x<=.7])


class ExportTests(unittest.TestCase):
    def test_axes_and_euler(self):
        # An OpenCV camera at the origin looking down +Z(cv) is Nuke's default camera.
        np.testing.assert_allclose(export.nuke_matrix(np.eye(4)),np.eye(4))
        rng=np.random.default_rng(4)
        for _ in range(50):
            a=rng.uniform(-math.pi,math.pi,3);a[1]/=2.1
            r=export.rotation_xyz(*a)
            np.testing.assert_allclose(export.rotation_xyz(*export.euler_xyz(r)),r,atol=1e-9)
        m=export.max_matrix(np.eye(4))
        np.testing.assert_allclose(m[:3,2],[0,-1,0],atol=1e-12)  # Max camera looks along +Y
        np.testing.assert_allclose(m[:3,1],[0,0,1],atol=1e-12)   # with Z up
        self.assertEqual(export.frame_number("plate.1001.exr",0),1001)
        self.assertEqual(export.frame_number("still.exr",4),5)

    def test_export_files(self):
        with tempfile.TemporaryDirectory() as d:
            job=Path(d)
            frames=[{"proxy":f"{i:08}.png","source":f"shot.{1001+i}.exr","window":[0,0,1920,1080],"display":[1920,1080]} for i in range(3)]
            images=[]
            for i,f in enumerate(frames):
                c2w=np.eye(4);c2w[0,3]=i*.1
                images.append({**f,"camera":{"model":"SIMPLE_RADIAL","width":1920,"height":1080,"params":[1600,960,540,0.01]},"camera_to_world":c2w})
            points=[{"xyz":[0,0,5],"rgb":[255,0,0]},{"xyz":[1,1,6],"rgb":[0,255,0]}]
            info=export.export_all(job,frames,images,points,Lens.from_values((1920,1080),focal_mm=40,sensor_mm=36),job/"plates")
            nk=(job/"camera.nk").read_text()
            self.assertIn("Camera3",nk);self.assertIn("x1003",nk);self.assertIn("focal 30",nk)
            self.assertIn("shot.####.exr",nk);self.assertNotIn("win_translate",nk)
            self.assertEqual(len((job/"camera.chan").read_text().splitlines()),3)
            ms=(job/"camera_3dsmax.ms").read_text()
            self.assertIn("at time 1002",ms);self.assertIn("MLF_Points",ms)
            self.assertEqual((job/"points_yup.obj").read_text().count("\nf "),2)
            self.assertAlmostEqual(info["export_lens"]["hfov"],math.degrees(2*math.atan(1920/3200)),4)


if __name__=="__main__":
    unittest.main()
