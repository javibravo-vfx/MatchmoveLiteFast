"""Build release ZIP with a fixed unversioned root and generated icon."""
from pathlib import Path
import subprocess
import sys
import zipfile
import shutil
import importlib.metadata
from mlf import __version__
from mlf.update import APP, extract
from PIL import Image

root=Path(__file__).resolve().parents[1]
dist=root/"dist"
icon=root/"assets"/"logo.ico"
# Render source raster from a checked-in PNG (ICO generated reproducibly).
with Image.open(root/"assets"/"logo.png") as im:
    im.save(icon,sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
def build(*args):
    subprocess.run([sys.executable,"-m","PyInstaller","--noconfirm","--clean",*args],check=True,cwd=root)
build("--onedir","--windowed","--name",APP,"--icon",str(icon),
      "--add-data",f"{icon};assets","--collect-all","pycolmap",
      "--collect-all","OpenEXR","--hidden-import","PIL._tkinter_finder",
      "mlf/launcher.py")
build("--onefile","--windowed","--name","MatchmoveUpdate","--icon",str(icon),"mlf/update_helper.py")
package=dist/APP
shutil.copy2(dist/"MatchmoveUpdate.exe",package/"MatchmoveUpdate.exe")
notices=package/"_internal"/"third_party_licenses"
notices.mkdir()
for distribution in importlib.metadata.distributions():
    for file in distribution.files or ():
        if ".dist-info" in str(file) and "license" in str(file).lower():
            src=Path(distribution.locate_file(file))
            if src.is_file():
                target=notices/distribution.metadata["Name"]/Path(str(file)).name
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(src,target)
(package/"README.txt").write_text("Matchmove Lite Fast "+__version__+"\n\nExtract this ZIP. Open MatchmoveLiteFast.exe. No installer.\nSettings are stored inside data/. Check for updates in the app.\nThe current prototype uses COLMAP; neural engines are planned.\n",encoding="utf-8")
asset=dist/f"{APP}_{__version__}_Windows_x64_Portable.zip"
with zipfile.ZipFile(asset,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for p in sorted(package.rglob("*")):
        if p.is_file():z.write(p,Path(APP)/p.relative_to(package))
verify_dir=dist/"verify"
extract(asset,verify_dir)
print(asset)
