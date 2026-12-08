"""External COLMAP backend; no bundled GPU runtime."""
from pathlib import Path
import json
import shutil
import os
import sys
import subprocess
import numpy as np
from .camera import colmap_c2w, anchor_transform


def commands(exe, job, guide, frames, sequential=True):
    images = job / "images"
    db = job / "database.db"
    sparse = job / "sparse"
    extract = [exe,"feature_extractor","--database_path",str(db),"--image_path",str(images),
               "--ImageReader.single_camera","1","--ImageReader.camera_model",
               ("OPENCV" if guide.distortion is not None else "PINHOLE") if guide else "SIMPLE_RADIAL"]
    mapper = [exe,"mapper","--database_path",str(db),"--image_path",str(images),"--output_path",str(sparse)]
    if guide:
        extract += ["--ImageReader.camera_params",guide.params(frames[0]["window"])]
        mapper += ["--Mapper.ba_refine_focal_length", "0" if guide.lock_focal else "1",
                   "--Mapper.ba_refine_principal_point","0","--Mapper.ba_refine_extra_params","0"]
    matcher = [exe,"sequential_matcher" if sequential else "exhaustive_matcher","--database_path",str(db)]
    return [extract,matcher,mapper]


def execute(cmd, log):
    print("Running",cmd[1],flush=True)
    # The frozen application's DLL directory must not shadow COLMAP's DLLs.
    if os.name=="nt" and getattr(sys,"frozen",False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    env=os.environ.copy()
    binary=Path(cmd[0]).resolve().parent
    if os.name=="nt":
        env["PATH"]=str(binary)+os.pathsep+env.get("PATH","")
        env["QT_PLUGIN_PATH"]=str(binary.parent/"plugins")
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH",None)
    try:
        child=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,
                               encoding="utf-8",errors="replace",cwd=str(binary),env=env,
                               creationflags=0x08000000 if os.name=="nt" else 0)
    finally:
        if os.name=="nt" and getattr(sys,"frozen",False):
            ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))
    with child as p:
        for line in p.stdout:
            print(line,end="",flush=True)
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
    for line in rows(folder/"cameras.txt"):
        c,model,w,h,*p = line.split()
        cameras[int(c)] = {"model":model,"width":int(w),"height":int(h),"params":list(map(float,p))}
    lines = (folder/"images.txt").read_text(encoding="utf-8").splitlines()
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
        image_id,*q,t1,t2,t3,camera_id,name = fields
        # Every image has a second line, even if its observations are empty.
        observations = lines[i].split() if i < len(lines) else []
        i += 1
        images.append({"id":int(image_id),"proxy":name,"camera":cameras[int(camera_id)],
                       "camera_to_world":colmap_c2w(list(map(float,q)),list(map(float,[t1,t2,t3]))),
                       "observations":len(observations)//3})
    points = []
    for line in rows(folder/"points3D.txt"):
        p = line.split()
        points.append({"xyz":list(map(float,p[1:4])),"rgb":list(map(int,p[4:7])),
                       "error":float(p[7]),"track_length":(len(p)-8)//2})
    return images,points


def solve_external(exe, job, frames, guide=None, sequential=True):
    exe = shutil.which(str(exe)) or (str(Path(exe).resolve()) if Path(exe).is_file() else None)
    if not exe:
        raise FileNotFoundError("COLMAP executable not found. Install COLMAP and pass --colmap.")
    sparse = job/"sparse"
    sparse.mkdir()
    with (job/"solve.log").open("w", encoding="utf-8") as log:
        for cmd in commands(exe,job,guide,frames,sequential):
            execute(cmd,log)
        candidates = []
        for model in sorted(sparse.iterdir()):
            if not model.is_dir() or not (model/"images.bin").exists():
                continue
            dest = job/("model_"+model.name)
            dest.mkdir()
            execute([exe,"model_converter","--input_path",str(model),"--output_path",str(dest),"--output_type","TXT"],log)
            images,points = read_model(dest)
            candidates.append((images,points,dest))
    return select_model(candidates, frames, guide)


def select_model(candidates, frames, guide):
    if not candidates:
        raise RuntimeError("No camera reconstruction found")
    if guide:
        ref = next(f["proxy"] for f in frames if f["source"] == guide.reference_image)
        candidates = [x for x in candidates if any(im["proxy"] == ref for im in x[0])]
        if not candidates:
            raise RuntimeError("Reference frame was not registered; no guided result exported")
    images,points,model = max(candidates,key=lambda c:(len(c[0]),len(c[1])))
    if guide and guide.camera_to_world is not None:
        refcam = next(x["camera_to_world"] for x in images if x["proxy"] == ref)
        transform = anchor_transform(refcam,guide.camera_to_world)
        for im in images:
            im["camera_to_world"] = transform @ im["camera_to_world"]
        for pt in points:
            pt["xyz"] = (transform @ np.array([*pt["xyz"],1]))[:3].tolist()
    return images,points,model


def wide_baseline_pairs(frames):
    """A bounded set of nonlocal pairs, in chronological proxy order."""
    n=len(frames)
    # Normal sequential matching includes neighbours and powers of two.
    # Sample other separations, including near the shot's full baseline.
    gaps=sorted({max(11,round((n-1)*f)) for f in (.25,.4,.55,.7,.85,1.0)
                 if round((n-1)*f)>10})
    pairs=[]
    for gap in gaps:
        stride=max(1,(n-gap)//20)
        for a in sorted(set(range(0,n-gap,stride))|{n-gap-1}):
            pairs.append((frames[a]["proxy"],frames[a+gap]["proxy"]))
    return pairs


def usable_models(models):
    return any(m.num_reg_images()>=2 and m.num_points3D()>0 for m in models.values())


def solve_pycolmap(job, frames, guide=None, sequential=True, cpu=False, progress=None, mask_dir=None, cuda_engine=None):
    """Use the Python binding, with CPU fallback when CUDA is not installed."""
    import pycolmap as pc
    from .progress import native_logging, matching_diagnostics
    native_logging(pc,job)
    device = pc.Device.cpu if cpu else pc.Device.auto
    device_label="CPU" if cpu or not pc.has_cuda else "CUDA available (auto)"
    db = job/"database.db"
    sparse = job/"sparse"
    sparse.mkdir()
    cuda_engine=Path(cuda_engine).resolve() if cuda_engine and not cpu else None
    if cuda_engine and not cuda_engine.is_file():raise RuntimeError("CUDA engine executable missing")
    reader = pc.ImageReaderOptions()
    if guide:
        reader.camera_model = "OPENCV" if guide.distortion is not None else "PINHOLE"
        reader.camera_params = guide.params(frames[0]["window"])
    if mask_dir:reader.mask_path=mask_dir
    if cuda_engine:device_label="CUDA · feature extraction / matching"
    if progress:progress.emit("Extracting features",done=0,total=len(frames),device=device_label)
    print("Extracting features", flush=True)
    match = pc.match_sequential if sequential else pc.match_exhaustive
    # Avoid the native approximate CPU matcher on Windows; exact matching is
    # stable and sufficient for sparse shot reconstruction.
    matching = pc.FeatureMatchingOptions()
    matching.num_threads = 4
    if cpu or not pc.has_cuda:
        matching.sift.cpu_brute_force_matcher = True
    if cuda_engine:
        extract,matcher,_=commands(str(cuda_engine),job,guide,frames,sequential)
        extract+=["--FeatureExtraction.use_gpu","1"]
        if mask_dir:extract+=["--ImageReader.mask_path",str(mask_dir)]
        matcher+=["--FeatureMatching.use_gpu","1"]
        with (job/"colmap-cuda.log").open("w",encoding="utf-8") as log:
            try:
                execute(extract,log)
                if progress:progress.emit("Matching features",requested=len(frames),matching="Sequential" if sequential else "Exhaustive")
                execute(matcher,log)
            except (OSError,RuntimeError) as e:
                raise RuntimeError(f"CUDA feature processing failed: {e}. Check colmap-cuda.log or use Force CPU.") from e
    else:
        pc.extract_features(db,job/"images",camera_mode=pc.CameraMode.SINGLE,reader_options=reader,device=device)
        if progress:progress.emit("Matching features",requested=len(frames),matching="Sequential" if sequential else "Exhaustive")
        print("Matching features",flush=True)
        match(db,matching_options=matching,device=device)
    opts = pc.IncrementalPipelineOptions()
    opts.min_model_size = min(10,len(frames))
    if guide:
        opts.ba_refine_focal_length = not guide.lock_focal
        opts.ba_refine_principal_point = False
        opts.ba_refine_extra_params = False
        opts.mapper.abs_pose_refine_focal_length = not guide.lock_focal
        opts.mapper.abs_pose_refine_extra_params = False
        if guide.lock_focal:
            with pc.Database.open(db) as database:
                opts.constant_cameras = {c.camera_id for c in database.read_all_cameras()}
    if progress:progress.emit("Solving cameras",attempt="Standard",device="CPU · camera solve" if cuda_engine else device_label)
    print("Solving cameras", flush=True)
    count=0
    def initial():
        nonlocal count
        count=0
        if progress:progress.emit("Solving cameras",mapping_updates=count)
    def registered():
        nonlocal count
        count+=1
        if progress:progress.emit("Solving cameras",mapping_updates=count)
    def map_once(folder):
        return pc.incremental_mapping(db,job/"images",folder,options=opts,
                                      initial_image_pair_callback=initial,next_image_callback=registered)
    models=map_once(sparse)
    diagnostics={"initial":matching_diagnostics(db)}
    if not usable_models(models) and guide is None:
        # Do not start from scratch or generate fake camera data. Try a bounded
        # set of more distant views and retain geometric verification.
        pairs=wide_baseline_pairs(frames) if sequential else []
        if pairs:
            pairfile=job/"wide_pairs.txt"
            pairfile.write_text("".join(f"{a} {b}\n" for a,b in pairs),encoding="utf-8")
            if progress:progress.emit("Matching features",attempt="Wide-baseline retry",
                                      matching="Selected wide-baseline",retry_pairs=len(pairs),device=device_label)
            print(f"Retry: checking {len(pairs)} wide-baseline image pairs",flush=True)
            pairing=pc.ImportedPairingOptions()
            pairing.match_list_path=pairfile
            if cuda_engine:
                with (job/"colmap-cuda.log").open("a",encoding="utf-8") as log:
                    execute([str(cuda_engine),"matches_importer","--database_path",str(db),
                             "--match_list_path",str(pairfile),"--match_type","pairs",
                             "--FeatureMatching.use_gpu","1"],log)
            else:pc.match_image_pairs(db,matching_options=matching,pairing_options=pairing,device=device)
        diagnostics["retry"]=matching_diagnostics(db)
        # COLMAP's normal initialization already relaxes the inlier and angle
        # thresholds. Permit a smaller baseline while retaining robust geometry
        # and the usual reprojection and triangulation filters.
        opts.mapper.init_min_tri_angle=8.0
        retry=job/"sparse_retry";retry.mkdir()
        count=0
        if progress:progress.emit("Solving cameras",attempt="Low-parallax retry",mapping_updates=0,device="CPU · camera solve" if cuda_engine else device_label)
        print("Retry: solving with a smaller minimum initial triangulation angle",flush=True)
        models=map_once(retry)
    diagnostics["reconstructed"]=usable_models(models)
    (job/"solve_diagnostics.json").write_text(json.dumps(diagnostics,indent=2),encoding="utf-8")
    if not diagnostics["reconstructed"]:
        stat=diagnostics.get("retry",diagnostics["initial"])
        verified=stat.get("verified_pairs",0)
        best=stat.get("max_inliers",0)
        counts=stat.get("geometry_config_counts",{})
        planar=sum(counts.get(k,0) for k in ("planar","panoramic","planar_or_panoramic"))
        hint=("Most verified pairs are planar or panoramic; translation may be insufficient."
              if verified and planar>verified/2 else
              "Possible low parallax, moving foreground or weak overlap.")
        raise RuntimeError(f"No valid 3D camera reconstruction. {verified} verified pairs; best pair: {best} inliers. "
                           f"{hint} See solve_diagnostics.json.")
    candidates=[]
    for idx, model in models.items():
        if model.num_reg_images()<2 or not model.num_points3D():continue
        dest = job/f"model_{idx}"
        dest.mkdir()
        model.write_text(dest)
        images,points=read_model(dest)
        candidates.append((images,points,dest))
    return select_model(candidates,frames,guide)
