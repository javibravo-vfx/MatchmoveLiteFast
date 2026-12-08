"""Observed solver progress and small diagnostic preview. No estimated percentages."""
from contextlib import closing
import io
import json
from pathlib import Path
import re
import sqlite3
import struct
import time

STAGES=("Preparing plates","Masking foreground","Extracting features","Matching features","Solving cameras","Exporting")


class Progress:
    def __init__(self,job):
        self.job=Path(job)
        self.path=self.job/"progress.jsonl"
    def emit(self,stage,**values):
        # Telemetry failure must not abort a solve.
        try:
            with self.path.open("a",encoding="utf-8") as f:
                f.write(json.dumps({"stage":stage,"time":time.time(),**values})+"\n")
        except OSError:pass


def native_logging(pc,job):
    # Native C++ messages bypass Python sys.stdout/stderr in a windowed EXE.
    try:
        pc.logging.set_log_destination(pc.logging.INFO,str(Path(job)/"colmap-info-"))
        pc.logging.alsologtostderr=False
    except (AttributeError,RuntimeError): pass


def db_stats(path, with_preview=False):
    """Read only committed rows; do not interfere with COLMAP's transactions."""
    if not path.is_file():return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.05)) as db:
            db.execute("PRAGMA query_only=ON")
            d={}
            for key,sql in (("detected","SELECT count(*) FROM keypoints"),
                            ("matched","SELECT count(*) FROM matches"),
                            ("verified","SELECT count(*) FROM two_view_geometries WHERE rows>0")):
                try:d[key]=db.execute(sql).fetchone()[0]
                except sqlite3.Error:pass
            if with_preview:
                try:
                    row=db.execute("SELECT images.name,keypoints.rows,keypoints.cols,keypoints.data FROM keypoints JOIN images USING(image_id) ORDER BY keypoints.image_id DESC LIMIT 1").fetchone()
                    if row:
                        name,n,cols,blob=row
                        if cols>=2 and blob and len(blob)==n*cols*4:
                            step=max(1,(n+1499)//1500)
                            d["feature_preview"]=(name,n,[struct.unpack_from("<ff",blob,i*cols*4) for i in range(0,n,step)])
                except sqlite3.Error:pass
            return d
    except (OSError,sqlite3.Error):return {}


def matching_diagnostics(path):
    """Snapshot real database counts after matching; not a camera-quality score."""
    result={}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
            result["images"]=db.execute("SELECT count(*) FROM images").fetchone()[0]
            result["images_with_features"]=db.execute("SELECT count(*) FROM keypoints WHERE rows>0").fetchone()[0]
            result["matched_pairs"]=db.execute("SELECT count(*) FROM matches").fetchone()[0]
            values=db.execute("SELECT count(*), coalesce(max(rows),0), coalesce(sum(rows>=50),0), coalesce(sum(rows>=100),0) FROM two_view_geometries WHERE rows>0").fetchone()
            result.update(zip(("verified_pairs","max_inliers","pairs_with_50_inliers","pairs_with_100_inliers"),values))
            names={0:"undefined",1:"degenerate",2:"calibrated",3:"uncalibrated",4:"planar",5:"panoramic",6:"planar_or_panoramic",7:"watermark",8:"multiple",9:"calibrated_rig"}
            result["geometry_config_counts"]={names.get(k,str(k)):v for k,v in db.execute("SELECT config,count(*) FROM two_view_geometries WHERE rows>0 GROUP BY config")}
    except (sqlite3.Error,OSError):pass
    return result


def preview_bytes(path,points=(),mask_path=None):
    from PIL import Image, ImageDraw, ImageOps
    with Image.open(path) as im:
        w,h=im.size
        im.thumbnail((960,600))
        im=im.convert("RGB")
        if mask_path and mask_path.is_file():
            with Image.open(mask_path) as mask:
                alpha=ImageOps.invert(mask.convert("L").resize(im.size,Image.Resampling.NEAREST)).point(lambda v:round(v*.42))
                im.paste(Image.new("RGB",im.size,"#f24c43"),(0,0),alpha)
        if points:
            draw=ImageDraw.Draw(im);sx=im.width/w;sy=im.height/h
            for x,y in points:
                x,y=x*sx,y*sy
                if 0<=x<im.width and 0<=y<im.height:
                    draw.ellipse((x-2,y-2,x+2,y+2),outline="#24c7e6",width=1)
        out=io.BytesIO();im.save(out,"PNG");return out.getvalue()


class Reader:
    def __init__(self,job):
        self.job=Path(job);self.offsets={};self.state={};self.last_preview=None
    def lines(self,path):
        try:
            with path.open("rb") as f:
                f.seek(self.offsets.get(path,0));data=f.read(256*1024)
                end=data.rfind(b"\n")
                if end<0:return []
                self.offsets[path]=f.tell()-len(data)+end+1
                return data[:end+1].decode("utf-8","replace").splitlines()
        except OSError:return []
    def poll(self):
        for l in self.lines(self.job/"progress.jsonl"):
            try:
                e=json.loads(l)
                if e.get("stage")!=self.state.get("stage"):
                    self.state.pop("done",None);self.state.pop("total",None)
                self.state.update(e)
            except (ValueError,TypeError):pass
        native=[]
        for p in sorted(self.job.glob("colmap-info-*")):
            native.extend(self.lines(p))
        for l in native:
            m=re.search(r"Processed file \[(\d+)/(\d+)\]",l)
            if m and self.state.get("stage")=="Extracting features":
                self.state.update(done=int(m[1]),total=int(m[2]))
            if "] " in l:self.state["activity"]=l.split("] ",1)[1].strip()
        state=self.state.copy()
        stage=state.get("stage")
        if stage in ("Extracting features","Matching features","Solving cameras","Exporting","Complete"):
            state.update(db_stats(self.job/"database.db",True))
            if stage=="Extracting features" and "detected" in state:state["done"]=max(state.get("done",0),state["detected"])
        feature=state.pop("feature_preview",None)
        name=state.get("proxy");points=();n=None
        if feature and stage!="Preparing plates":
            name,n,points=feature
        mask_path=self.job/"masks"/(Path(name).name+".png") if name else None
        masked=bool(mask_path and mask_path.is_file())
        key=(name,n,masked)
        if name and key!=self.last_preview:
            try:
                state["preview"]=preview_bytes(self.job/"images"/Path(name).name,points,mask_path)
                state["preview_label"]=f"{name} · {n:,} detected points (sampled overlay)" if n is not None else name
                if masked:state["preview_label"]+=" · red = excluded"
                self.last_preview=key
            except (OSError,ValueError):pass
        state["native_log"]="\n".join(native)
        return state
