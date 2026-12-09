## Unreleased (0.2.0) — Matchmove solving

- Matchmove thresholds by default: COLMAP's photogrammetry settings (16° initial pair, 1.5° point filter) rejected typical dolly and handheld plates. Solves now start at 4° / 0.5° and retry at 1.5° / 0.3°, in Automatic and Guided modes.
- Much faster matching: fast approximate matcher with all CPU threads, run in a separate process; if it stops unexpectedly the solve falls back to exact matching automatically. Exact matching remains available.
- Quality presets (Fast / Balanced / High) cap features and SIFT image size; intrinsics stay in full-resolution pixels.
- Known lens for Automatic Solve: focal length + sensor width (or FOV / pixels) locks the focal length while still solving distortion. Low-parallax shots cannot separate focal length from depth on their own.
- Shots over 48 frames solve about 40 keyframes first, then register the remaining frames.
- Optional global solver (GLOMAP in COLMAP 4), with automatic fallback to incremental.
- Exports: Nuke script (.nk with Camera3, plate Read, points ReadGeo, ScanlineRender), Nuke .chan (rot_order XYZ), 3ds Max script (.ms: animated camera, points mesh, MLF_Root for scale), Y-up OBJ point markers.
- Validation: per-frame mean/max reprojection error in cameras.json, review/errors.csv, and review overlays (tracked features and residuals). The app opens the worst frame after a solve and lets you scrub all frames.
- Tracking proxies: soft highlight rolloff instead of clipping at 1.0, and optional auto exposure for EXR shots (one value per shot).

## 0.1.5 — Optional CUDA and foreground masks

- Download the official Windows COLMAP 4.2.1 CUDA engine on demand; GPU SIFT extraction/matching, CPU camera reconstruction. Force CPU remains available.
- Download DETR panoptic foreground segmentation weights on demand (172 MB). Exclude people, vehicles and animals, with conservative margins and red overlay; optional 180-degree inference rotation for inverted plates.
- Verify both downloadable resources by SHA-256 and store in portable data/engines, preserved by in-app updates.
- Stop terminates the worker process tree, including external CUDA processing.
- Masking has its own progress stage and stores binary masks beside proxies; originals are unchanged.

## 0.1.4 — More resilient automatic solves

- About dialog in Settings with version, author and source links.
- Retry failed automatic sequence initialization with selected wider-baseline pairs, reusing extracted features; then attempt lower-parallax initialization.
- Preserve geometry verification and report actual match/inlier statistics in solve_diagnostics.json rather than inventing missing cameras.
- Show retry activity in the progress panel.

## 0.1.3 — Live tracking progress

- Plate preview and sampled overlay of actual detected SIFT keypoints.
- Live solve stages, prepared/detected frame counts, committed matching pairs, mapping activity and elapsed time.
- Show the native COLMAP diagnostic log and CPU/CUDA availability.
- Drag and drop a folder, numbered EXR sequence, or an explicit set of plates. Preview before solving.
- Stop a running solve from the UI; unfinished files remain for diagnostics.
- No changes to the geometric solver's matching settings.

## 0.1.2 — Unified interface

- PySide6 dark theme, toolbar and side panel shared with Neural Lite Fast.
- In-app updates from the settings menu; no standalone updater executable in the ZIP.
- Retain one previous version and preserve portable settings.
- README aligned with the other Lite Fast tools.
- Existing COLMAP solver unchanged.

**Migration from 0.1.1:** one manual extraction into a fresh folder is required because the old updater expects its separate helper. Copy `data/` if needed.

## 0.1.1 — First portable preview

- Basic Windows UI for automatic and single-camera-guided solves.
- Local COLMAP sparse camera reconstruction and JSON/PLY output.
- Portable ZIP with fixed MatchmoveLiteFast folder.
- Integrated stable-release updater, SHA-256 verification, restart and one previous backup.
- New cyan/yellow app icon.

Preview only: neural engines, full 3D viewport and Nuke/Max export are not implemented yet.
