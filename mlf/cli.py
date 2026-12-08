"""First usable command-line entry point for matchmove jobs."""
import argparse
import json
from pathlib import Path
import sys
from .camera import Guide
from .plates import prepare
from .progress import Progress
from .colmap import solve_external, solve_pycolmap


def export(job, frames, images, points, model, guide, processing=None):
    by_proxy = {f["proxy"]:f for f in frames}
    registered = set()
    for im in images:
        f = by_proxy[im["proxy"]]
        im.update(f)
        im["camera_to_world"] = im["camera_to_world"].tolist()
        registered.add(im["proxy"])
    missing = [f["source"] for f in frames if f["proxy"] not in registered]
    images.sort(key=lambda i: i["proxy"])
    report = {"mode":"guided" if guide else "automatic","engine":"COLMAP",
              "scale":"arbitrary; one camera does not determine metric scale",
              "camera_axes":"OpenCV +X right, +Y down, +Z forward; c2w",
              "intrinsics_space":"data window / proxy pixels; add window x,y offsets for display-window principal point",
              "registered":len(images),"requested":len(frames),"unregistered":missing,
              "sparse_points":len(points),"mean_point_reprojection_error_px":
              sum(p["error"] for p in points)/len(points) if points else None,
              "raw_colmap_model":model.name,
              "raw_model_coordinates":"unaligned solver world; JSON and PLY contain guide alignment if supplied"}
    if processing:report.update(processing)
    (job/"cameras.json").write_text(json.dumps({"report":report,"frames":images},indent=2),encoding="utf-8")
    with (job/"points.ply").open("w",encoding="ascii") as fp:
        fp.write(f"ply\nformat ascii 1.0\nelement vertex {len(points)}\n"
                 "property float x\nproperty float y\nproperty float z\n"
                 "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
        for pt in points:
            fp.write(" ".join(map(str,pt["xyz"]+pt["rgb"]))+"\n")
    print(json.dumps(report,indent=2))
    if missing:
        print("WARNING: partial solve; do not use missing frames as valid camera data.", file=sys.stderr)
    return 2 if missing else 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Local automatic or camera-guided sparse matchmoving")
    p.add_argument("plates",type=Path,help="Folder containing one shot or overlapping stills")
    p.add_argument("output",type=Path,help="New output directory (must not already exist)")
    p.add_argument("--guide",type=Path,help="Optional initial camera JSON")
    p.add_argument("--colmap",help="Optional external COLMAP executable; default uses PyCOLMAP")
    p.add_argument("--cuda-engine",type=Path,help="Official COLMAP CUDA executable for extraction and matching")
    p.add_argument("--mask-model",type=Path,help="Optional DETR panoptic ONNX model")
    p.add_argument("--mask-rotate",action="store_true",help="Rotate 180 degrees only during mask inference")
    p.add_argument("--cpu",action="store_true",help="Force CPU feature extraction and matching with PyCOLMAP")
    p.add_argument("--stills",action="store_true",help="Exhaustive matching for unordered photographs")
    p.add_argument("--step",type=int,default=1,help="Only for exploratory sparse solves; default every frame")
    p.add_argument("--exr-colorspace",choices=["acescg","linear-srgb"],default="acescg")
    p.add_argument("--exposure",type=float,default=0)
    p.add_argument("--selection",type=Path,help="JSON list of selected source filenames")
    a=p.parse_args(argv)
    progress=None
    try:
        guide=Guide.read(a.guide) if a.guide else None
        a.output=a.output.resolve()
        a.output.mkdir(parents=True,exist_ok=False)
        progress=Progress(a.output)
        selection=json.loads(a.selection.read_text(encoding="utf-8")) if a.selection else None
        if selection is not None and (not isinstance(selection,list) or not all(isinstance(n,str) for n in selection)):raise ValueError("Invalid selection")
        frames=prepare(a.plates,a.output/"images",a.exr_colorspace,a.exposure,a.step,selection,progress)
        (a.output/"frames.json").write_text(json.dumps(frames,indent=2),encoding="utf-8")
        if guide:
            if (guide.width,guide.height)!=tuple(frames[0]["display"]):
                raise ValueError("Guide resolution must match plate display window")
            if not any(f["source"]==guide.reference_image for f in frames):
                raise ValueError("Guide reference image does not exist in selected frames")
        mask_dir=None
        if a.mask_model:
            from .masks import generate
            mask_dir=generate(a.output,frames,a.mask_model,a.mask_rotate,progress)
        if a.colmap:
            if mask_dir:raise ValueError("Use the integrated CPU or CUDA engine for masks")
            images,points,model=solve_external(a.colmap,a.output,frames,guide,not a.stills)
        else:
            images,points,model=solve_pycolmap(a.output,frames,guide,not a.stills,a.cpu,progress,mask_dir,a.cuda_engine)
        progress.emit("Exporting",registered=len(images),points=len(points))
        code=export(a.output,frames,images,points,model,guide,{"foreground_masks":bool(mask_dir),"mask_inference_rotated":bool(mask_dir and a.mask_rotate),"feature_engine":"COLMAP CUDA CLI" if a.cuda_engine and not a.cpu and not a.colmap else "External COLMAP" if a.colmap else "PyCOLMAP"})
        progress.emit("Complete",registered=len(images),points=len(points),requested=len(frames),partial=code==2)
        return code
    except (OSError,RuntimeError,ValueError,KeyError) as e:
        if progress:progress.emit("Failed",error=str(e))
        print(f"ERROR: {e}",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
