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
