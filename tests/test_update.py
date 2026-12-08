import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from mlf import update


def fixture(root, label):
    for name in update.OWNED:
        p=root/name
        if name=="_internal":
            p.mkdir(parents=True)
            (p/"runtime.dll").write_text(label)
        else:
            p.write_text(label)


class UpdateTests(unittest.TestCase):
    def test_official_release(self):
        v="0.1.2"
        name=f"{update.APP}_{v}_Windows_x64_Portable.zip"
        r={"tag_name":"v"+v,"assets":[{"name":name,"browser_download_url":f"https://github.com/{update.REPO}/releases/download/v{v}/{name}","digest":"sha256:"+"0"*64,"size":1}]}
        self.assertEqual(update.select_release(r,"0.1.1")["version"],v)
        self.assertIsNone(update.select_release(r,v))
        r["assets"][0]["browser_download_url"]="https://evil.example/file.zip"
        with self.assertRaises(ValueError):update.select_release(r,"0.1.1")

    def test_zip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);archive=p/"test.zip"
            with zipfile.ZipFile(archive,"w") as z:
                for n in update.OWNED:
                    name=n+"/runtime.dll" if n=="_internal" else n
                    z.writestr(update.APP+"/"+name,"data")
            update.extract(archive,p/"out")
            digest="sha256:"+hashlib.sha256(archive.read_bytes()).hexdigest()
            update.verify(archive,digest,archive.stat().st_size)
            with self.assertRaises(ValueError):update.verify(archive,"sha256:"+"0"*64)
            with zipfile.ZipFile(archive,"a") as z:z.writestr(update.APP+"/_internal/../../data/file","bad")
            with self.assertRaises(ValueError):update.extract(archive,p/"invalid")
            self.assertFalse((p/"invalid").exists())

    def test_preserve_data_and_one_backup(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fixture(root,"old")
            (root/"data").mkdir();(root/"data"/"settings.json").write_text("keep")
            for version in ["new","newer"]:
                stage=root/(".mlf-update-"+version);stage.mkdir()
                (stage/"new").mkdir();fixture(stage/"new",version)
                update.apply(root,stage,lambda:None)
                self.assertFalse((stage/"older").exists())
                self.assertTrue(update.backup_valid(root/".previous"))
            self.assertEqual((root/".previous"/"README.txt").read_text(),"new")
            self.assertEqual((root/"README.txt").read_text(),"newer")
            self.assertEqual((root/"data"/"settings.json").read_text(),"keep")

    def test_prepare_copies_own_executable(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fixture(root,"installed")
            def fake_download(offer,path):path.write_text("archive")
            with patch.object(update,"download",fake_download):
                stage=update.prepare(root,{})
            helper=stage/"helper"
            self.assertEqual((helper/(update.APP+".exe")).read_text(),"installed")
            self.assertEqual((helper/"_internal"/"runtime.dll").read_text(),"installed")
            self.assertFalse((root/"MatchmoveUpdate.exe").exists())
            self.assertEqual((stage/"release.zip").read_text(),"archive")

    def test_rollback_on_restart_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fixture(root,"old")
            stage=root/".mlf-update-test";stage.mkdir()
            (stage/"new").mkdir();fixture(stage/"new","new")
            def fail():raise OSError("restart failed")
            with self.assertRaises(OSError):update.apply(root,stage,fail)
            for n in update.OWNED:
                p=root/n
                self.assertEqual((p/"runtime.dll" if n=="_internal" else p).read_text(),"old")
            self.assertFalse((root/".previous").exists())

if __name__=="__main__":unittest.main()
