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


def linear_proxy(rgb, colorspace, exposure):
    rgb = np.nan_to_num(rgb.astype(np.float32), nan=0, posinf=1e6, neginf=0)
    if colorspace == "acescg":
        rgb = rgb @ AP1_TO_SRGB.T
    rgb = np.clip(rgb * 2.0**exposure, 0, 1)
    rgb = np.where(rgb <= .0031308, 12.92*rgb, 1.055*rgb**(1/2.4)-.055)
    return np.rint(np.clip(rgb, 0, 1)*255).astype(np.uint8)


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


def prepare(source, target, colorspace="acescg", exposure=0, step=1):
    if step < 1:
        raise ValueError("Frame step must be positive")
    files = sorted((p for p in Path(source).iterdir() if p.is_file() and p.suffix.lower() in EXT), key=natural_key)[::step]
    if len(files) < 2:
        raise ValueError("At least two overlapping views are required")
    target = Path(target)
    target.mkdir()
    frames = []
    for i, path in enumerate(files):
        rgb, window, display = read_plate(path, colorspace, exposure)
        if frames and (window != tuple(frames[0]["window"]) or display != tuple(frames[0]["display"])):
            raise ValueError("All frames must share the same display/data windows in this prototype")
        proxy = f"{i:08d}.png"
        Image.fromarray(rgb).save(target / proxy)
        frames.append({"proxy":proxy,"source":path.name,"window":list(window),"display":list(display)})
    return frames
