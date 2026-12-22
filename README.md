# Shepard Studio

[![CI](https://github.com/rahimali0308-hub/shepard-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/rahimali0308-hub/shepard-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local **Windows video studio** that uses your **GPU and CPU** to automate repetitive editing work.
It is built from small, independent **modules** that share one look, one log, one progress bar and one Abort button.

| Module | What it does |
| --- | --- |
| **Clip Remix** | Cuts random clips out of long videos, shuffles them, adds transitions, cinematic bars, captions removal and your audio. |
| **B-Roll Editor** | Reads a script + a *Master Edit Timeline* and places numbered images / videos on the right second, with image effects and transitions. |
| **Batch Queue** | Lines up several Clip Remix projects and renders them one after another. |

![Home](docs/screenshots/home.png)

## Highlights

- **GPU + CPU:** NVIDIA / Intel / AMD hardware encoding, CPU workers for decoding and filters. Automatic fallback: full GPU settings → simple GPU settings → CPU.
- **Frame-exact timeline:** pieces are encoded in parallel and joined losslessly, so lengths never drift.
- **Image effects:** gentle constant-speed zoom (measured from a reference video), slow zoom, pans, rotation of several effects every *N* images, live **preview**.
- **Picture fit per image:** fill, blurred background, black bars or a dotted white paper page – one for all, rotating or random.
- **Transitions:** 18 transitions (incl. *Hot Flash*), shown after every *N* clips if you want.
- **Safe by design:** every option has a reset button, plan/preview before rendering, readable warnings instead of silent skips.

<details><summary>More screenshots</summary>

![Clip Remix](docs/screenshots/clip-remix.png)
![B-Roll Editor](docs/screenshots/broll-editor.png)

</details>

## Requirements

- Windows 10/11 (the code is cross-platform Python/Qt, but only Windows is tested for releases)
- **FFmpeg 4.4+** with `ffmpeg` and `ffprobe` on your `PATH` (e.g. `winget install Gyan.FFmpeg`), or both `.exe` files in a `bin/` folder
- For GPU encoding: a recent NVIDIA / Intel / AMD driver

## Quick start

### Download the app
Get the latest `ShepardStudio-vX.Y.Z-windows.zip` from the [Releases](../../releases) page, unzip it and start `ShepardAutomation.exe`.
Windows SmartScreen may warn about an unsigned app – choose *More info → Run anyway*.

### Run from source
```powershell
git clone https://github.com/rahimali0308-hub/shepard-studio.git
cd shepard-studio
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python shepard_automation.py
```

## B-Roll Editor – timeline format

Paste the *Master Edit Timeline* as a table or as plain text. Rows need a time, a layer (`HOST`, `IMAGE`, `VIDEO`), an ID, the anchor line and the transition:

```
00:00  HOST   n/a   "If the lights go out on your street tonight"   start
00:06  IMAGE  I-01  "And the first step costs almost nothing"       hard cut
00:12  IMAGE  I-02  "Nora Quill waited by the harbour wall"         dissolve
00:22  VIDEO  V-01  "the lamp was lit, but the room stayed dark"    dissolve
```

- `HOST` rows are left as gaps (black / green / removed) so you can add your own footage on top.
- Files are matched by the **number in the name**: `3.png`, `I-03.jpg`, `54_20261009183852.png` (the part after `_` is ignored). Use several folders and/or single files per type.
- Use **Check Plan** before rendering: it lists what goes where and warns about missing files and anchor lines that are not in the script.

## Development

```powershell
pip install -r requirements-dev.txt
ruff check .          # lint
pytest                # tests (rendering tests need ffmpeg, GUI tests run offscreen)
```

| Path | Purpose |
| --- | --- |
| `shepard_automation.py` | launcher (theme, icon, window, `--selftest`) |
| `shepard_engine.py` | Clip Remix engine + shared encoder / render logic |
| `broll_engine.py` | B-Roll engine (timeline parser, planner, renderer) |
| `studio/` | shared services, UI kit, main window |
| `modules/` | one file per module – see [docs/MODULE_GUIDE.md](docs/MODULE_GUIDE.md) |
| `tests/` | pytest suite |
| `tools/make_icon.py` | regenerates the app icon |

### Build the `.exe`
```powershell
build_exe.bat
```
Tagging a version (`git tag v0.2.0 && git push --tags`) builds and publishes the same package automatically via GitHub Actions.

## FFmpeg and licences

Shepard Studio **calls FFmpeg as a separate program**; it does not contain FFmpeg code. FFmpeg builds are licensed under LGPL/GPL – if you ship
`ffmpeg.exe` together with this app, follow the licence of the build you use. The GUI uses **PySide6 (LGPLv3)**; OCR (optional) uses RapidOCR (Apache-2.0).
This project is released under the [MIT License](LICENSE).

## Responsible use

Use footage, images and audio that you own or are licensed to use. You are responsible for respecting copyright, platform rules and the rights of the people shown.

## Contributing

Issues and pull requests are welcome – please read [CONTRIBUTING.md](CONTRIBUTING.md) first. Security reports: see [SECURITY.md](SECURITY.md).
