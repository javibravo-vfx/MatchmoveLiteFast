"""Windows-only helper executed from staging after the GUI exits."""
import os
import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
from mlf.update import APP,STAGE,apply,extract,verify,safe


def wait_parent(pid):
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    h=kernel.OpenProcess(0x00100000,False,pid)
    if not h:
        if ctypes.get_last_error()==87:
            return
        raise OSError("Could not open parent process")
    try:
        if kernel.WaitForSingleObject(h,120000)!=0:
            raise RuntimeError("Previous application did not close")
    finally:
        kernel.CloseHandle(h)


def main():
    helper=Path(sys.executable).parent
    stage=helper.parent
    root=stage.parent
    env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1")
    if helper.name!="helper" or not STAGE.fullmatch(stage.name) or len(sys.argv)!=4:
        return 1
    try:
        safe(stage)
        wait_parent(int(sys.argv[2]))
        archive=stage/"release.zip"
        verify(archive,sys.argv[3])
        extract(archive,stage/"new")
        def restart():
            subprocess.Popen([str(root/(APP+".exe")),"--cleanup-stage",stage.name],cwd=root,env=env)
        apply(root,stage,restart)
        (stage/"completed").write_text("ok")
    except Exception as e:
        ctypes.windll.user32.MessageBoxW(None,str(e)+"\n\nUpdate was not completed. Check the staging folder.",APP+" — Updates",0x10)
        # Restart the original if rollback succeeded.
        try: subprocess.Popen([str(root/(APP+".exe"))],cwd=root,env=env)
        except OSError: pass


if __name__=="__main__":
    main()
