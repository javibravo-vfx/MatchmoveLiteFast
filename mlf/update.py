"""Portable updater. Only official stable release assets are accepted."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

APP = "MatchmoveLiteFast"
REPO = "javibravo-vfx/MatchmoveLiteFast"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
MAX_ZIP = 512 * 1024**2
MAX_EXPANDED = 2 * 1024**3
OWNED = ("_internal", "README.txt", APP+".exe")
HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
STAGE = re.compile(r"^\.mlf-update-[a-z0-9_]+$")
VERSION = re.compile(r"^v?(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$",re.I)


def version(s):
    m=VERSION.fullmatch(s)
    if not m:
        raise ValueError("Invalid release version")
    return tuple(map(int,m.groups()))


def select_release(r, installed):
    tag=r.get("tag_name","")
    if r.get("draft") or r.get("prerelease") or version(tag)<=version(installed):
        return None
    v=tag.removeprefix("v")
    name=f"{APP}_{v}_Windows_x64_Portable.zip"
    url=f"https://github.com/{REPO}/releases/download/v{v}/{name}"
    for a in r.get("assets",[]):
        if a.get("name")==name:
            if (a.get("browser_download_url")!=url or not DIGEST.fullmatch(a.get("digest") or "")
                    or not 0<int(a.get("size",0))<=MAX_ZIP):
                raise ValueError("Invalid official release asset URL, digest or size")
            return {"version":v,"url":url,"size":int(a["size"]),"digest":a["digest"].lower(),
                    "notes":r.get("body","")}
    raise ValueError("Official portable ZIP not found")


def allowed_url(url):
    p=urllib.parse.urlsplit(url)
    return p.scheme=="https" and p.hostname in HOSTS and not p.username and not p.password and p.port is None


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_url(newurl):
            raise ValueError("Unexpected update redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def request(url, timeout):
    if not allowed_url(url):
        raise ValueError("Invalid update URL")
    opener=urllib.request.build_opener(Redirect())
    return opener.open(urllib.request.Request(url,headers={"User-Agent":APP+"/Updater","Accept":"application/vnd.github+json"}),timeout=timeout)


def check(installed):
    with request(API,15) as resp:
        d=resp.read(1024**2+1)
    if len(d)>1024**2:
        raise ValueError("Release metadata too large")
    return select_release(json.loads(d),installed)


def verify(path, digest, expected_size=None):
    if not DIGEST.fullmatch(digest):
        raise ValueError("Invalid SHA-256")
    h=hashlib.sha256()
    total=0
    with open(path,"rb") as f:
        for block in iter(lambda:f.read(1024**2),b""):
            total+=len(block)
            if total>MAX_ZIP:
                raise ValueError("Package exceeds size limit")
            h.update(block)
    if (expected_size is not None and total!=expected_size) or "sha256:"+h.hexdigest()!=digest.lower():
        raise ValueError("Package SHA-256 or size mismatch")


def download(offer,path):
    total=0
    with request(offer["url"],60) as response, open(path,"xb") as f:
        for block in iter(lambda:response.read(1024**2),b""):
            total+=len(block)
            if total>offer["size"]:
                raise ValueError("Download exceeds release size")
            f.write(block)
    verify(path,offer["digest"],offer["size"])


def safe(path):
    """Reject symlinks and Windows junction/reparse points along an existing path."""
    path=Path(path).absolute()
    for p in (path,*path.parents):
        try:
            s=p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(s.st_mode) or getattr(s,"st_file_attributes",0)&0x400:
            raise ValueError(f"Refusing redirected path: {p}")


def relative(name):
    if "\\" in name or ":" in name or "\x00" in name:
        raise ValueError("Invalid archive path")
    parts=name.rstrip("/").split("/")
    if any(not s or s in (".","..") or s.endswith((" ",".")) or
           s.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}
           for s in parts) or parts[0]!=APP:
        raise ValueError(f"Invalid archive entry: {name}")
    if len(parts)==1:
        return None
    if parts[1] not in OWNED or (parts[1]!="_internal" and len(parts)!=2):
        raise ValueError(f"Unexpected package path: {name}")
    return PurePosixPath(*parts[1:])


def extract(archive,dest):
    dest=Path(dest)
    seen=set()
    roots=set()
    expanded=0
    with zipfile.ZipFile(archive) as z:
        if len(z.infolist())>30000:
            raise ValueError("Too many archive entries")
        entries=[]
        for info in z.infolist():
            rel=relative(info.filename)
            if rel is None:
                if not info.is_dir(): raise ValueError("Invalid root item")
                continue
            mode=info.external_attr>>16
            if stat.S_IFMT(mode) not in (0,stat.S_IFREG,stat.S_IFDIR):
                raise ValueError("Non-regular archive entry")
            key=str(rel).casefold()
            if key in seen:
                raise ValueError("Duplicate archive path")
            seen.add(key)
            roots.add(rel.parts[0])
            if info.is_dir() and rel.parts[0]!="_internal":
                raise ValueError("Expected package file")
            if not info.is_dir() and len(rel.parts)==1 and rel.parts[0]=="_internal":
                raise ValueError("Expected runtime directory")
            expanded+=info.file_size
            if expanded>MAX_EXPANDED:
                raise ValueError("Expanded package exceeds limit")
            entries.append((rel,info))
        if roots!=set(OWNED) or not any(len(rel.parts)>1 and not i.is_dir() for rel,i in entries):
            raise ValueError("Incomplete portable package")
        dest.mkdir()
        for rel,info in entries:
            p=dest.joinpath(*rel.parts)
            if info.is_dir():
                p.mkdir(parents=True,exist_ok=True)
            else:
                p.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as src,p.open("xb") as out:
                    shutil.copyfileobj(src,out)


def validate_tree(root):
    safe(root)
    if root.exists():
        for p in root.rglob("*"):
            safe(p)


def backup_valid(backup):
    validate_tree(backup)
    return (backup.is_dir() and (backup/".mlf-backup").is_file()
            and (backup/".mlf-backup").read_text()=="MatchmoveLiteFast backup\n"
            and {p.name for p in backup.iterdir()}==set(OWNED)|{".mlf-backup"})


def apply(root,stage,restart):
    """Move only application-owned paths. Restore all old files on failure."""
    root,stage=Path(root),Path(stage)
    safe(root);safe(stage)
    new=stage/"new"; backup=stage/"backup"; previous=root/".previous"
    validate_tree(new)
    for name in OWNED:
        validate_tree(root/name)
        if not (root/name).exists() or not (new/name).exists():
            raise ValueError(f"Missing owned file: {name}")
    if previous.exists() and not backup_valid(previous):
        raise ValueError("Existing .previous folder is not an updater backup")
    backup.mkdir()
    moves=[]
    try:
        for name in OWNED:
            (root/name).rename(backup/name)
            moves.append([name,False])
            (new/name).rename(root/name)
            moves[-1][1]=True
        (backup/".mlf-backup").write_text("MatchmoveLiteFast backup\n")
        if previous.exists():
            previous.rename(stage/"older")
        backup.rename(previous)
        restart()
    except Exception:
        if not backup.exists() and previous.exists():
            previous.rename(backup)
        for name,installed in reversed(moves):
            if installed:
                (root/name).rename(new/name)
            (backup/name).rename(root/name)
        if (stage/"older").exists():
            (stage/"older").rename(previous)
        raise
    if (stage/"older").exists() and backup_valid(stage/"older"):
        try: shutil.rmtree(stage/"older")
        except OSError: pass


def prepare(root,offer):
    root=Path(root)
    safe(root)
    stage=Path(tempfile.mkdtemp(prefix=".mlf-update-",dir=root))
    try:
        download(offer,stage/"release.zip")
        # Like Photo Lite Fast: run a temporary copy of the installed app.
        # PyInstaller onedir also needs its runtime beside that copy.
        helper=stage/"helper"
        helper.mkdir()
        validate_tree(root/"_internal")
        safe(root/(APP+".exe"))
        shutil.copytree(root/"_internal",helper/"_internal")
        shutil.copy2(root/(APP+".exe"),helper/(APP+".exe"))
        return stage
    except Exception:
        shutil.rmtree(stage)
        raise


def launch_helper(root,stage,offer):
    env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(stage/"helper"/(APP+".exe")),"--apply-update",str(os.getpid()),offer["digest"]],
                     cwd=str(stage/"helper"),env=env,creationflags=0x00000008|0x00000200,close_fds=True)


def cleanup(root,stage_name):
    if not STAGE.fullmatch(stage_name):
        return
    stage=Path(root)/stage_name
    for _ in range(40):
        if not (stage/"completed").is_file():
            time.sleep(.25)
            continue
        try:
            validate_tree(stage)
            shutil.rmtree(stage)
            return
        except OSError:
            time.sleep(.25)
