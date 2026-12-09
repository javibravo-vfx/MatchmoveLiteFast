"""Command-line entry point for matchmove jobs."""
import argparse
import json
from pathlib import Path
import sys
from .camera import Guide, Lens
from .plates import prepare
from .progress import Progress
from .colmap import solve_external, solve_pycolmap, Settings, QUALITY


def export(job, frames, images, points, model, guide, processing=None, lens=None, plates=None, review=True):
    by_proxy = {f["proxy"]: f for f in frames}
    registered = set()
    for im in images:
        f = by_proxy[im["proxy"]]
        im.update(f)
        registered.add(im["proxy"])
    missing = [f["source"] for f in frames if f["proxy"] not in registered]
    images.sort(key=lambda i: i["proxy"])
    report = {"mode": "guided" if guide else "automatic", "engine": "COLMAP",
              "scale": "arbitrary; one camera does not determine metric scale",
              "camera_axes": "OpenCV +X right, +Y down, +Z forward; c2w",
              "intrinsics_space": "data window / proxy pixels; add window x,y offsets for display-window principal point",
              "registered": len(images), "requested": len(frames), "unregistered": missing,
              "sparse_points": len(points), "mean_point_reprojection_error_px":
              sum(p["error"] for p in points) / len(points) if points else None,
              "raw_colmap_model": model.name,
              "raw_model_coordinates": "unaligned solver world; JSON and PLY contain guide alignment if supplied"}
    if lens is not None and guide is None:
        report["known_lens"] = {"fx_px": lens.fx, "focal_mm": lens.focal_mm, "sensor_mm": lens.sensor_mm,
                                "focal_locked": not lens.refine}
    if processing:
        report.update(processing)
    # Per-frame validation (errors are independent of the guide alignment).
    try:
        from .review import write_review
        stats = write_review(job, model, frames, review)
        for im in images:
            im.update(stats.get(im["proxy"], {}))
        errs = [(s["reprojection_error_px"], name) for name, s in stats.items() if s["reprojection_error_px"] is not None]
        if errs:
            worst = max(errs)
            report["worst_frame"] = {"source": by_proxy[worst[1]]["source"], "proxy": worst[1],
                                     "mean_reprojection_error_px": worst[0]}
            report["review"] = "review/*.jpg (cyan = tracked feature, yellow = reprojection residual x4) and review/errors.csv"
    except Exception as e:  # validation must never discard a finished solve
        report["review_error"] = str(e)
    try:
        from .export import export_all
        report.update(export_all(job, frames, images, points, lens if guide is None else None, plates))
    except Exception as e:
        report["export_error"] = str(e)
    for im in images:
        im["camera_to_world"] = im["camera_to_world"].tolist() if hasattr(im["camera_to_world"], "tolist") else im["camera_to_world"]
    (job / "cameras.json").write_text(json.dumps({"report": report, "frames": images}, indent=2), encoding="utf-8")
    with (job / "points.ply").open("w", encoding="ascii") as fp:
        fp.write(f"ply\nformat ascii 1.0\nelement vertex {len(points)}\n"
                 "property float x\nproperty float y\nproperty float z\n"
                 "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n")
        for pt in points:
            fp.write(" ".join(map(str, pt["xyz"] + pt["rgb"])) + "\n")
    print(json.dumps(report, indent=2))
    if missing:
        print("WARNING: partial solve; do not use missing frames as valid camera data.", file=sys.stderr)
    return 2 if missing else 0


def exposure_value(text):
    if str(text).lower() == "auto":
        return "auto"
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("exposure must be a number of stops or 'auto'")


def main(argv=None):
    p = argparse.ArgumentParser(description="Local automatic or camera-guided sparse matchmoving")
    p.add_argument("plates", type=Path, help="Folder containing one shot or overlapping stills")
    p.add_argument("output", type=Path, help="New output directory (must not already exist)")
    p.add_argument("--guide", type=Path, help="Optional initial camera JSON")
    p.add_argument("--colmap", help="Optional external COLMAP executable; default uses PyCOLMAP")
    p.add_argument("--cuda-engine", type=Path, help="Official COLMAP CUDA executable for extraction and matching")
    p.add_argument("--mask-model", type=Path, help="Optional DETR panoptic ONNX model")
    p.add_argument("--mask-rotate", action="store_true", help="Rotate 180 degrees only during mask inference")
    p.add_argument("--cpu", action="store_true", help="Force CPU feature extraction and matching with PyCOLMAP")
    p.add_argument("--stills", action="store_true", help="Exhaustive matching for unordered photographs")
    p.add_argument("--step", type=int, default=1, help="Only for exploratory sparse solves; default every frame")
    p.add_argument("--exr-colorspace", choices=["acescg", "linear-srgb"], default="acescg")
    p.add_argument("--exposure", type=exposure_value, default=0, help="Proxy exposure in stops, or 'auto' (EXR)")
    p.add_argument("--selection", type=Path, help="JSON list of selected source filenames")
    p.add_argument("--quality", choices=list(QUALITY), default="balanced",
                   help="Feature density: fast, balanced (default) or high")
    p.add_argument("--exact-matching", action="store_true",
                   help="Exact brute-force CPU matching (slow); default fast matching falls back to exact if it fails")
    p.add_argument("--solver", choices=["incremental", "global"], default="incremental",
                   help="Incremental (robust, default) or global (faster on long shots)")
    p.add_argument("--no-keyframes", action="store_true", help="Solve every frame at once instead of keyframes first")
    lens = p.add_argument_group("known lens (Automatic Solve)")
    lens.add_argument("--focal-mm", type=float, help="Focal length in mm (with --sensor-mm)")
    lens.add_argument("--sensor-mm", type=float, help="Film back width in mm covered by the display window")
    lens.add_argument("--hfov", type=float, help="Horizontal field of view in degrees")
    lens.add_argument("--fx", type=float, help="Focal length in display-window pixels")
    lens.add_argument("--refine-lens", action="store_true", help="Use the lens as a starting value instead of locking it")
    p.add_argument("--no-review", action="store_true", help="Skip review overlay images (errors are still reported)")
    a = p.parse_args(argv)
    progress = None
    try:
        guide = Guide.read(a.guide) if a.guide else None
        lens_given = any(v is not None for v in (a.focal_mm, a.sensor_mm, a.hfov, a.fx))
        if guide and lens_given:
            print("Guide camera supplied: ignoring known-lens options", flush=True)
        a.output = a.output.resolve()
        a.output.mkdir(parents=True, exist_ok=False)
        progress = Progress(a.output)
        selection = json.loads(a.selection.read_text(encoding="utf-8")) if a.selection else None
        if selection is not None and (not isinstance(selection, list) or not all(isinstance(n, str) for n in selection)):
            raise ValueError("Invalid selection")
        frames = prepare(a.plates, a.output / "images", a.exr_colorspace, a.exposure, a.step, selection, progress)
        (a.output / "frames.json").write_text(json.dumps(frames, indent=2), encoding="utf-8")
        if guide:
            if (guide.width, guide.height) != tuple(frames[0]["display"]):
                raise ValueError("Guide resolution must match plate display window")
            if not any(f["source"] == guide.reference_image for f in frames):
                raise ValueError("Guide reference image does not exist in selected frames")
        lens_obj = None if guide else Lens.from_values(frames[0]["display"], a.focal_mm, a.sensor_mm, a.hfov, a.fx, a.refine_lens)
        if lens_obj:
            print(f"Known lens: fx = {lens_obj.fx:.2f} px ({'refined' if lens_obj.refine else 'locked'})", flush=True)
        mask_dir = None
        if a.mask_model:
            from .masks import generate
            mask_dir = generate(a.output, frames, a.mask_model, a.mask_rotate, progress)
        settings = Settings(sequential=not a.stills, cpu=a.cpu, quality=a.quality, exact_matching=a.exact_matching,
                            solver=a.solver, keyframes=not a.no_keyframes, lens=lens_obj, mask_dir=mask_dir,
                            cuda_engine=a.cuda_engine)
        if a.colmap:
            if mask_dir:
                raise ValueError("Use the integrated CPU or CUDA engine for masks")
            images, points, model = solve_external(a.colmap, a.output, frames, guide, settings=settings)
        else:
            images, points, model = solve_pycolmap(a.output, frames, guide, progress=progress, settings=settings)
        progress.emit("Exporting", registered=len(images), points=len(points))
        engine = ("COLMAP CUDA CLI" if a.cuda_engine and not a.cpu and not a.colmap
                  else "External COLMAP" if a.colmap else "PyCOLMAP")
        code = export(a.output, frames, images, points, model, guide,
                      {"foreground_masks": bool(mask_dir), "mask_inference_rotated": bool(mask_dir and a.mask_rotate),
                       "feature_engine": engine, "quality": a.quality, "solver": a.solver,
                       "keyframes_first": not a.no_keyframes},
                      lens_obj, a.plates.resolve(), not a.no_review)
        report = json.loads((a.output / "cameras.json").read_text(encoding="utf-8"))["report"]
        worst = report.get("worst_frame") or {}
        progress.emit("Complete", registered=len(images), points=len(points), requested=len(frames), partial=code == 2,
                      worst_source=worst.get("source"), worst_error=worst.get("mean_reprojection_error_px"),
                      mean_error=report.get("mean_point_reprojection_error_px"))
        return code
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        if progress:
            progress.emit("Failed", error=str(e))
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
