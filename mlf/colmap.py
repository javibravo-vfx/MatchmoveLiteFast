"""COLMAP camera solving, tuned for matchmove plates.

Plate sequences have much less parallax between frames than photogrammetry
photos. COLMAP's defaults (16 degree initial pair, 1.5 degree point filter)
reject typical dolly, crane and handheld shots, so this module always uses
matchmove thresholds and falls back to a lower-parallax configuration.
"""
from dataclasses import dataclass
from pathlib import Path
import json
import math
import os
import shutil
import subprocess
import sys
import numpy as np
from .camera import colmap_c2w, anchor_transform

# (max image size for SIFT, max features per image). Keypoints are rescaled
# by COLMAP to full proxy resolution, so intrinsics stay in proxy pixels.
QUALITY = {"fast": (1600, 3000), "balanced": (2400, 4096), "high": (3200, 8192)}
MATCHMOVE = {"init_min_tri_angle": 4.0, "filter_min_tri_angle": 0.5,
             "ba_local_min_tri_angle": 1.5, "tri_min_angle": 0.5}
LOW_PARALLAX = {"init_min_tri_angle": 1.5, "filter_min_tri_angle": 0.3,
                "ba_local_min_tri_angle": 1.0, "tri_min_angle": 0.3,
                "init_max_forward_motion": 0.99}
KEYFRAME_MIN = 48      # longer ordered sequences solve keyframes first
KEYFRAME_TARGET = 40   # approximate keyframe count
BA_GLOBAL_RATIO = 1.25 # global BA when the model grows 25% (COLMAP: 10%); a final global BA always runs
CRASH_FALLBACK = "Approximate matcher stopped unexpectedly; retrying with exact matching"


@dataclass
class Settings:
    sequential: bool = True
    cpu: bool = False
    quality: str = "balanced"
    exact_matching: bool = False
    solver: str = "incremental"
    keyframes: bool = True
    lens: object = None          # camera.Lens
    mask_dir: Path | None = None
    cuda_engine: Path | None = None

    def __post_init__(self):
        if self.quality not in QUALITY:raise ValueError(f"Unknown quality: {self.quality}")
        if self.solver not in ("incremental","global"):raise ValueError(f"Unknown solver: {self.solver}")


def camera_setup(guide, lens, frames):
    """(camera model, params or None, lock focal, refine distortion)."""
    if guide:
        model = "OPENCV" if guide.distortion is not None else "PINHOLE"
        return model, guide.params(frames[0]["window"]) if frames else None, guide.lock_focal, False
    if lens:
        return "SIMPLE_RADIAL", lens.params(frames[0]["window"]) if frames else None, not lens.refine, True
    return "SIMPLE_RADIAL", None, False, True


def mapper_flags(angles):
    flags = []
    for key, value in angles.items():
        name = "Mapper.tri_min_angle" if key == "tri_min_angle" else "Mapper." + key
        flags += ["--" + name, str(value)]
    return flags


def commands(exe, job, guide, frames, sequential=True, lens=None, quality="balanced", exact=False, angles=MATCHMOVE):
    images = job / "images"
    db = job / "database.db"
    sparse = job / "sparse"
    model, params, lock, refine_extra = camera_setup(guide, lens, frames)
    size, features = QUALITY[quality]
    extract = [exe, "feature_extractor", "--database_path", str(db), "--image_path", str(images),
               "--ImageReader.single_camera", "1", "--ImageReader.camera_model", model,
               "--FeatureExtraction.max_image_size", str(size),
               "--SiftExtraction.max_num_features", str(features)]
    mapper = [exe, "mapper", "--database_path", str(db), "--image_path", str(images), "--output_path", str(sparse)]
    mapper += mapper_flags(angles)
    if params:
        extract += ["--ImageReader.camera_params", params]
    if guide or lens:
        mapper += ["--Mapper.ba_refine_focal_length", "0" if lock else "1",
                   "--Mapper.ba_refine_principal_point", "0",
                   "--Mapper.ba_refine_extra_params", "1" if refine_extra else "0"]
    matcher = [exe, "sequential_matcher" if sequential else "exhaustive_matcher", "--database_path", str(db)]
    if exact:
        matcher += ["--SiftMatching.cpu_brute_force_matcher", "1"]
    return [extract, matcher, mapper]


def execute(cmd, log):
    print("Running", cmd[1], flush=True)
    # The frozen application's DLL directory must not shadow COLMAP's DLLs.
    if os.name == "nt" and getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    env = os.environ.copy()
    binary = Path(cmd[0]).resolve().parent
    if os.name == "nt":
        env["PATH"] = str(binary) + os.pathsep + env.get("PATH", "")
        env["QT_PLUGIN_PATH"] = str(binary.parent / "plugins")
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    try:
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace", cwd=str(binary), env=env,
                                 creationflags=0x08000000 if os.name == "nt" else 0)
    finally:
        if os.name == "nt" and getattr(sys, "frozen", False):
            ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))
    with child as p:
        for line in p.stdout:
            print(line, end="", flush=True)
            log.write(line)
            log.flush()
        code = p.wait()
    if code:
        raise RuntimeError(f"COLMAP command {cmd[1]} failed ({code}); see solve.log")


def rows(path):
    return [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def read_model(folder):
    cameras = {}
    for line in rows(folder / "cameras.txt"):
        c, model, w, h, *p = line.split()
        cameras[int(c)] = {"model": model, "width": int(w), "height": int(h), "params": list(map(float, p))}
    lines = (folder / "images.txt").read_text(encoding="utf-8").splitlines()
    images = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        fields = line.split(maxsplit=9)
        if len(fields) != 10:
            raise ValueError("Invalid COLMAP image record")
        image_id, *q, t1, t2, t3, camera_id, name = fields
        # Every image has a second line, even if its observations are empty.
        observations = lines[i].split() if i < len(lines) else []
        i += 1
        images.append({"id": int(image_id), "proxy": name, "camera": cameras[int(camera_id)],
                       "camera_to_world": colmap_c2w(list(map(float, q)), list(map(float, [t1, t2, t3]))),
                       "observations": len(observations) // 3})
    points = []
    for line in rows(folder / "points3D.txt"):
        p = line.split()
        points.append({"xyz": list(map(float, p[1:4])), "rgb": list(map(int, p[4:7])),
                       "error": float(p[7]), "track_length": (len(p) - 8) // 2})
    return images, points


def solve_external(exe, job, frames, guide=None, sequential=True, settings=None):
    s = settings or Settings(sequential=sequential)
    exe = shutil.which(str(exe)) or (str(Path(exe).resolve()) if Path(exe).is_file() else None)
    if not exe:
        raise FileNotFoundError("COLMAP executable not found. Install COLMAP and pass --colmap.")
    sparse = job / "sparse"
    sparse.mkdir()
    with (job / "solve.log").open("w", encoding="utf-8") as log:
        for cmd in commands(exe, job, guide, frames, s.sequential, s.lens, s.quality, s.exact_matching):
            execute(cmd, log)
        candidates = []
        for model in sorted(sparse.iterdir()):
            if not model.is_dir() or not (model / "images.bin").exists():
                continue
            dest = job / ("model_" + model.name)
            dest.mkdir()
            execute([exe, "model_converter", "--input_path", str(model), "--output_path", str(dest), "--output_type", "TXT"], log)
            images, points = read_model(dest)
            candidates.append((images, points, dest))
    return select_model(candidates, frames, guide)


def select_model(candidates, frames, guide):
    if not candidates:
        raise RuntimeError("No camera reconstruction found")
    if guide:
        ref = next(f["proxy"] for f in frames if f["source"] == guide.reference_image)
        candidates = [x for x in candidates if any(im["proxy"] == ref for im in x[0])]
        if not candidates:
            raise RuntimeError("Reference frame was not registered; no guided result exported")
    images, points, model = max(candidates, key=lambda c: (len(c[0]), len(c[1])))
    if guide and guide.camera_to_world is not None:
        refcam = next(x["camera_to_world"] for x in images if x["proxy"] == ref)
        transform = anchor_transform(refcam, guide.camera_to_world)
        for im in images:
            im["camera_to_world"] = transform @ im["camera_to_world"]
        for pt in points:
            pt["xyz"] = (transform @ np.array([*pt["xyz"], 1]))[:3].tolist()
    return images, points, model


def wide_baseline_pairs(frames):
    """A bounded set of nonlocal pairs, in chronological proxy order."""
    n = len(frames)
    # Normal sequential matching includes neighbours and powers of two.
    # Sample other separations, including near the shot's full baseline.
    gaps = sorted({max(11, round((n - 1) * f)) for f in (.25, .4, .55, .7, .85, 1.0)
                   if round((n - 1) * f) > 10})
    pairs = []
    for gap in gaps:
        stride = max(1, (n - gap) // 20)
        for a in sorted(set(range(0, n - gap, stride)) | {n - gap - 1}):
            pairs.append((frames[a]["proxy"], frames[a + gap]["proxy"]))
    return pairs


def keyframe_names(frames, target=KEYFRAME_TARGET):
    """Evenly spaced keyframes, always including the first and last frame."""
    n = len(frames)
    step = max(1, math.ceil((n - 1) / max(1, target - 1)))
    idx = sorted(set(range(0, n, step)) | {n - 1})
    return [frames[i]["proxy"] for i in idx]


def usable_models(models):
    return any(m.num_reg_images() >= 2 and m.num_points3D() > 0 for m in models.values())


def _worker_command():
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "mlf.launcher"]


def run_matching(job, spec, exact, progress=None):
    """Match in a child process so a native crash of the fast approximate
    matcher cannot kill the solve; fall back to exact matching if it dies.
    Pairs already committed to the database are skipped on retry."""
    path = Path(job) / "match_step.json"
    log = Path(job) / "match_step.log"
    for attempt_exact in ([True] if exact else [False, True]):
        start = log.stat().st_size if log.exists() else 0
        path.write_text(json.dumps({**spec, "job": str(job), "log": str(log), "exact": attempt_exact}), encoding="utf-8")
        result = subprocess.run(_worker_command() + ["--match-step", str(path)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                cwd=str(Path(__file__).resolve().parents[1]),
                                creationflags=0x08000000 if os.name == "nt" else 0)
        try:
            with log.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(start)
                print(f.read(), end="", flush=True)
        except OSError:
            pass
        if result.returncode == 0:
            return "exact" if attempt_exact else "approximate"
        if attempt_exact:
            break
        print(f"{CRASH_FALLBACK} (exit {result.returncode})", flush=True)
        if progress:
            progress.emit("Matching features", attempt="Exact matching fallback")
    raise RuntimeError(f"Feature matching failed (exit {result.returncode}); see match_step.log")


def _apply_angles(opts, angles):
    for key, value in angles.items():
        if key == "tri_min_angle":
            opts.triangulation.min_angle = value
        else:
            setattr(opts.mapper, key, value)


def solve_pycolmap(job, frames, guide=None, sequential=True, cpu=False, progress=None, mask_dir=None,
                   cuda_engine=None, settings=None):
    """Feature extraction, matching and camera solve with PyCOLMAP."""
    import pycolmap as pc
    from .progress import native_logging, matching_diagnostics
    s = settings or Settings(sequential=sequential, cpu=cpu, mask_dir=mask_dir, cuda_engine=cuda_engine)
    native_logging(pc, job)
    device = pc.Device.cpu if s.cpu else pc.Device.auto
    device_label = "CPU" if s.cpu or not pc.has_cuda else "CUDA available (auto)"
    db = job / "database.db"
    sparse = job / "sparse"
    sparse.mkdir()
    cuda = Path(s.cuda_engine).resolve() if s.cuda_engine and not s.cpu else None
    if cuda and not cuda.is_file():
        raise RuntimeError("CUDA engine executable missing")
    model_name, params, lock, refine_extra = camera_setup(guide, s.lens, frames)
    size, features = QUALITY[s.quality]
    matching_label = "Sequential" if s.sequential else "Exhaustive"
    if cuda:
        device_label = "CUDA · feature extraction / matching"
    if progress:
        progress.emit("Extracting features", done=0, total=len(frames), device=device_label)
    print(f"Extracting features ({s.quality}: {features} features, {size}px max)", flush=True)
    matcher_used = "CUDA"
    if cuda:
        extract, matcher, _ = commands(str(cuda), job, guide, frames, s.sequential, s.lens, s.quality)
        extract += ["--FeatureExtraction.use_gpu", "1"]
        if s.mask_dir:
            extract += ["--ImageReader.mask_path", str(s.mask_dir)]
        matcher += ["--FeatureMatching.use_gpu", "1"]
        with (job / "colmap-cuda.log").open("w", encoding="utf-8") as log:
            try:
                execute(extract, log)
                if progress:
                    progress.emit("Matching features", requested=len(frames), matching=matching_label)
                execute(matcher, log)
            except (OSError, RuntimeError) as e:
                raise RuntimeError(f"CUDA feature processing failed: {e}. Check colmap-cuda.log or use Force CPU.") from e
    else:
        reader = pc.ImageReaderOptions()
        reader.camera_model = model_name
        if params:
            reader.camera_params = params
        if s.mask_dir:
            reader.mask_path = s.mask_dir
        extraction = pc.FeatureExtractionOptions()
        extraction.max_image_size = size
        extraction.sift.max_num_features = features
        extraction.num_threads = -1
        pc.extract_features(db, job / "images", camera_mode=pc.CameraMode.SINGLE, reader_options=reader,
                            extraction_options=extraction, device=device)
        if progress:
            progress.emit("Matching features", requested=len(frames), matching=matching_label,
                          attempt="Exact matching" if s.exact_matching else "Fast matching")
        print("Matching features", flush=True)
        matcher_used = run_matching(job, {"db": str(db), "kind": "sequential" if s.sequential else "exhaustive",
                                          "cpu": s.cpu}, s.exact_matching, progress)

    camera_ids = None
    if guide and lock:
        with pc.Database.open(db) as database:
            camera_ids = {c.camera_id for c in database.read_all_cameras()}

    def incremental_options(angles, min_size):
        opts = pc.IncrementalPipelineOptions()
        opts.min_model_size = min(10, min_size)
        opts.num_threads = -1
        opts.ba_global_frames_ratio = BA_GLOBAL_RATIO
        opts.ba_global_points_ratio = BA_GLOBAL_RATIO
        _apply_angles(opts, angles)
        if guide or s.lens:
            opts.ba_refine_focal_length = not lock
            opts.ba_refine_principal_point = False
            opts.ba_refine_extra_params = refine_extra
            opts.mapper.abs_pose_refine_focal_length = not lock
            opts.mapper.abs_pose_refine_extra_params = refine_extra
        if camera_ids:
            opts.constant_cameras = camera_ids
        return opts

    count = 0
    def initial():
        nonlocal count
        count = 0
        if progress:progress.emit("Solving cameras", mapping_updates=count)
    def registered():
        nonlocal count
        count += 1
        if progress:progress.emit("Solving cameras", mapping_updates=count)

    def best_model(models):
        good = {i: m for i, m in models.items() if m.num_reg_images() >= 2 and m.num_points3D() > 0}
        return max(good.items(), key=lambda kv: kv[1].num_reg_images()) if good else (None, None)

    def incremental(folder, angles, label):
        nonlocal count
        keys = keyframe_names(frames) if s.keyframes and s.sequential and len(frames) > KEYFRAME_MIN else None
        if keys and guide:
            ref = next(f["proxy"] for f in frames if f["source"] == guide.reference_image)
            keys = sorted(set(keys) | {ref})
        if keys:
            first = folder / "keyframes"
            first.mkdir()
            opts = incremental_options(angles, len(keys))
            opts.image_names = keys
            count = 0
            if progress:progress.emit("Solving cameras", attempt=f"{label} · {len(keys)} keyframes", mapping_updates=0)
            print(f"Solving {len(keys)} keyframes", flush=True)
            models = pc.incremental_mapping(db, job / "images", first, options=opts,
                                            initial_image_pair_callback=initial, next_image_callback=registered)
            idx, model = best_model(models)
            if model is None:
                return models
            seed = folder / "keyframes_seed"
            seed.mkdir()
            model.write(seed)
            opts = incremental_options(angles, len(frames))
            count = model.num_reg_images()
            if progress:progress.emit("Solving cameras", attempt=f"{label} · all frames", mapping_updates=count)
            print("Registering remaining frames", flush=True)
            full = pc.incremental_mapping(db, job / "images", folder / "all", options=opts, input_path=seed,
                                          next_image_callback=registered)
            _, best = best_model(full)
            # Keep the keyframe solve if registering in-betweens failed.
            return full if best is not None and best.num_reg_images() >= model.num_reg_images() else {idx: model}
        if progress:progress.emit("Solving cameras", attempt=label, mapping_updates=0)
        return pc.incremental_mapping(db, job / "images", folder, options=incremental_options(angles, len(frames)),
                                      initial_image_pair_callback=initial, next_image_callback=registered)

    def global_solve(folder, angles, label):
        opts = pc.GlobalPipelineOptions()
        opts.min_model_size = min(10, len(frames))
        opts.mapper.min_tri_angle_deg = angles["tri_min_angle"]
        opts.mapper.retriangulation.min_angle = angles["tri_min_angle"]
        ba = opts.mapper.bundle_adjustment
        ba.refine_focal_length = not lock if (guide or s.lens) else True
        ba.refine_principal_point = False
        ba.refine_extra_params = refine_extra
        if progress:progress.emit("Solving cameras", attempt=f"{label} · global", mapping_updates=None)
        print("Global camera solve", flush=True)
        return pc.global_mapping(db, job / "images", folder, options=opts)

    solve = global_solve if s.solver == "global" else incremental
    solve_device = "CPU · camera solve" if cuda else device_label
    if progress:progress.emit("Solving cameras", attempt="Matchmove", device=solve_device)
    print("Solving cameras", flush=True)
    models = solve(sparse, MATCHMOVE, "Matchmove")
    diagnostics = {"initial": matching_diagnostics(db), "matcher": matcher_used,
                   "solver": s.solver, "quality": s.quality}
    if not usable_models(models) and s.solver == "global":
        # Global SfM needs good relative poses; incremental is the robust fallback.
        print("Global solve found no model; falling back to incremental", flush=True)
        retry = job / "sparse_incremental"
        retry.mkdir()
        models = incremental(retry, MATCHMOVE, "Incremental fallback")
        diagnostics["solver"] = "incremental (global fallback)"
    if not usable_models(models):
        # Never invent cameras. Add more distant views, keep geometric
        # verification, and allow a smaller initial triangulation angle.
        pairs = wide_baseline_pairs(frames) if s.sequential else []
        if pairs:
            pairfile = job / "wide_pairs.txt"
            pairfile.write_text("".join(f"{a} {b}\n" for a, b in pairs), encoding="utf-8")
            if progress:progress.emit("Matching features", attempt="Wide-baseline retry",
                                      matching="Selected wide-baseline", retry_pairs=len(pairs), device=device_label)
            print(f"Retry: checking {len(pairs)} wide-baseline image pairs", flush=True)
            if cuda:
                with (job / "colmap-cuda.log").open("a", encoding="utf-8") as log:
                    execute([str(cuda), "matches_importer", "--database_path", str(db),
                             "--match_list_path", str(pairfile), "--match_type", "pairs",
                             "--FeatureMatching.use_gpu", "1"], log)
            else:
                run_matching(job, {"db": str(db), "kind": "pairs", "pairs": str(pairfile), "cpu": s.cpu},
                             s.exact_matching or matcher_used == "exact", progress)
        diagnostics["retry"] = matching_diagnostics(db)
        retry = job / "sparse_retry"
        retry.mkdir()
        if progress:progress.emit("Solving cameras", attempt="Low-parallax retry", mapping_updates=0, device=solve_device)
        print("Retry: solving with low-parallax thresholds", flush=True)
        models = incremental(retry, LOW_PARALLAX, "Low-parallax retry")
    diagnostics["reconstructed"] = usable_models(models)
    (job / "solve_diagnostics.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")
    if not diagnostics["reconstructed"]:
        stat = diagnostics.get("retry", diagnostics["initial"])
        verified = stat.get("verified_pairs", 0)
        best = stat.get("max_inliers", 0)
        counts = stat.get("geometry_config_counts", {})
        planar = sum(counts.get(k, 0) for k in ("planar", "panoramic", "planar_or_panoramic"))
        hint = ("Most verified pairs are planar or panoramic; translation may be insufficient."
                if verified and planar > verified / 2 else
                "Possible low parallax, moving foreground or weak overlap.")
        raise RuntimeError(f"No valid 3D camera reconstruction. {verified} verified pairs; best pair: {best} inliers. "
                           f"{hint} See solve_diagnostics.json.")
    candidates = []
    for idx, model in models.items():
        if model.num_reg_images() < 2 or not model.num_points3D():
            continue
        dest = job / f"model_{idx}"
        dest.mkdir()
        model.write_text(dest)
        images, points = read_model(dest)
        candidates.append((images, points, dest))
    return select_model(candidates, frames, guide)
