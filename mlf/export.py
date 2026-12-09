"""Pipeline interchange: Nuke (.nk, .chan), 3ds Max (.ms) and OBJ points.

Solve space is OpenCV: camera +X right, +Y down, +Z forward; world Y down.
Nuke and Max cameras look down local -Z with +Y up. Nuke world is Y-up,
Max world is Z-up. Scale is arbitrary unless the user rescales the result.
"""
import math
from pathlib import Path
import re
import numpy as np

CV_TO_CG_CAMERA = np.diag([1.0, -1.0, -1.0, 1.0])
CV_TO_YUP_WORLD = np.diag([1.0, -1.0, -1.0, 1.0])
YUP_TO_ZUP_WORLD = np.array([[1.0, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])
NUKE_DEFAULT_APERTURE = 24.576
MAX_MARKERS = 20000


def frame_number(source, index):
    m = re.search(r"(\d+)(?=\.[^.]+$)", source)
    return int(m[1]) if m else index + 1


def intrinsics(camera):
    """fx, fy, cx, cy (proxy / data-window pixels) and distortion terms."""
    model, p = camera["model"], camera["params"]
    if model in ("SIMPLE_PINHOLE", "SIMPLE_RADIAL", "RADIAL", "SIMPLE_RADIAL_FISHEYE", "RADIAL_FISHEYE"):
        return p[0], p[0], p[1], p[2], p[3:]
    return p[0], p[1], p[2], p[3], p[4:]


def nuke_matrix(c2w):
    return CV_TO_YUP_WORLD @ np.asarray(c2w, float) @ CV_TO_CG_CAMERA


def max_matrix(c2w):
    return YUP_TO_ZUP_WORLD @ nuke_matrix(c2w)


def euler_xyz(r):
    """Degrees for R = Rz @ Ry @ Rx (Nuke rot_order XYZ: X applied first)."""
    ry = math.asin(max(-1.0, min(1.0, -r[2, 0])))
    if abs(r[2, 0]) < 0.999999:
        rx = math.atan2(r[2, 1], r[2, 2])
        rz = math.atan2(r[1, 0], r[0, 0])
    else:  # gimbal lock: put everything in X
        rx = math.atan2(-r[1, 2], r[1, 1])
        rz = 0.0
    return rx, ry, rz


def rotation_xyz(rx, ry, rz):
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return z @ y @ x


def camera_track(images, frames):
    """Sorted (frame, 4x4 Nuke matrix, translate, rotate degrees) with unwrapped Euler angles."""
    index = {f["proxy"]: i for i, f in enumerate(frames)}
    rows = []
    for im in images:
        i = index[im["proxy"]]
        m = nuke_matrix(im["camera_to_world"])
        rows.append((frame_number(frames[i]["source"], i), m))
    rows.sort(key=lambda r: r[0])
    if not rows:
        return []
    angles = np.unwrap(np.array([euler_xyz(m[:3, :3]) for _, m in rows]), axis=0)
    return [(f, m, m[:3, 3], np.degrees(a)) for (f, m), a in zip(rows, angles)]


def lens_values(image, lens=None):
    """Nuke-style focal/aperture (mm) and principal-point window offset."""
    w, h = image["display"]
    x0, y0 = image["window"][0], image["window"][1]
    fx, fy, cx, cy, dist = intrinsics(image["camera"])
    cx_d, cy_d = cx + x0, cy + y0
    hap = lens.sensor_mm if lens is not None and lens.sensor_mm else NUKE_DEFAULT_APERTURE
    focal = fx * hap / w
    vap = hap * h / w * fx / fy
    win = ((cx_d - w / 2) / (w / 2), -(cy_d - h / 2) / (w / 2))
    hfov = math.degrees(2 * math.atan(w / (2 * fx)))
    return {"focal": focal, "haperture": hap, "vaperture": vap, "win_translate": win,
            "hfov": hfov, "width": w, "height": h, "fx": fx, "distortion": list(dist)}


def scene_points(points):
    return np.array([p["xyz"] for p in points], float).reshape(-1, 3)


def marker_size(xyz):
    if len(xyz) < 2:
        return 0.01
    spread = np.percentile(np.linalg.norm(xyz - np.median(xyz, axis=0), axis=1), 90)
    return max(float(spread) * 0.004, 1e-6)


def markers(xyz, size):
    """One small triangle per point: visible in any OBJ/mesh viewer."""
    offsets = np.array([[0, size, 0], [-size * .866, -size * .5, 0], [size * .866, -size * .5, 0]])
    verts = (xyz[:, None, :] + offsets[None]).reshape(-1, 3)
    faces = np.arange(len(verts)).reshape(-1, 3)
    return verts, faces


def write_obj(path, xyz, rgb):
    xyz, rgb = xyz[:MAX_MARKERS], rgb[:MAX_MARKERS]
    verts, faces = markers(xyz, marker_size(xyz))
    colors = np.repeat(rgb / 255.0, 3, axis=0)
    with Path(path).open("w", encoding="ascii") as f:
        f.write("# Matchmove Lite Fast sparse points (one marker triangle per point)\n")
        for v, c in zip(verts, colors):
            f.write(f"v {v[0]:.6f} {v[1]:.6f} {v[2]:.6f} {c[0]:.4f} {c[1]:.4f} {c[2]:.4f}\n")
        for a, b, c in faces + 1:
            f.write(f"f {a} {b} {c}\n")


def tcl(path):
    return re.sub(r"([\[\]$\\\"{}])", r"\\\1", Path(path).resolve().as_posix())


def plate_pattern(frames, plates):
    """Nuke file pattern (prefix####.ext) when the sources form one numbered sequence."""
    parts = [re.match(r"^(.*?)(\d+)(\.[^.]+)$", f["source"]) for f in frames]
    if not plates or not all(parts):
        return None
    keys = {(m[1], len(m[2]), m[3]) for m in parts}
    if len(keys) != 1:
        return None
    prefix, digits, ext = keys.pop()
    numbers = [int(m[2]) for m in parts]
    return Path(plates) / f"{prefix}{'#' * digits}{ext}", min(numbers), max(numbers)


def curve(values, frames):
    return "{curve " + " ".join(f"x{f} {v:.8g}" for f, v in zip(frames, values)) + "}"


def write_nuke(path, track, lens, xyz_points_obj, frames, plates=None):
    fr = [t[0] for t in track]
    tr = np.array([t[2] for t in track])
    ro = np.array([t[3] for t in track])
    w, h = lens["width"], lens["height"]
    lines = ["#! Matchmove Lite Fast export",
             f'Root {{\n inputs 0\n first_frame {fr[0]}\n last_frame {fr[-1]}\n format "{w} {h} 0 0 {w} {h} 1 MLF_Plate"\n}}']
    pattern = plate_pattern(frames, plates)
    if pattern:
        file, first, last = pattern
        lines.append(f'Read {{\n inputs 0\n file "{tcl(file)}"\n format "{w} {h} 0 0 {w} {h} 1 MLF_Plate"\n'
                     f' first {first}\n last {last}\n origfirst {first}\n origlast {last}\n name MLF_Plate\n xpos 0\n ypos -150\n}}')
    else:
        lines.append("push 0")
    lines.append("set Nplate [stack 0]")
    lines.append(f'ReadGeo2 {{\n inputs 0\n file "{tcl(xyz_points_obj)}"\n display solid\n name MLF_Points\n xpos 150\n ypos -150\n}}')
    lines.append("Scene {\n inputs 1\n name MLF_Scene\n xpos 150\n ypos -60\n}")
    lines.append("set Nscene [stack 0]")
    win = lens["win_translate"]
    win_knob = f" win_translate {{{win[0]:.8g} {win[1]:.8g}}}\n" if max(map(abs, win)) > 1e-7 else ""
    lines.append("Camera3 {\n inputs 0\n rot_order XYZ\n"
                 f" translate {{{curve(tr[:, 0], fr)} {curve(tr[:, 1], fr)} {curve(tr[:, 2], fr)}}}\n"
                 f" rotate {{{curve(ro[:, 0], fr)} {curve(ro[:, 1], fr)} {curve(ro[:, 2], fr)}}}\n"
                 f" focal {lens['focal']:.8g}\n haperture {lens['haperture']:.8g}\n vaperture {lens['vaperture']:.8g}\n"
                 f"{win_knob} label \"Matchmove Lite Fast\"\n name MLF_Camera\n xpos 300\n ypos -60\n}}")
    lines.append("set Ncam [stack 0]")
    lines += ["push $Nplate", "push $Nscene", "push $Ncam",
              "ScanlineRender {\n inputs 3\n name MLF_Render\n xpos 150\n ypos 40\n}"]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_chan(path, track):
    with Path(path).open("w", encoding="ascii") as f:
        for frame, _, t, r in track:
            f.write(f"{frame} {t[0]:.8f} {t[1]:.8f} {t[2]:.8f} {r[0]:.8f} {r[1]:.8f} {r[2]:.8f}\n")


def p3(v):
    return f"[{v[0]:.6f},{v[1]:.6f},{v[2]:.6f}]"


def write_max(path, images, frames, lens, xyz_zup):
    index = {f["proxy"]: i for i, f in enumerate(frames)}
    keys = sorted((frame_number(frames[index[im["proxy"]]]["source"], index[im["proxy"]]), max_matrix(im["camera_to_world"]))
                  for im in images)
    first, last = keys[0][0], keys[-1][0]
    out = ["-- Matchmove Lite Fast camera export for 3ds Max. Run with Scripting > Run Script.",
           "-- Arbitrary scene scale: scale MLF_Root to match your set.",
           "(",
           ' local root = Point name:(uniqueName "MLF_Root") size:10 box:true cross:false',
           ' local cam = Freecamera name:(uniqueName "MLF_Camera")',
           f" cam.fov = {lens['hfov']:.8f}",
           " cam.parent = root",
           f" animationRange = interval {first} {last if last > first else first + 1}",
           f" renderWidth = {lens['width']}",
           f" renderHeight = {lens['height']}",
           " with animate on",
           " ("]
    for frame, m in keys:
        out.append(f"  at time {frame} cam.transform = matrix3 {p3(m[:3, 0])} {p3(m[:3, 1])} {p3(m[:3, 2])} {p3(m[:3, 3])}")
    out.append(" )")
    pts = xyz_zup[:MAX_MARKERS]
    if len(pts):
        verts, faces = markers(pts, marker_size(pts))
        # Stand the marker triangles upright (XZ plane) in the Z-up scene.
        verts = pts.repeat(3, axis=0) + (verts - pts.repeat(3, axis=0))[:, [0, 2, 1]]
        out.append(" local v = #(" + ",".join(p3(v) for v in verts) + ")")
        out.append(" local f = #(" + ",".join(f"[{a},{b},{c}]" for a, b, c in faces + 1) + ")")
        out.append(' local pts = mesh vertices:v faces:f name:(uniqueName "MLF_Points")')
        out.append(" pts.parent = root")
    out += [" select cam", ")"]
    Path(path).write_text("\n".join(out) + "\n", encoding="utf-8")


def export_all(job, frames, images, points, lens=None, plates=None):
    """Write the interchange files; return a short description for the report."""
    job = Path(job)
    track = camera_track(images, frames)
    if not track:
        return {}
    by_proxy = {f["proxy"]: f for f in frames}
    first = dict(images[0], **{k: by_proxy[images[0]["proxy"]][k] for k in ("display", "window")})
    values = lens_values(first, lens)
    xyz = scene_points(points)
    rgb = np.array([p["rgb"] for p in points], float).reshape(-1, 3)
    yup = (xyz * [1, -1, -1]) if len(xyz) else xyz
    zup = (yup @ YUP_TO_ZUP_WORLD[:3, :3].T) if len(yup) else yup
    write_obj(job / "points_yup.obj", yup, rgb)
    write_nuke(job / "camera.nk", track, values, job / "points_yup.obj", frames, plates)
    write_chan(job / "camera.chan", track)
    write_max(job / "camera_3dsmax.ms", images, frames, values, zup)
    return {"exports": ["camera.nk", "camera.chan (rot_order XYZ)", "camera_3dsmax.ms", "points_yup.obj"],
            "export_lens": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in values.items()},
            "export_note": ("Nuke/Max cameras ignore lens distortion; use undistorted plates or apply the "
                            "solved distortion from cameras.json. Principal-point offsets (overscan) are "
                            "written as Nuke win_translate.")}
