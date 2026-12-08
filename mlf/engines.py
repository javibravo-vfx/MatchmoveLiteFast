"""Pinned, optional resources kept in portable data/ across app updates."""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile
import urllib.request
import urllib.parse
import zipfile

CUDA_URL="https://github.com/colmap/colmap/releases/download/4.2.1/colmap-x64-windows-cuda.zip"
CUDA_SIZE=414666626
CUDA_SHA="e9c5cbd84c2ea986d2e970a2473fc2d2e6b34a2cdcf5d3df2765c319a63af881"
MASK_URL="https://huggingface.co/Xenova/detr-resnet-50-panoptic/resolve/main/onnx/model.onnx"
MASK_SHA="f41a80cd659d1ae2e4981f2423955d983d28657d747e965ddc980b7768042de1"
MASK_SIZE=172282717

def mask_path(data):
    p=Path(data)/"engines"/"detr-panoptic"/"model.onnx"
    return p if p.is_file() and p.stat().st_size==MASK_SIZE else None

def cuda_path(data):
    root=Path(data)/"engines"/"colmap-cuda-4.2.1"
    if not (root/".complete").is_file():return None
    found=list(root.rglob("colmap.exe"))
    return found[0] if len(found)==1 else None

class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urllib.parse.urlsplit(newurl)
        if u.scheme!="https" or u.username or u.password:
            raise ValueError("Unsafe engine download redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def download(url,target,size,digest,notify=lambda *_:None):
    total=0;h=hashlib.sha256()
    opener=urllib.request.build_opener(HTTPSRedirect())
    with opener.open(urllib.request.Request(url,headers={"User-Agent":"MatchmoveLiteFast/Engines"}),timeout=60) as src,target.open("xb") as dest:
        for block in iter(lambda:src.read(1024*1024),b""):
            total+=len(block)
            if total>size:raise ValueError("Engine exceeds expected size")
            h.update(block);dest.write(block);notify(total,size)
    if total!=size or h.hexdigest()!=digest:raise ValueError("Engine SHA-256 or size mismatch")

def unpack_cuda(archive,dest):
    seen=set();total=0
    with zipfile.ZipFile(archive) as z:
        if len(z.infolist())>30000:raise ValueError("Too many CUDA files")
        for info in z.infolist():
            name=info.filename
            parts=name.rstrip("/").split("/")
            if ("\\" in name or ":" in name or any(not p or p in (".","..") or p.endswith((" ",".")) for p in parts)
                    or stat.S_IFMT(info.external_attr>>16) not in (0,stat.S_IFREG,stat.S_IFDIR)):
                raise ValueError("Invalid CUDA archive entry")
            key=name.rstrip("/").casefold()
            if key in seen:raise ValueError("Duplicate CUDA archive entry")
            seen.add(key);total+=info.file_size
            if total>3*1024**3:raise ValueError("CUDA package too large")
            p=dest.joinpath(*parts)
            if info.is_dir():p.mkdir(parents=True,exist_ok=True)
            else:
                p.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as src,p.open("xb") as out:shutil.copyfileobj(src,out)
    if len(list(dest.rglob("colmap.exe")))!=1:raise ValueError("COLMAP executable missing or ambiguous")

def install(data,kind,notify=lambda *_:None):
    root=Path(data)/"engines";root.mkdir(parents=True,exist_ok=True)
    if kind=="cuda":
        current=cuda_path(data);name="colmap-cuda-4.2.1"
    elif kind=="mask":
        current=mask_path(data);name="detr-panoptic"
    else:raise ValueError("Unknown optional engine")
    if current:return current
    dest=root/name
    if dest.exists():raise ValueError(f"Incomplete engine folder: {dest}. Move it aside before retrying.")
    with tempfile.TemporaryDirectory(prefix=".download-",dir=root) as d:
        stage=Path(d);payload=stage/"payload";payload.mkdir()
        if kind=="cuda":
            archive=stage/"cuda.zip"
            download(CUDA_URL,archive,CUDA_SIZE,CUDA_SHA,notify)
            unpack_cuda(archive,payload)
            (payload/".complete").write_text("COLMAP 4.2.1 CUDA\n")
        else:
            download(MASK_URL,payload/"model.onnx",MASK_SIZE,MASK_SHA,notify)
        payload.rename(dest)
    return cuda_path(data) if kind=="cuda" else mask_path(data)
