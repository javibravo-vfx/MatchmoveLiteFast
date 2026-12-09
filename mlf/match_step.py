"""Feature matching in its own process (see colmap.run_matching)."""
import json
from pathlib import Path
import sys


def main(spec_path):
    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    # A windowed executable has no usable stdout/stderr; log to a file the
    # parent copies into the solve log. faulthandler records native crashes.
    log = open(spec["log"], "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    import faulthandler
    faulthandler.enable(log, all_threads=True)
    import pycolmap as pc
    from .progress import native_logging
    native_logging(pc, spec["job"])
    options = pc.FeatureMatchingOptions()
    options.num_threads = -1
    options.sift.cpu_brute_force_matcher = bool(spec["exact"])
    device = pc.Device.cpu if spec.get("cpu") else pc.Device.auto
    db = spec["db"]
    print(f"Matching ({'exact' if spec['exact'] else 'approximate'}, {spec['kind']})", flush=True)
    if spec["kind"] == "sequential":
        pc.match_sequential(db, matching_options=options, device=device)
    elif spec["kind"] == "exhaustive":
        pc.match_exhaustive(db, matching_options=options, device=device)
    elif spec["kind"] == "pairs":
        pairing = pc.ImportedPairingOptions()
        pairing.match_list_path = spec["pairs"]
        pc.match_image_pairs(db, matching_options=options, pairing_options=pairing, device=device)
    else:
        raise ValueError("Unknown matching kind")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
