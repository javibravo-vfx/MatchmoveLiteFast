from contextlib import closing
import json
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from mlf.plates import sequence_from_drop,prepare
from mlf.progress import Progress, Reader, db_stats

class ProgressTests(unittest.TestCase):
    def test_drop_expansion_selection_and_progress(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); plates=p/"plates";plates.mkdir()
            for name in ("shot.0002.png","shot.0001.png","other.0001.png"):
                Image.new("RGB",(32,24)).save(plates/name)
            folder,files=sequence_from_drop([plates/"shot.0002.png"])
            self.assertEqual(folder,plates)
            self.assertEqual([f.name for f in files],["shot.0001.png","shot.0002.png"])
            self.assertEqual(len(sequence_from_drop([plates/"shot.0001.png",plates/"other.0001.png"])[1]),2)
            job=p/"job";job.mkdir();progress=Progress(job)
            frames=prepare(plates,job/"images",selection=[f.name for f in files],progress=progress)
            self.assertEqual(len(frames),2)
            reader=Reader(job);state=reader.poll()
            self.assertEqual((state["done"],state["total"]),(2,2))
            self.assertTrue(state["preview"].startswith(b"\x89PNG"))
            progress.emit("Matching features")
            state=reader.poll()
            self.assertNotIn("done",state)

    def test_db_observed_counts_and_preview(self):
        with tempfile.TemporaryDirectory() as d:
            dbpath=Path(d)/"database.db"
            with closing(sqlite3.connect(dbpath)) as db, db:
                db.executescript("CREATE TABLE images(image_id INTEGER,name TEXT);CREATE TABLE keypoints(image_id INTEGER,rows INTEGER,cols INTEGER,data BLOB);CREATE TABLE matches(pair_id INTEGER);CREATE TABLE two_view_geometries(rows INTEGER);")
                db.execute("INSERT INTO images VALUES (1,'00000000.png')")
                db.execute("INSERT INTO keypoints VALUES (1,1,2,?)",(struct.pack("<ff",3,4),))
                db.execute("INSERT INTO matches VALUES (1)")
                db.execute("INSERT INTO two_view_geometries VALUES (3)")
            s=db_stats(dbpath,True)
            self.assertEqual((s["detected"],s["matched"],s["verified"]),(1,1,1))
            self.assertEqual(s["feature_preview"][2],[(3.0,4.0)])
            # Windows refuses to delete a database with an open connection.
            dbpath.unlink()
            self.assertFalse(dbpath.exists())

if __name__=="__main__":unittest.main()
