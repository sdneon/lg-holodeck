# Holodeck for Looking Glass: user guide

Everything runs from the app folder, offline, with its own portable Python in `runtime\`. Photos never leave your PC.

## Starting

| File | What |
|---|---|
| `setup.bat` | first time only: downloads the portable Python, its packages and the depth model into this folder |
| `start.bat` | starts the app (double-click). Keep its console window open while you use it; closing it stops the app and the Looking Glass window |
| `start-no-browser.bat` | the same without opening the browser (e.g. just to resume the slideshow on the Looking Glass); the page's link is printed in the console |
| `autotune.bat` | optional, once per PC: picks the best depth model this PC can run quickly (see below) |
| `tools\depthmap.bat` | command line: depth maps and RGB-D files for photos or folders |
| `tools\samsung-rgbd.bat` | command line: Samsung Portrait photos to RGB-D files, using the phone's own depth |

The app opens in your browser at `http://127.0.0.1:7460` (`start.bat --port N` for another port, `--no-browser` to skip opening it). If the browser opens on the Looking Glass, it is moved to the main screen.

**Access key:** every start makes a new secret link, `http://127.0.0.1:7460/?k=…`, printed in the console and opened for you. Without it the page says *locked*, so other programs and web pages on your PC can't use the app. To open it in another browser, copy the link from the console. Restarting the app makes a new link (old tabs lock).

**Photo formats:** JPG/JPEG, PNG and WEBP (an animated WEBP uses its first frame; transparency is dropped). Depth files next to a photo (`<name>_depth.jpg`, `<name>_rgbd.jpg`, Looking Glass quilts) can be any of these too.

## Devices

- **Live (tethered), Go or Portrait:** the Looking Glass is a second display. The Go needs only its USB-C cable. The Portrait needs HDMI for the picture plus its USB cable, so the app can read its lens calibration. The app renders each photo for that unit's lens and shows it full screen. If both are plugged in, the Go is used.
- **Live, 1st-generation Looking Glass (e.g. the 15.6" landscape unit):** picture over DisplayPort/HDMI, calibration over its USB cable. Set its display in Windows to the panel's native resolution (3840×2160 for the 15.6"), not a larger mode Windows may offer: the app only recognises the screen at the calibration's size. Portrait photos are shown whole with side bars by default (*Fit to the screen*). Its edits are kept apart from the tall devices': a crop or other change made for the wide screen doesn't change how the photo looks on a Go or Portrait (the first edit starts from the photo's tall-screen settings, minus crop and fit).
- **Welcome card:** when a Looking Glass is found and the slideshow isn't resuming, it shows a short "Holodeck" card for a few seconds (a key or button on it starts the slideshow). An empty playlist shows a "This playlist is empty" card.
- **Looking Glass Portrait, standalone** (experimental): playlists are converted to the Portrait's video format and copied onto it, so it plays them on its own. Give the Portrait its own power supply while copying: powered from a PC's USB port, writes can fail.

## The page

Two panes with tabs. **Left:** *Playlists* (named lists kept on this PC), *Live* (the playlist playing on the connected Looking Glass). **Right:** *Add photos* (paste paths / Browse), *Converted*, *Portrait* (the videos and playlist stored on the Portrait), *Go* (what is stored on the Go itself, read-only), *Adjust* (the editor for the photo shown live).

- **Playlists:** + New / Duplicate / Rename / Delete; select one, add photos from the right pane, reorder with ↑ ↓ or drag. **▶ Play live** makes it the live playlist, opens the window on the Looking Glass and starts the slideshow; each row has a small ▶ that does the same (the live playlist's ▶ has a rainbow ring, which swirls while it plays). **⌖** scrolls to the photo being shown. **Send to Portrait…** converts the photos (a photo already on the Portrait as a video is not converted again) and puts the list in the Portrait tab as a draft, replacing the draft's order (videos already on the Portrait stay on it, parked); **Apply** there copies it onto the Portrait. To add to what is on the Portrait rather than replace it: Portrait tab → *Copy as new playlist…* (or tick + *Add selected*), add photos, then Send to Portrait.
- **Add photos:** paste folder/photo paths (or *Pick folder…*: the usual Windows folder dialog, which accepts a pasted path and remembers the last folder), press **Browse** (or Ctrl+Enter): thumbnails appear, nothing is added yet. Click a 📁 to open a subfolder, ⬑ to go up. Select like Explorer: click, Ctrl+click, Shift+click, drag a box, Ctrl+A, Esc; on touch, tap the ✓ circles. Then **Add N selected** (when it scrolls out of view a copy floats at the top right; right-click a thumbnail for the same actions). Landscape photos show as landscape thumbnails. *Add all to playlist* adds everything without browsing (asks first). Badges on thumbnails: ✓ in list, D = depth file, RGB-D, Q = quilt, Live ✓ = its picture for the connected Looking Glass is ready, Portrait ✓ = its Portrait video is ready.
- **Bigger views:** *◀ Hide* / *Hide ▶* hides a pane (the thin strip left behind brings it back). **⛶ Maximize** in any gallery fills the window (Esc restores). **▦ Large / ▪ Small** sets the thumbnail size per gallery.
- **Playlist as thumbnails:** *▦ Thumbnails* (vs *☰ List*): drag photos to reorder (several at once if selected), ⤒ Top, ⤓ Bottom, ✕ Remove. Double-click a photo of the playing playlist to show and adjust it.
- **Live tab:** ◀ ▶ step, *Play* with an interval, click a photo to jump to it, **⌖** scrolls to the one shown. Status icons: ⏳ waiting to be made, ⚙ being made, ⚠ error (hover for details). Pictures are made once per photo and device and cached, so switching is instant once one is ready (the first pass on a new device takes a while). On the Looking Glass window itself: Left/Right, Space = play/pause, Esc = close.
- **The device's own buttons** (Next, Play/Pause, Previous on the Go and the Portrait) step and pause the slideshow while its window is open. Windows also sees them as media keys, so an open music player may react too. On a 1st-generation unit: ◀ previous, ▶ next, ● play/pause, and ■ is set under **Settings** (Compare with default, the default; Hide this photo and go to the next; Close the slideshow window; or nothing).
- **Portrait tab:** the playlist and videos stored on the Portrait, with thumbnails (made from each video the first time, a few seconds each). Tick videos (also under *Parked*) and **+ Add selected** puts them in the playlist open on the left; *Add all* takes the Portrait's whole playlist; *Copy as new playlist…* makes a new one from it. A video made from a photo on this PC comes in as that photo; any other comes in as the video itself (💾 on its thumbnail): it goes back onto the Portrait as it is, shows live only with the Portrait tethered, and can't be adjusted or packed. With the Portrait connected live, **👁 Show** puts a stored video's picture on it (its first moment, as a still); ◀ ▶ or Play goes back to the slideshow.
- **Converted:** *For Live*: every photo in any playlist, with what is ready. *For the Portrait*: Portrait videos made on this PC.
- **Go tab (read-only):** **Read the Go** lists the playlists stored on the Go itself. Nothing is changed on the Go.
- **Activity** (bottom, collapsed): the app's detailed log, for troubleshooting.

### Adjust (the photo shown live)

Changes show on the Looking Glass a few seconds later (or press *Apply* if automatic updates are off). *Compare with default* toggles between your edit and the defaults (no effects: a loop stops while comparing). Next to it: *Reset crop*, *Reset all but crop* (keeps the crop) and *Reset all*; both resets keep the photo's effects (sway, loop) and display time. Defaults differ per device: depth 0.12 on the Go, 0.2 on the Portrait and 1st-generation units. On the Live tab, *Hide* on a photo makes the slideshow skip it.

- **Depth**, **Edge softening**: how strong the 3D effect is, and how soft the depth edges are.
- **Still point (focus):** the depth that stays put while the rest moves with your viewing angle. Click the photo to set it there.
- **Background blur (refocus):** blurs everything by its distance in depth from *Sharp at*. With **🔗 Sharp at = still point** ticked, a click on the photo sets both. Untick it to set them separately (*Click on photo sets* chooses which a click sets); ticking it again snaps them together.
- **＋ Boost depth in a region:** drag a box around a subject that looks flat; the depth model runs again on just that area.
- **Crop:** drag the frame on the photo; **Crop zoom** enlarges; or **Shift+drag** a rectangle on the photo to crop to it (the frame keeps the screen's shape, so it covers at least the rectangle). **Fit to the screen:** *Crop to fill*, *Stretch to fit* (the whole photo, squeezed to the screen's shape) or *Whole photo, side bars* (default on a 1st-generation unit; there the Adjust previews are wide). **Auto-update to LG** off: changes wait for *Apply*.
- **Invert depth:** for depth files from tools that store near = dark (the hologram looks inside out).
- **Advanced:** *Foreground cut-off* (Shift+click a spot to cut there) and *Subject pop*.
- **Show for N s:** this photo's own display time.
- **Effects (plug-ins):** **Sway** (this photo's own sway, see below) and **Loop effect** (see *Loop effects*). A playing loop replaces sway.
- **⧉ Virtual copy:** the photo appears again right after itself in the playlist with its own settings, e.g. one landscape photo shown as several crops. The file isn't copied.
- **Made from:** which input is used (RGB-D file, photo + depth file, Samsung depth, our depth model, quilt), with buttons to switch.
- **Export this as RGB-D…:** writes the photo and its adjusted depth as `<name>_rgbd.jpg` / `<name>_depth.jpg`.

### Sway

Live tab → *Sway* (next to the play buttons): Off / Subtle / Gentle / Strong. Every photo slowly swings left and right on the Looking Glass, as if you moved your head (a 5 s cycle). It moves the finished picture by a pixel or two, so it costs no rendering. Adjust → *Sway* gives one photo its own setting; *Slideshow's (Live tab)* there follows the Live tab's choice. Strong is the most the viewing angle allows without the picture jumping.

### Loop effects

Adjust → *Loop effect*: a short loop made once for this photo, in the background, then played on the Looking Glass instead of the still picture. **Breathing zoom**: the scene slowly comes closer and goes back, near things more than far ones (set the zoom, the length of one breath and the number of frames). Choose one, set it, press **Make loop**; the still shows until the loop is ready (about 3–5 s per frame on a laptop). In the Live list, 🔁 shows its state. *Send to Portrait* turns a photo with a loop effect into a looping video. Packs leave loops out (they show the still). More effects can be added as files in `src\effects\` (see the README there).

### Samsung Portrait / Live Focus photos

Add the original `.jpg` from the phone (tested with three Galaxy Z Fold generations). The app uses the depth the phone stored in the photo and shows the phone's own background blur. Adjust → *Sharp photo (no phone blur)* uses the unblurred copy the phone also keeps, e.g. to refocus it yourself with *Background blur*. *Use our depth model* switches to our model.

`tools\samsung-rgbd.bat` makes Looking Glass RGB-D files from such photos without the app: a photo, a folder or a wildcard (`"C:\Photos\*.jpg"`), or drag photos onto it. Options: `--sharp`, `--out DIR`, `--depth-only`, `--force`.

### Pack for playback

Playlists tab → **📦 Pack for playback…** writes a folder `Holo Go - <playlist>` (or `Holo Portrait - …`) into `out\` with the finished pictures for the device last used live (~10 MB each) and a small PowerShell player: nothing to install. On any Windows PC with that Looking Glass plugged in as a display, run `Play.bat` (or `Play with control panel.bat`). Keys from anywhere: Ctrl+Alt + Right/Left (next/previous), Space (pause), Up/Down (faster/slower), S (sway), C (control panel), Q (quit). The pictures fit that unit's lens only.

## Folders and config.json

| Folder | What |
|---|---|
| `src\`, `tools\`, `docs\` | the program |
| `runtime\python` (~1 GB) | portable Python with PyTorch (CPU), Transformers, OpenVINO (made by `setup.bat`) |
| `runtime\ffmpeg` | optional: `ffmpeg.exe` for the Portrait's videos |
| `models\da2-small` (~100 MB) | the depth model (plus its GPU cache, made on first use) |
| `library\` | your playlists, depth maps, live pictures, thumbnails, Portrait videos |
| `out\`, `device-backup\` | packs and command-line output; copies taken off the Portrait before changing it |

To move them, copy `config.example.json` to `config.json` and keep the lines you change: `library`, `runtime`, `models`, `backup`, `out`. Paths can be absolute, relative to the app folder, or use `%VARS%`; in JSON write `\\` for each `\`.

`library\go.json` holds the playlists, photo paths and per-photo settings. Photos on the same drive as the app are stored relative to the app folder, so app and photos can move together to another drive letter.

**Moving to another PC:** copy the whole folder. Your photos need the same paths there (or the same place relative to the app folder).

**Depth model per PC (`autotune.bat`):** with the app closed, it times each installed model on this PC's GPU or CPU with a made-up test picture (no photos are read), keeps the largest one that makes a depth map within 4 s, and saves it in `config.json`. Options: `--budget 8` (allow slower), `--dry-run`. After a change, restart the app; depth maps and live pictures are made again, once per photo, in the background.

**Graphics card (optional, off by default):** with the app closed, run `tools\gpu-setup.bat` once (about 30 MB download, then a few minutes preparing the models). Then turn it on in the app under **Settings** (bottom of the page) → "Use the graphics card", and restart the app: depth maps then run on any DirectX 12 graphics card (AMD, NVIDIA, Intel) through DirectML, several times faster. Run `autotune.bat` again afterwards: it times the models on the card too and can then pick a larger, better model. It stays off until you turn it on, because a graphics card that hangs can freeze the PC.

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
