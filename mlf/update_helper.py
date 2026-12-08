"""Windows-only helper executed from staging after the GUI exits."""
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
    stage=Path(sys.executable).parent
    root=stage.parent
    try:
        if not STAGE.fullmatch(stage.name) or len(sys.argv)!=3:
            raise ValueError("Invalid updater launch")
        safe(stage)
        wait_parent(int(sys.argv[1]))
        archive=stage/"release.zip"
        verify(archive,sys.argv[2])
        extract(archive,stage/"new")
        def restart():
            subprocess.Popen([str(root/(APP+".exe")),"--cleanup-stage",stage.name],cwd=root)
        apply(root,stage,restart)
        (stage/"completed").write_text("ok")
    except Exception as e:
        ctypes.windll.user32.MessageBoxW(None,str(e)+"\n\nUpdate was not completed. Check the staging folder.",APP+" — Updates",0x10)
        # Restart the original if rollback succeeded.
        try: subprocess.Popen([str(root/(APP+".exe"))],cwd=root)
        except OSError: pass


if __name__=="__main__":
    main()
