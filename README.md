# Holodeck for Looking Glass - A Portable App to Make Holograms and Display in Tethered mode

**A portable Windows desktop app that turns your ordinary photos into holograms on a [Looking Glass](https://lookingglassfactory.com/) display: the Looking Glass Go and the Looking Glass Portrait. It drives the Looking Glass hardware plugged into your PC as an extended display/monitor.** It runs entirely offline: your photos are never uploaded anywhere.

> Unofficial. Not affiliated with, endorsed or supported by Looking Glass Factory. "Looking Glass" is their trademark and is used here only to say which displays this works with.

## What it does

- Estimates depth for any photo with a local AI model ([Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2)), or uses depth you already have: RGB-D files, `_depth` files, and **Samsung Portrait / Live Focus photos** (the depth the phone stored, with or without its background blur).
- Renders each photo for **your** unit's lens (read from its calibration) and plays **playlists** full screen on the Go or the Portrait, tethered to the PC. The device's own Next / Play / Previous buttons work.
- **Adjust per photo**, live on the device: depth strength, edge softening, the still point, a **refocus blur**, region depth boost, crop or **stretch to fit**, invert depth, display time, **sway** (the picture slowly swings as if you moved your head), and **virtual copies** (one photo several times with different crops or settings).
- **Effects, as plug-ins:** sway, and **loop effects** made once per photo and played on the device, e.g. **breathing zoom** (the scene slowly comes closer and back, near things more than far). On the Portrait a loop becomes a looping video. Anyone can add an effect as one Python file: see [docs/effects.md](docs/effects.md).
- **Pack for playback:** a playlist as a self-contained folder that plays on any Windows PC with your Looking Glass, with nothing to install.
- Looking Glass Portrait standalone (experimental): converts playlists to its video format and copies them onto it; lists the videos already on it, with thumbnails.
- Command-line tools: depth maps / RGB-D files for folders of photos, and Samsung Portrait photos to RGB-D.

The app runs a small local web page as its control panel (in your browser, on `127.0.0.1` only, behind a per-start secret link); the holograms themselves are shown on the Looking Glass.

## Requirements

- Windows 10 or 11, 64-bit. About 1.5 GB of disk for the runtime and model.
- A Looking Glass Go connected by USB-C, or a Looking Glass Portrait connected by HDMI plus its USB cable (either appears as a second display). The Portrait's standalone mode needs only its USB cable.
- Any CPU works; an Intel GPU (via OpenVINO) or an NVIDIA GPU makes depth faster. Optionally, any DirectX 12 graphics card (AMD included) via DirectML: run `tools\gpu-setup.bat`, then turn it on in Settings (off by default).

## Install

1. Download or clone this repository into a folder of your choice (a path without special permissions, e.g. not `Program Files`).
2. Double-click **`setup.bat`**. It downloads a portable Python 3.10, PyTorch (CPU), Transformers, OpenVINO and the depth model **into this folder only**: no admin rights, nothing installed system-wide, no registry changes. Every download is checked against a pinned SHA-256. Re-running it is safe.
3. Double-click **`start.bat`**. The control page opens in your browser.

Offline PC: run `setup.bat` on an online PC, then copy the whole folder.

## Use

1. *Add photos*: paste a folder path (or *Pick folder…*), **Browse**, select, **Add selected**.
2. *Playlists*: **▶ Play live**. The first time, each photo takes a few seconds to prepare; after that switching is instant.
3. *Adjust*: tune the photo that is on the Looking Glass.

The full guide is [docs/usage.md](docs/usage.md).

## Folder layout

```
start.bat  start-no-browser.bat
setup.bat  autotune.bat                what you run
src\                                   the program (Python, PowerShell, the page)
tools\                                 depthmap.bat, samsung-rgbd.bat
src\effects\                           effect plug-ins (one .py file each)
docs\                                  usage guide, effects guide
runtime\  models\                      made by setup.bat (portable Python, the depth model)
library\                               your playlists, settings and caches (made by the app)
```

## Privacy and security

- Offline after setup: the app makes no network connections (the model loads with Hugging Face's offline switches set).
- The control page listens on `127.0.0.1` only and needs a secret link made at each start; requests from other origins and hosts are refused.
- Your photos are read in place; only derived files (depth maps, rendered frames, thumbnails) are written, into `library\`.
  - 'Pack for playback' saves to distinct folders in `out\`.

## Other Notes

* Known issue: standalone playlists on the Go (Send to Go) are disabled: in tests, the Go restored its own playlist (synced from its phone app) within a minute. Holodeck plays to the Go tethered only.

## Licences

- This project: [MIT](LICENSE).
- Depth Anything V2 **Small** (the default model): Apache-2.0. **Base / Large** (optional downloads): **CC-BY-NC-4.0, non-commercial use only**.
- Python, PyTorch, Transformers, OpenVINO and the other packages keep their own licences; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Nothing third-party is bundled in this repository: `setup.bat` downloads it from the official sources.
