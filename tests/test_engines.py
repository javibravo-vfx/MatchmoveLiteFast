import hashlib
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
from PIL import Image
import numpy as np
from mlf import engines
from mlf.masks import mask_from_predictions
from mlf.progress import preview_bytes
from mlf.colmap import commands

class EngineTests(unittest.TestCase):
    def test_masks_polarity_and_box_clipping(self):
        logits=np.full((3,251),-10.,np.float32)
        logits[0,1]=10;logits[1,3]=10;logits[2,250]=10
        masks=np.ones((3,8,8),np.float32)
        boxes=np.array([[.25,.5,.2,.4],[.75,.5,.2,.4],[.5,.5,1,1]])
        img=mask_from_predictions(logits,masks,(100,80),boxes)
        a=np.asarray(img)
        self.assertEqual(img.size,(100,80))
        self.assertEqual(a[40,25],0);self.assertEqual(a[40,75],0)
        self.assertEqual(a[3,50],255);self.assertEqual(a[40,50],255)
        self.assertEqual(set(np.unique(a)),{0,255})
        self.assertTrue(np.all(np.asarray(mask_from_predictions(logits[2:],masks[2:],(100,80)))==255))

    def test_colmap_consumes_image_mask(self):
        try:import pycolmap as pc
        except ImportError:self.skipTest("PyCOLMAP unavailable")
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);images=root/"images";images.mkdir();masks=root/"masks";masks.mkdir()
            rng=np.random.default_rng(9)
            rgb=rng.integers(0,256,(256,256,3),dtype=np.uint8)
            Image.fromarray(rgb).save(images/"00000000.png")
            a=np.zeros((256,256),dtype=np.uint8);a[:,128:]=255
            Image.fromarray(a).save(masks/"00000000.png.png")
            opts=pc.ImageReaderOptions();opts.mask_path=masks
            pc.extract_features(root/"database.db",images,reader_options=opts,device=pc.Device.cpu)
            with pc.Database.open(root/"database.db") as db:
                pts=db.read_keypoints(db.read_all_images()[0].image_id)
            self.assertGreater(len(pts),0)
            self.assertTrue(np.all(pts[:,0]>=127))
            blob=preview_bytes(images/"00000000.png",mask_path=masks/"00000000.png.png")
            self.assertTrue(blob.startswith(b"\x89PNG"))

    def test_optional_cuda_archive_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);z=root/"valid.zip";dest=root/"dest";dest.mkdir()
            with zipfile.ZipFile(z,"w") as f:f.writestr("bin/colmap.exe",b"test")
            engines.unpack_cuda(z,dest)
            self.assertTrue((dest/"bin/colmap.exe").is_file())
            bad=root/"bad.zip"
            with zipfile.ZipFile(bad,"w") as f:f.writestr("../escape.exe",b"test")
            with self.assertRaises(ValueError):engines.unpack_cuda(bad,dest)
            self.assertFalse((root/"escape.exe").exists())

    def test_cuda_commands_use_shared_intrinsics(self):
        with tempfile.TemporaryDirectory() as d:
            extract,match,mapper=commands("colmap.exe",Path(d),None,[],True)
            self.assertIn("--ImageReader.single_camera",extract)
            self.assertEqual(match[1],"sequential_matcher")
