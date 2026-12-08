<div align="center">
  <img src="assets/logo.png" width="96" alt="Matchmove Lite Fast logo">
  <h1>Matchmove Lite Fast</h1>
  <h3>Camera Tracking + Matchmove + Scene Reconstruction</h3>
  <p><strong>A lightweight local camera solving tool for Windows and VFX artists.</strong></p>
</div>

## Download

| Platform | Direct download |
| :--- | :--- |
| Windows 10 / 11 (64-bit) | **[Download Matchmove Lite Fast — Portable ZIP](https://github.com/javibravo-vfx/MatchmoveLiteFast/releases/latest)** |

Extract the ZIP and run `MatchmoveLiteFast.exe`. No installation required.

## Features

- **Automatic camera solve** — estimate camera motion and shared lens parameters from a plate sequence; retry difficult initialization with wider-baseline pairs.
- **Guided solve** — optionally use one calibrated reference camera with a known FOV and pose.
- **Sparse reconstruction** — export camera animation (JSON) and a colored point cloud (PLY).
- **Live progress** — plate preview, detected features, matching counts, solve stages and Stop control.
- **VFX plates** — EXR including overscan, PNG, JPEG and TIFF; drag-and-drop sequences.
- **Portable** — in-app updates, SHA-256 verification, settings preserved and one previous version retained.

Early preview: geometric COLMAP solver only. Neural engines, dense reconstruction, native 3D Camera Pin export and Nuke/Max interchange are planned.

**Updating from v0.1.1:** extract the new ZIP into a fresh folder and copy your `data/` folder if needed. The first updater expects the old standalone helper; v0.1.2 and later use the app itself in temporary update mode.

---

[User guide](docs/USER-GUIDE.md) · [Release notes](https://github.com/javibravo-vfx/MatchmoveLiteFast/releases)

Created by **Javi Bravo**.
