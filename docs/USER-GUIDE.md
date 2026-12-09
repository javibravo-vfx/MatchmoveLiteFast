# Matchmove Lite Fast — User guide

## Portable updates

Use the gear menu to check for new stable releases or enable automatic checks. The app verifies the release ZIP and uses a temporary copy of itself to install it after the main window closes. The extracted portable folder has one application executable and its runtime, not a separate updater program. Settings in `data/` are preserved; the previous program version is retained in `.previous/`.

## Solve progress

Drag a plate folder, a single numbered frame (expands to matching filenames), or several selected frames into the viewer. The plate preview uses the tracking proxy color transform. Click Solve, then monitor actual preparation/detection counts, committed database match pairs, mapping updates and the native COLMAP log. Unknown totals show an activity indicator rather than a fabricated percentage. Stop terminates the separate worker; partial outputs are retained and are not a finished reconstruction. Use a new output directory when retrying.

## Two independent modes

- **Automatic Solve:** plates only. COLMAP estimates camera motion, shared focal length and radial distortion, then triangulates points and refines the reconstruction.
- **Guided Solve:** optional single calibrated camera (for example from 3D Camera Pin) for a known reference frame. Locks pixel focal length by default; optional reference position/orientation defines the export world coordinate frame. No animated camera input is required. Other cameras are solved from image correspondences, not interpolated.

No guide is required. A single reference camera cannot establish absolute scene scale. Both modes assume a static scene, sufficient image overlap and parallax, consistent plate dimensions, and a fixed lens unless otherwise noted.

## Matchmove settings

- **Quality:** Fast (3000 features, 1600 px SIFT), Balanced (4096, 2400 px, default) or High (8192, 3200 px). Keypoints are rescaled to full proxy resolution, so cameras keep full-resolution intrinsics.
- **Solver:** Incremental (default, most robust) or Global (GLOMAP; faster on long shots). If Global finds no model, the solve falls back to Incremental.
- **Keyframes first:** ordered shots over 48 frames solve about 40 evenly spaced frames, then register the rest and refine everything. If registering the in-betweens fails, the keyframe solve is kept and the missing frames are reported.
- **Matching:** the fast approximate matcher runs in its own process using all CPU threads. If it stops unexpectedly (seen on some Windows systems), matching continues with exact brute-force matching, reusing pairs already stored. Tick *Exact matching* to always use the exact matcher.
- **Thresholds:** solves use matchmove triangulation angles (4° initial pair, 0.5° points) instead of COLMAP's photogrammetry defaults (16° / 1.5°), then retry at 1.5° / 0.3°.

## Known lens (Automatic Solve)

With little parallax, focal length and depth cannot be separated reliably: a dolly can solve with a convincing low error and the wrong lens. If you know the lens, enter the focal length and the **sensor width covered by the plate's display window** (for example 36 mm full frame). The focal length is locked; radial distortion is still solved. Tick *Refine focal from plates* to use it only as a starting value. CLI: `--focal-mm 35 --sensor-mm 36`, or `--hfov`, or `--fx` in pixels; `--refine-lens`.

## Quick start (Windows / Linux)

Install Python 3.10+ (a version with PyCOLMAP wheels, such as 3.12, is recommended).

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[exr]"
.venv\Scripts\python.exe -m mlf.cli "D:\plates\shot" "D:\solves\shot_auto"
.venv\Scripts\python.exe -m mlf.cli "D:\plates\shot" "D:\solves\shot_guided" --guide examples/guide.json
```

On Linux use `.venv/bin/python`. For an external CUDA-enabled COLMAP executable use `--colmap PATH`. PyCOLMAP defaults to its available device; `--cpu` explicitly selects CPU. GPU availability depends on the installed build. Use `--stills` for unordered photographs (exhaustive matching); the default uses sequential matching. Use a **new** output folder for every run.

Input: one shot of EXR, PNG, JPEG, or TIFF images (naturally sorted). RGB EXRs with differing data and display windows are supported; images stay at the native data-window resolution. The tracking proxy uses simple ACEScg-to-linear-sRGB, a soft highlight rolloff above 0.7 (no hard clip) and sRGB encoding (not an ACES display transform); use `--exr-colorspace linear-srgb` if applicable, and `--exposure` (stops) or `--exposure auto` (one value for the whole shot, from the middle frame) for bright/dark plates. Source files are never modified. Multipart/deep EXRs, varying windows, lens breathing, zoom and anamorphic calibration are not yet supported. For distorted plates without a known model, prefer undistorted plates for Guided Solve.

## Optional camera guide

See [../examples/guide.json](../examples/guide.json). Change `reference_image` to the exact source filename. Dimensions refer to the EXR display window, not the data window.

- `horizontal_fov_degrees` or `fx` in pixels (optional `fy`, `cx`, `cy`).
- `lock_focal` defaults to true.
- Optional `distortion`: OpenCV coefficients `[k1,k2,p1,p2]`; without this the guide assumes pinhole/undistorted images.
- Optional `camera_to_world`: rigid 4×4 matrix, column-vector convention, OpenCV camera axes (+X right, +Y down, +Z forward). This aligns the solved world to the reference pose after solving. It does not constrain metric scale. A native 3D Camera Pin exporter will need to convert its coordinate conventions correctly.

## Output

- `camera.nk`: Nuke script with Root format and frame range, plate Read (when the plates form one numbered sequence), points ReadGeo, Camera3 (rot_order XYZ, focal/aperture; overscan principal point as win_translate) and ScanlineRender. Without a known sensor the horizontal aperture is Nuke's default 24.576 mm; the field of view is exact either way.
- `camera.chan`: frame, translate, rotate (degrees, rot_order XYZ). Set the Nuke camera's rotation order to XYZ before importing.
- `camera_3dsmax.ms`: run in 3ds Max (Scripting > Run Script). Creates MLF_Root, an animated MLF_Camera (horizontal FOV, render size) and an MLF_Points marker mesh. Scale is arbitrary: scale MLF_Root to your set.
- `points_yup.obj`: one small triangle per sparse point, Y-up, for Nuke ReadGeo, Houdini, Blender, etc.
- `review/*.jpg` and `review/errors.csv`: per-frame validation. Cyan = tracked feature, yellow = reprojection residual (exaggerated 4x). Long yellow lines mark bad frames. The app opens the worst frame after a solve; scrub with the slider.
- Exported Nuke/Max cameras are pinhole: use undistorted plates, or apply the solved distortion stored in `cameras.json`.
- `cameras.json`: solved camera per registered frame, intrinsics in proxy/data-window pixel coordinates, original filename, original display/data windows, report.
- `points.ply`: colored sparse point cloud in the same world frame as cameras.json.
- `model_*`: raw COLMAP TXT files in the original, unaligned solve coordinate frame.
- `frames.json`: source/proxy mapping.
- `images/`: tracking proxies.
- `database.db`, `sparse/`: reconstruction intermediates.

Incomplete solves are explicitly reported and return exit code 2. Missing cameras are never invented. The reported reprojection error is a sparse-point average, not proof of production accuracy.

## Status / validation

Both modes were executed using PyCOLMAP 4.2.1 on a synthetic sequence of 10 frames (960×640, CPU); all ten cameras registered. The guide kept fx/fy at exactly 720 px and the reference transform matched the provided matrix. EXR overscan was checked using an actual OpenEXR file. Real-shot performance, Windows GPU acceleration and production-grade export still need validation.

## Roadmap

1. 3D viewport preview; native 3D Camera Pin interchange; FBX/Alembic camera export.
2. Neural initialization and comparison: VGGT Commercial, MapAnything Apache, DA3 Base. Keep the geometric solver and optional calibrated-camera workflow.
3. Dense geometry, masks, scale/origin control, mesh and Gaussian Splatting; lens distortion / STMap export.
4. Parallax-based keyframe selection, rolling-shutter and zoom/breathing models.

Research-only engines must remain separated from commercial workflows. No neural weights are bundled; the portable package includes the required PyCOLMAP and Qt runtimes.

## Tests

```bash
python -m unittest discover -s tests -v
```

References: [COLMAP](https://colmap.github.io/), [VGGT](https://github.com/facebookresearch/vggt), [MapAnything](https://github.com/facebookresearch/map-anything).

### If automatic solving cannot initialize

The solver tries a bounded set of wider-baseline frame pairs and a lower initial triangulation angle without extracting features again. If no valid sparse model is recovered, no camera is exported. See `solve_diagnostics.json` in the output directory for verified pair counts, maximum inliers, and geometry classifications. Pure rotation, static cameras, low parallax, and dominant moving foregrounds can prevent 3D reconstruction. A calibrated guide can help with lens estimation but cannot create missing parallax.

### Optional CUDA and foreground masks

Download the official COLMAP 4.2.1 CUDA package from the Camera Solve section (415 MB). Once installed, Windows uses it for SIFT feature extraction, feature matching and wider-baseline matching. Camera reconstruction and bundle adjustment remain CPU-based. Force CPU uses the bundled PyCOLMAP engine. A compatible NVIDIA driver is required; if the CUDA executable fails, inspect colmap-cuda.log and try Force CPU with a new output folder.

Foreground Masks downloads the DETR panoptic ResNet-50 ONNX weights from Xenova (172 MB, derived from facebook/detr-resnet-50-panoptic, Apache-2.0 upstream). Inference is local and currently CPU-based. Enable Exclude people / vehicles / animals to mask detected classes, including parked vehicles; the model does not estimate actual motion. Red shows excluded regions; masks can be imperfect and may remove useful static features. Use Rotate mask input 180° for upside-down plates; output masks are rotated back and the original pixel grid is unchanged. Binary masks live in the solve's masks/ directory. No EXR is altered.

The optional downloads are checksum-verified and stored under data/engines/ so portable updates preserve them. Model source: https://huggingface.co/facebook/detr-resnet-50-panoptic ; ONNX: https://huggingface.co/Xenova/detr-resnet-50-panoptic .
