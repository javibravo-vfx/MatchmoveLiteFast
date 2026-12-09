"""Non-destructive tracking proxies, full pixel grid and EXR overscan retained."""
from pathlib import Path
import re
import numpy as np
from PIL import Image

EXT = {".exr", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}
# ACEScg/AP1 (D60 adapted to D65) to linear sRGB approximation.
AP1_TO_SRGB = np.array([[1.70505,-0.62179,-0.08326],
                        [-0.13026,1.1408,-0.01055],
                        [-0.024,-0.12897,1.15297]], dtype=np.float32)


def natural_key(path):
    return [int(s) if s.isdigit() else s.casefold() for s in re.split(r"(\d+)", path.name)]


SHOULDER = .7


def to_linear_srgb(rgb, colorspace):
    rgb = np.nan_to_num(rgb.astype(np.float32), nan=0, posinf=1e6, neginf=0)
    return rgb @ AP1_TO_SRGB.T if colorspace == "acescg" else rgb


def highlight_rolloff(x):
    """Identity below the shoulder, smooth Reinhard compression above it.

    Keeps texture in bright skies and practicals instead of clipping it to a
    flat 1.0, which would remove trackable features. Never reaches 1.0."""
    x = np.maximum(x, 0)
    k = SHOULDER
    t = np.maximum(x - k, 0) / (1 - k)
    return np.where(x <= k, x, k + (1 - k) * t / (1 + t))


def linear_proxy(rgb, colorspace, exposure):
    rgb = to_linear_srgb(rgb, colorspace) * np.float32(2.0**exposure)
    rgb = highlight_rolloff(rgb)
    rgb = np.where(rgb <= .0031308, 12.92*rgb, 1.055*np.power(rgb, 1/2.4)-.055)
    return np.rint(np.clip(rgb, 0, 1)*255).astype(np.uint8)


def auto_exposure(path, colorspace):
    """One exposure for the whole shot (no flicker): median luminance -> 0.18."""
    if path.suffix.lower() != ".exr":
        return 0.0
    import OpenEXR
    with OpenEXR.File(str(path), separate_channels=True) as f:
        channels = f.channels()
        rgb = np.stack([channels[c].pixels for c in "RGB"], axis=-1)
    lum = to_linear_srgb(rgb, colorspace) @ np.array([.2126, .7152, .0722], np.float32)
    lum = lum[np.isfinite(lum) & (lum > 1e-6)]
    if not lum.size:
        return 0.0
    return float(np.clip(np.log2(.18 / np.median(lum)), -6, 6))


def read_plate(path, colorspace, exposure):
    if path.suffix.lower() != ".exr":
        with Image.open(path) as im:
            rgb = np.array(im.convert("RGB"))
        h, w = rgb.shape[:2]
        return rgb, (0, 0, w, h), (w, h)
    try:
        import OpenEXR
    except ImportError as exc:
        raise RuntimeError("Install EXR support with pip install -e .[exr]") from exc
    with OpenEXR.File(str(path), separate_channels=True) as f:
        if len(f.parts) != 1:
            raise ValueError(f"Multipart EXR not yet supported: {path.name}")
        header = f.header()
        channels = f.channels()
        if not all(c in channels for c in ("R", "G", "B")):
            raise ValueError(f"Missing top-level R/G/B channels: {path.name}")
        rgb = np.stack([channels[c].pixels for c in "RGB"], axis=-1)
        dmin, dmax = header["dataWindow"]
        vmin, vmax = header["displayWindow"]
    h, w = rgb.shape[:2]
    if (w,h) != tuple(dmax-dmin+1):
        raise ValueError("EXR data window and channel dimensions do not match")
    return linear_proxy(rgb, colorspace, exposure), (int(dmin[0]-vmin[0]), int(dmin[1]-vmin[1]), w, h), tuple(map(int,vmax-vmin+1))


def sequence_from_drop(paths):
    """Folder or explicit selection. One numbered plate expands to its own sequence."""
    paths=[Path(p) for p in paths]
    if len(paths)==1 and paths[0].is_dir():return paths[0],None
    if not paths or any(p.suffix.lower() not in EXT or not p.is_file() for p in paths):
        raise ValueError("Drop a folder or supported image files")
    parent=paths[0].parent
    if any(p.parent!=parent for p in paths):raise ValueError("Choose images from one folder")
    if len(paths)==1:
        match=re.match(r"^(.*?)(\d+)(\.[^.]+)$",paths[0].name)
        if match:
            prefix,number,ext=match.groups()
            pattern=re.compile(re.escape(prefix)+r"\d{"+str(len(number))+r"}"+re.escape(ext)+r"$",re.I)
            paths=[p for p in parent.iterdir() if p.is_file() and pattern.fullmatch(p.name)]
    return parent,sorted(set(paths),key=natural_key)


def prepare(source, target, colorspace="acescg", exposure=0, step=1, selection=None, progress=None):
    if step < 1:
        raise ValueError("Frame step must be positive")
    source=Path(source).resolve()
    if selection is not None:
        files=[source/name for name in selection]
        if any(Path(name).name!=name for name in selection) or any(not p.is_file() or p.suffix.lower() not in EXT for p in files):
            raise ValueError("Invalid selected image")
        files=sorted(set(files),key=natural_key)[::step]
    else:
        files=sorted((p for p in source.iterdir() if p.is_file() and p.suffix.lower() in EXT),key=natural_key)[::step]
    if len(files) < 2:
        raise ValueError("At least two overlapping views are required")
    target = Path(target)
    target.mkdir()
    if exposure == "auto":
        try:exposure=auto_exposure(files[len(files)//2],colorspace)
        except (OSError,ImportError,ValueError):exposure=0.0
        print(f"Auto exposure: {exposure:+.2f} stops",flush=True)
    exposure=float(exposure)
    frames = []
    if progress:progress.emit("Preparing plates",done=0,total=len(files))
    for i, path in enumerate(files):
        rgb, window, display = read_plate(path, colorspace, exposure)
        if frames and (window != tuple(frames[0]["window"]) or display != tuple(frames[0]["display"])):
            raise ValueError("All frames must share the same display/data windows in this prototype")
        proxy = f"{i:08d}.png"
        Image.fromarray(rgb).save(target / proxy)
        frames.append({"proxy":proxy,"source":path.name,"window":list(window),"display":list(display)})
        if progress:progress.emit("Preparing plates",done=i+1,total=len(files),proxy=proxy,source=path.name)
    return frames
