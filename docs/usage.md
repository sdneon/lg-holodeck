# Holodeck for Looking Glass: user guide

Everything runs from the app folder, offline, with its own portable Python in `runtime\`. Photos never leave your PC.

## Starting

| File | What |
|---|---|
| `setup.bat` | first time only: downloads the portable Python, its packages and the depth model into this folder |
| `start.bat` | starts the app (double-click). Keep its console window open while you use it; closing it stops the app and the Go window |
| `start-no-browser.bat` | the same without opening the browser (e.g. just to resume the slideshow on the Go); the page's link is printed in the console |
| `autotune.bat` | optional, once per PC: picks the best depth model this PC can run quickly (see below) |
| `tools\depthmap.bat` | command line: depth maps and RGB-D files for photos or folders |
| `tools\samsung-rgbd.bat` | command line: Samsung Portrait photos to RGB-D files, using the phone's own depth |

The app opens in your browser at `http://127.0.0.1:7460` (`start.bat --port N` for another port, `--no-browser` to skip opening it). If the browser opens on the Go, it is moved to the main screen.

**Access key:** every start makes a new secret link, `http://127.0.0.1:7460/?k=…`, printed in the console and opened for you. Without it the page says *locked*, so other programs and web pages on your PC can't use the app. To open it in another browser, copy the link from the console. Restarting the app makes a new link (old tabs lock).

**Photo formats:** JPG/JPEG, PNG and WEBP (an animated WEBP uses its first frame; transparency is dropped). Depth files next to a photo (`<name>_depth.jpg`, `<name>_rgbd.jpg`, Looking Glass quilts) can be any of these too.

## Devices

- **Looking Glass Go**, tethered: plugged into the PC by USB-C, it is a second display. The app renders each photo for your Go's lens (from the calibration on the Go) and shows it full screen there.
- **Looking Glass Portrait** (experimental): playlists are converted to the Portrait's video format and copied onto it, so it plays them on its own.

## The page

Two panes with tabs. **Left:** *Playlists* (named lists kept on this PC), *Go* (the playlist playing on the Go), *Portrait* (the playlist stored on the Portrait). **Right:** *Add photos* (paste paths / Browse), *Converted*, *Adjust* (the editor for the photo on the Go).

- **Playlists:** + New / Duplicate / Rename / Delete; select one, add photos from the right pane, reorder with ↑ ↓ or drag. **▶ Play on Go** makes it the Go's playlist, opens the Go window and starts the slideshow; each row has a small ▶ that does the same. **Send to Portrait…** converts the photos and puts the list in the Portrait tab as a draft; **Apply** there copies it onto the Portrait.
- **Add photos:** paste folder/photo paths (or *Pick folder…*: the usual Windows folder dialog, which accepts a pasted path and remembers the last folder), press **Browse** (or Ctrl+Enter): thumbnails appear, nothing is added yet. Click a 📁 to open a subfolder, ⬑ to go up. Select like Explorer: click, Ctrl+click, Shift+click, drag a box, Ctrl+A, Esc; on touch, tap the ✓ circles. Then **Add N selected**. *Add all to playlist* adds everything without browsing (asks first). Badges on thumbnails: ✓ in list, D = depth file, RGB-D, Q = quilt, Go ✓ = its Go picture is ready, Portrait ✓ = its Portrait video is ready.
- **Bigger views:** *◀ Hide* / *Hide ▶* hides a pane (the thin strip left behind brings it back). **⛶ Maximize** in any gallery fills the window (Esc restores). **▦ Large / ▪ Small** sets the thumbnail size per gallery.
- **Playlist as thumbnails:** *▦ Thumbnails* (vs *☰ List*): drag photos to reorder (several at once if selected), ⤒ Top, ⤓ Bottom, ✕ Remove. Double-click a photo of the playing playlist to show and adjust it.
- **Go tab:** ◀ ▶ step, *Play* with an interval, click a photo to jump to it. Status icons: ⏳ waiting to be made, ⚙ being made, ⚠ error (hover for details). Pictures are cached per photo, so switching is instant once one is ready. On the Go window itself: Left/Right, Space = play/pause, Esc = close.
- **The Go's own buttons** (Next, Play/Pause, Previous) step and pause the slideshow while the Go window is open. Windows also sees them as media keys, so an open music player may react too.
- **Converted:** *For the Go*: every photo in any playlist, with what is ready. *For the Portrait*: Portrait videos made on this PC.
- **On the Go (read-only):** Go tab → *On the Go* → **Read the Go** lists the playlists stored on the Go itself. Nothing is changed on the Go.

### Adjust (the photo on the Go)

Changes show on the Go a few seconds later (or press *Apply to Go* if automatic updates are off). *Compare with default on the Go* toggles between your edit and the defaults. *Reset all to Go defaults* undoes everything for this photo.

- **Depth**, **Edge softening**: how strong the 3D effect is, and how soft the depth edges are.
- **Still point (focus):** the depth that stays put while the rest moves with your viewing angle. Click the photo to set it there.
- **Background blur (refocus):** blurs everything by its distance in depth from *Sharp at*. With **🔗 Sharp at = still point** ticked, a click on the photo sets both. Untick it to set them separately (*Click on photo sets* chooses which a click sets); ticking it again snaps them together.
- **＋ Boost depth in a region:** drag a box around a subject that looks flat; the depth model runs again on just that area.
- **Crop:** drag the frame on the photo; **Crop zoom** enlarges. **Fit to the Go:** *Crop to fill* (default) or *Stretch to fit* (the whole photo, squeezed into the Go's tall screen).
- **Invert depth:** for depth files from tools that store near = dark (the hologram looks inside out).
- **Advanced:** *Foreground cut-off* (Shift+click a spot to cut there) and *Subject pop*.
- **Show for N s:** this photo's own display time. **Sway:** this photo's own sway (see below).
- **⧉ Virtual copy:** the photo appears again right after itself in the playlist with its own settings, e.g. one landscape photo shown as several crops. The file isn't copied.
- **Made from:** which input is used (RGB-D file, photo + depth file, Samsung depth, our depth model, quilt), with buttons to switch.
- **Export this as RGB-D…:** writes the photo and its adjusted depth as `<name>_rgbd.jpg` / `<name>_depth.jpg`.

### Sway

Go tab → *Sway*: Off / Subtle / Gentle / Strong. Every photo slowly swings left and right on the Go, as if you moved your head (a 5 s cycle). It moves the finished picture by a pixel or two, so it costs no rendering. Adjust → *Sway* gives one photo its own setting. Strong is the most the Go's viewing angle allows without the picture jumping.

### Samsung Portrait / Live Focus photos

Add the original `.jpg` from the phone (tested with three Galaxy Z Fold generations). The app uses the depth the phone stored in the photo and shows the phone's own background blur. Adjust → *Sharp photo (no phone blur)* uses the unblurred copy the phone also keeps, e.g. to refocus it yourself with *Background blur*. *Use our depth model* switches to our model.

`tools\samsung-rgbd.bat` makes Looking Glass RGB-D files from such photos without the app: a photo, a folder or a wildcard (`"C:\Photos\*.jpg"`), or drag photos onto it. Options: `--sharp`, `--out DIR`, `--depth-only`, `--force`.

### Pack for playback

Playlists tab → **📦 Pack for playback…** writes a folder `Holo Go - <playlist>` into `out\` with the finished Go pictures (~10 MB each) and a small PowerShell player: nothing to install. On any Windows PC with your Go plugged in, run `Play.bat` (or `Play with control panel.bat`). Keys from anywhere: Ctrl+Alt + Right/Left (next/previous), Space (pause), Up/Down (faster/slower), S (sway), C (control panel), Q (quit). The pictures fit your Go's lens only.

## Folders and config.json

| Folder | What |
|---|---|
| `src\`, `tools\`, `docs\` | the program |
| `runtime\python` (~1 GB) | portable Python with PyTorch (CPU), Transformers, OpenVINO (made by `setup.bat`) |
| `runtime\ffmpeg` | optional: `ffmpeg.exe` for the Portrait's videos |
| `models\da2-small` (~100 MB) | the depth model (plus its GPU cache, made on first use) |
| `library\` | your playlists, depth maps, Go pictures, thumbnails, Portrait videos |
| `out\`, `device-backup\` | packs and command-line output; copies taken off the Portrait before changing it |

To move them, copy `config.example.json` to `config.json` and keep the lines you change: `library`, `runtime`, `models`, `backup`, `out`. Paths can be absolute, relative to the app folder, or use `%VARS%`; in JSON write `\\` for each `\`.

`library\go.json` holds the playlists, photo paths and per-photo settings. Photos on the same drive as the app are stored relative to the app folder, so app and photos can move together to another drive letter.

**Moving to another PC:** copy the whole folder. Your photos need the same paths there (or the same place relative to the app folder).

**Depth model per PC (`autotune.bat`):** with the app closed, it times each installed model on this PC's GPU or CPU with a made-up test picture (no photos are read), keeps the largest one that makes a depth map within 4 s, and saves it in `config.json`. Options: `--budget 8` (allow slower), `--dry-run`. After a change, restart the app; depth maps and Go pictures are made again, once per photo, in the background.

**Larger models** (optional, better edges, slower): `tools\depthmap.bat --download da2-base` or `da2-large`. **Their licence is CC-BY-NC-4.0: non-commercial use only.** The default `da2-small` is Apache-2.0. The first GPU use of a model prepares it (minutes; da2-large also ~1.3 GB more on disk).

**GPU:** an Intel GPU is used through OpenVINO when present, an NVIDIA GPU through CUDA if you install a CUDA build of PyTorch yourself; otherwise the CPU. AMD GPUs are not supported (no backend).

## tools\depthmap.bat

```
tools\depthmap.bat <photos or folders> [options]
```

Writes `<name>_depth.jpg` (grey, white = near) and `<name>_rgbd.jpg` (photo | depth) per photo, next to the photo unless `--out` is given. Skips photos that already have an `_rgbd.jpg`.

| Option | |
|---|---|
| `--out DIR` | write into DIR |
| `--model NAME` | default from `config.json` (`da2-small`) |
| `--force` | redo existing ones |
| `--blur R` | blur the depth map (pixels) |
| `--quality 95` | JPEG quality |
| `--threads N` | CPU threads (default: half the cores) |
| `--device auto` | a GPU if there is one, else the CPU; `cpu` or `gpu` to force |
| `--compare` | score against existing Looking Glass `*_depth.jpg`; writes nothing |
| `--download NAME` | fetch a model into `models\` (the only online step) |
