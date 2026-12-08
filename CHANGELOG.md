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
