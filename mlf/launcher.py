"""Entry point for the portable Windows executable."""
import argparse
from pathlib import Path
import sys


def main():
    if len(sys.argv)>1 and sys.argv[1]=="--apply-update":
        from mlf.update_helper import main as apply
        return apply()
    if len(sys.argv)>1 and sys.argv[1]=="--ui-smoke":
        from mlf.gui import create_window
        app,window=create_window()
        window.show()
        app.processEvents()
        if not window.grab().save(sys.argv[2]):
            raise RuntimeError("Could not capture UI")
        return 0
    if len(sys.argv)>2 and sys.argv[1]=="--match-step":
        from mlf.match_step import main as match
        return match(sys.argv[2])
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        with open(sys.argv[2],"w",encoding="utf-8",buffering=1) as log:
            sys.stdout=sys.stderr=log
            import faulthandler
            faulthandler.enable(log, all_threads=True)
            from mlf.cli import main as solve
            return solve(sys.argv[3:])
    if len(sys.argv)>1 and sys.argv[1]=="--self-test":
        import numpy, PIL, OpenEXR, pycolmap, PySide6, onnxruntime
        from mlf import __version__
        from mlf.camera import Guide
        Path(sys.argv[2]).write_text(__version__,encoding="utf-8")
        return 0
    from mlf.gui import main as gui
    return gui(sys.argv[1:])


if __name__=="__main__":
    sys.exit(main())
