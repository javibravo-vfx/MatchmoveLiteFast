"""Exercise the packaged app's temporary update mode and restart on Windows."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from mlf import update

def main():
    if os.name!="nt": raise RuntimeError("Windows only")
    dist=Path("dist").resolve()
    archive=next(dist.glob("MatchmoveLiteFast_*_Windows_x64_Portable.zip"))
    root=Path(tempfile.mkdtemp(prefix="mlf-updater-ci-"))/update.APP
    shutil.copytree(dist/"verify",root)
    (root/"data").mkdir()
    (root/"data"/"settings.json").write_text('{"automatic_updates":false,"plates":"keep-me"}')
    # Mark the installed README so we can distinguish it from the replacement.
    (root/"README.txt").write_text("previous-version")
    stage=root/".mlf-update-ci";stage.mkdir()
    helper=stage/"helper";helper.mkdir()
    shutil.copytree(root/"_internal",helper/"_internal")
    shutil.copy2(root/(update.APP+".exe"),helper/(update.APP+".exe"))
    shutil.copy2(archive,stage/"release.zip")
    digest="sha256:"+hashlib.sha256(archive.read_bytes()).hexdigest()
    # A short-lived parent starts the temporary app, then exits. The helper
    # waits for that parent, applies the ZIP and relaunches the installed app.
    env=dict(os.environ,QT_QPA_PLATFORM="offscreen",PYINSTALLER_RESET_ENVIRONMENT="1")
    code="import os,subprocess,sys; subprocess.Popen([sys.argv[1],'--apply-update',str(os.getpid()),sys.argv[2]],creationflags=0x00000008|0x00000200,close_fds=True)"
    subprocess.run([sys.executable,"-c",code,str(helper/(update.APP+".exe")),digest],env=env,check=True)
    try:
        deadline=time.monotonic()+180
        while stage.exists() and time.monotonic()<deadline:time.sleep(1)
        assert not stage.exists(),"Update or restart cleanup did not finish"
        assert update.backup_valid(root/".previous"),"Missing previous version"
        assert (root/".previous"/"README.txt").read_text()=="previous-version"
        assert (root/"README.txt").read_bytes()==(dist/"verify"/"README.txt").read_bytes()
        assert "keep-me" in (root/"data"/"settings.json").read_text()
        assert not (root/"MatchmoveUpdate.exe").exists()
        print("Packaged self-update, restart, settings and backup verified")
    finally:
        subprocess.run(["taskkill","/F","/IM",update.APP+".exe"],capture_output=True)
        shutil.rmtree(root.parent,ignore_errors=True)

if __name__=="__main__":main()
