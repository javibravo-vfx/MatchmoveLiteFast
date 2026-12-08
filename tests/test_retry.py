"""The recovery path must reuse features and never invent a static-camera solve."""
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import Mock
from PIL import Image
import numpy as np
from mlf.colmap import wide_baseline_pairs, usable_models

class RetryTests(unittest.TestCase):
    def test_wide_pairs_are_bounded_and_nonlocal(self):
        for n in (2,10,15,50,2000):
            frames=[{"proxy":f"{i:08}.png"} for i in range(n)]
            pairs=wide_baseline_pairs(frames)
            self.assertEqual(len(pairs),len(set(pairs)))
            self.assertLessEqual(len(pairs),300)
            for a,b in pairs:
                self.assertGreater(int(b[:-4])-int(a[:-4]),10)
            if n>11:
                self.assertIn((frames[0]["proxy"],frames[-1]["proxy"]),pairs)

    def test_no_usable_model(self):
        self.assertFalse(usable_models({}))
        model=Mock()
        model.num_reg_images.return_value=2
        model.num_points3D.return_value=0
        self.assertFalse(usable_models({0:model}))
        model.num_points3D.return_value=42
        self.assertTrue(usable_models({0:model}))

    def test_static_sequence_retry_does_not_export_fake_cameras(self):
        try:import pycolmap
        except ImportError:self.skipTest("PyCOLMAP unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            plates=root/"plates";plates.mkdir()
            rgb=np.random.default_rng(11).integers(0,256,(192,256,3),dtype=np.uint8)
            for i in range(15):Image.fromarray(rgb).save(plates/f"{i:04}.png")
            job=root/"job"
            result=subprocess.run([sys.executable,"-m","mlf.cli",str(plates),str(job),"--cpu"],capture_output=True,text=True,timeout=120)
            self.assertEqual(result.returncode,1,result.stdout+result.stderr)
            diagnostics=json.loads((job/"solve_diagnostics.json").read_text())
            self.assertFalse(diagnostics["reconstructed"])
            self.assertIn("retry",diagnostics)
            self.assertGreater(diagnostics["retry"]["matched_pairs"],diagnostics["initial"]["matched_pairs"])
            self.assertFalse((job/"cameras.json").exists())
            events=[json.loads(line) for line in (job/"progress.jsonl").read_text().splitlines()]
            self.assertIn("Wide-baseline retry",[event.get("attempt") for event in events])
            self.assertEqual(events[-1]["stage"],"Failed")
