"""Per-frame solve validation: reprojection error and visual overlays.

Cyan dots are the tracked 2D features; yellow lines point to where the solved
camera reprojects the corresponding 3D point. Long yellow lines mean a bad
frame. Overlays are small JPEG proxies; plates are never modified."""
import csv
from pathlib import Path
import numpy as np

REVIEW_WIDTH = 1280


def frame_stats(model_dir):
    """{proxy name: (observed Nx2, reprojected Nx2)} for every solved frame."""
    import pycolmap as pc
    rec = pc.Reconstruction(str(model_dir))
    result = {}
    xyz = {pid: p.xyz for pid, p in rec.points3D.items()}
    for image in rec.images.values():
        if not image.has_pose:
            continue
        observed, projected = [], []
        for point in image.points2D:
            if not point.has_point3D():
                continue
            q = image.project_point(xyz[point.point3D_id])
            if q is None:
                continue
            observed.append(point.xy)
            projected.append(q)
        result[image.name] = (np.asarray(observed, float).reshape(-1, 2), np.asarray(projected, float).reshape(-1, 2))
    return result


def summarize(stats):
    out = {}
    for name, (obs, proj) in stats.items():
        err = np.linalg.norm(proj - obs, axis=1) if len(obs) else np.array([])
        out[name] = {"reprojection_error_px": round(float(err.mean()), 4) if err.size else None,
                     "reprojection_error_max_px": round(float(err.max()), 4) if err.size else None,
                     "tracked_points": int(err.size)}
    return out


def draw(image_path, obs, proj, target, gain=4.0):
    from PIL import Image, ImageDraw, ImageEnhance
    with Image.open(image_path) as im:
        w, h = im.size
        im = im.convert("RGB")
        im.thumbnail((REVIEW_WIDTH, REVIEW_WIDTH))
    im = ImageEnhance.Brightness(im).enhance(.6)  # let the overlay read on bright plates
    sx, sy = im.width / w, im.height / h
    d = ImageDraw.Draw(im)
    for (ox, oy), (px, py) in zip(obs, proj):
        x, y = ox * sx, oy * sy
        # Exaggerate the residual so sub-pixel drift is visible on the proxy.
        ex, ey = x + (px - ox) * sx * gain, y + (py - oy) * sy * gain
        d.line((x, y, ex, ey), fill="#ffd23f", width=1)
        d.ellipse((x - 2, y - 2, x + 2, y + 2), outline="#24c7e6", width=1)
    im.save(target, "JPEG", quality=85)


def write_review(job, model_dir, frames, images=True):
    """Return per-proxy summary; write review/*.jpg and review/errors.csv."""
    job = Path(job)
    stats = frame_stats(model_dir)
    summary = summarize(stats)
    folder = job / "review"
    folder.mkdir(exist_ok=True)
    with (folder / "errors.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["proxy", "source", "registered", "mean_error_px", "max_error_px", "tracked_points"])
        for frame in frames:
            s = summary.get(frame["proxy"])
            writer.writerow([frame["proxy"], frame["source"], bool(s),
                             s and s["reprojection_error_px"], s and s["reprojection_error_max_px"],
                             s["tracked_points"] if s else 0])
    if images:
        for name, (obs, proj) in stats.items():
            draw(job / "images" / name, obs, proj, folder / (Path(name).stem + ".jpg"))
    return summary
