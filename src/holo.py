"""Render an RGB-D photo straight into a Looking Glass Portrait frame, and push it to the device.

    holo.py render <photo> [--depth D.jpg] [--calib visual.json] [--out F.png] [--depthiness 0.2] [--focus 0.5]
    holo.py encode <frame.png> <out.mp4>          the Portrait's video format
    holo.py push <photo> [--drive D:]             render + encode + copy + add to the playlists
    holo.py fit <studio_frame.png> [--calib ...]  check the lens math against a frame Studio rendered
    holo.py quilt <photo> [--out DIR]             11x6 quilt + sidecar json for the Go
    holo.py go <photo...> [--calib visual.json]   desktop mode: show on the Go's display (Left/Right, Esc)

The display shows a different "view" on every sub-pixel; which view is set by the lens calibration
(LKG_calibration/visual.json on the device). Instead of rendering N discrete views into a quilt and
interleaving it, each sub-pixel samples the photo directly, shifted by its own view position times
the depth: one pass, no quilt.
"""
import argparse, json, math, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
import sources  # noqa: E402  (photos upright: sources.upright)
# ffmpeg: PDM_FFMPEG, else the copy in <runtime>\ffmpeg (travels with the folder), else ffmpeg on PATH
FFMPEG = os.environ.get('PDM_FFMPEG') or next(
    (p for p in [os.path.join(paths.RUNTIME, 'ffmpeg', 'ffmpeg.exe')] if os.path.exists(p)), 'ffmpeg')


def load_calib(path):
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    return {k: (v['value'] if isinstance(v, dict) and 'value' in v else v) for k, v in raw.items()}


def lens(c):
    """HoloPlay's derived lens parameters from the raw calibration."""
    w, h = c['screenW'], c['screenH']
    inches = w / c['DPI']
    pitch = c['pitch'] * inches * math.cos(math.atan(1.0 / c['slope']))
    tilt = h / (w * c['slope'])
    if c.get('flipImageX'):
        tilt = -tilt
    subp = 1.0 / (3 * w)
    return pitch, tilt, subp, c['center'], int(w), int(h)


_phase_cache = {}


def view_phase(c, flip_v=False):
    """(H, W, 3) array: each sub-pixel's position in the view cone, 0..1 (0 = leftmost view).
    Cached per calibration (it's the same for every photo on one unit)."""
    key = json.dumps([c.get(k) for k in ('pitch', 'slope', 'center', 'screenW', 'screenH', 'DPI', 'invView',
                                         'flipImageX', 'flipSubp')] + [flip_v])
    if key not in _phase_cache:
        _phase_cache.clear()
        _phase_cache[key] = _view_phase(c, flip_v)
    return _phase_cache[key]


def crop_box(iw, ih, aspect, cx=0.5, cy=0.5, scale=1.0):
    """The window of shape `aspect` (width/height) shown on a device: centred at (cx, cy) (fractions of
    the photo), scale 1 = the largest such window that fits, smaller = zoomed in. Pixel box."""
    w0, h0 = (ih * aspect, ih) if iw / ih > aspect else (iw, iw / aspect)
    s = min(1.0, max(0.2, scale))
    w, h = w0 * s, h0 * s
    x = min(max(cx * iw - w / 2, 0), iw - w)
    y = min(max(cy * ih - h / 2, 0), ih - h)
    return (round(x), round(y), round(x + w), round(y + h))


def fit_ratio(img, w, h):
    """How much fit_image() enlarges a width fraction: source width / visible source width."""
    s = max(w / img.width, h / img.height)
    return img.width * s / w


def _view_phase(c, flip_v=False):
    import numpy as np
    pitch, tilt, subp, center, w, h = lens(c)
    u = (np.arange(w) + 0.5) / w
    v = (np.arange(h) + 0.5) / h
    if not flip_v:
        v = 1.0 - v  # texture coordinates: v = 0 at the bottom row
    i = np.arange(3) * subp
    if c.get('flipSubp'):
        i = i[::-1]
    z = (u[None, :, None] + i[None, None, :] + v[:, None, None] * tilt) * pitch - center
    z = z - np.floor(z)
    if c.get('invView'):
        z = 1.0 - z
    return z


def fit_image(img, w, h):
    """Scale and centre-crop to fill w x h."""
    from PIL import Image
    s = max(w / img.width, h / img.height)
    img = img.resize((max(w, round(img.width * s)), max(h, round(img.height * s))), Image.LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def render(photo, depth, c, depthiness=0.2, focus=0.5, flip_v=False):
    """One native frame (H x W RGB uint8). depthiness: max shift, as a fraction of the width, between
    the outermost views for the nearest pixel; focus: the depth (0 far .. 1 near) that stays still."""
    import numpy as np
    from PIL import Image
    _, _, _, _, w, h = lens(c)
    rgb = np.asarray(fit_image(photo.convert('RGB'), w, h), np.float32)
    d = np.asarray(fit_image(depth.convert('L'), w, h), np.float32) / 255.0
    z = view_phase(c, flip_v)                     # H x W x 3
    xs = np.arange(w, dtype=np.float32)[None, :]
    ys = np.arange(h)[:, None]
    out = np.empty((h, w, 3), np.float32)
    for ch in range(3):
        # pixels of shift per unit of (depth - focus). The sign is set from the device: on the
        # Portrait, shifting with +(z - 0.5) made near things sink, so it is negated
        k = (0.5 - z[..., ch]) * depthiness * w
        x = xs - k * (d - focus)                  # first guess, depth at the target
        for _ in range(2):                        # refine with the depth where we land
            xi = np.clip(x, 0, w - 1)
            x0 = np.floor(xi).astype(np.int64); x1 = np.minimum(x0 + 1, w - 1); t = xi - x0
            dd = d[ys, x0] * (1 - t) + d[ys, x1] * t
            x = xs - k * (dd - focus)
        xi = np.clip(x, 0, w - 1)
        x0 = np.floor(xi).astype(np.int64); x1 = np.minimum(x0 + 1, w - 1); t = xi - x0
        out[..., ch] = rgb[ys, x0, ch] * (1 - t) + rgb[ys, x1, ch] * t
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def quilt(photo, depth, cols=11, rows=6, size=4096, depthiness=0.2, focus=0.5):
    """A cols x rows quilt (size x size RGB uint8) for players that interleave themselves (the Go).
    View 0 = leftmost, at the bottom-left; rows run bottom to top. Views are stretched to fill their
    tiles, the true aspect goes in the sidecar. Shift sign and scale as in render()."""
    import numpy as np
    vw, vh = size // cols, size // rows
    rgb = np.asarray(photo.convert('RGB').resize((vw, vh), 1), np.float32)   # 1 = LANCZOS
    d = np.asarray(depth.convert('L').resize((vw, vh), 1), np.float32) / 255.0
    xs = np.arange(vw, dtype=np.float32)[None, :]
    ys = np.arange(vh)[:, None]
    out = np.zeros((size, size, 3), np.uint8)
    n = cols * rows
    for i in range(n):
        k = (0.5 - i / (n - 1)) * depthiness * vw
        x = xs - k * (d - focus)
        for _ in range(2):
            xi = np.clip(x, 0, vw - 1)
            x0 = np.floor(xi).astype(np.int64); x1 = np.minimum(x0 + 1, vw - 1); t = xi - x0
            x = xs - k * ((d[ys, x0] * (1 - t) + d[ys, x1] * t) - focus)
        xi = np.clip(x, 0, vw - 1)
        x0 = np.floor(xi).astype(np.int64); x1 = np.minimum(x0 + 1, vw - 1); t = (xi - x0)[..., None]
        view = rgb[ys, x0] * (1 - t) + rgb[ys, x1] * t
        r, c = divmod(i, cols)
        y = size - (r + 1) * vh
        out[y:y + vh, c * vw:(c + 1) * vw] = np.clip(view + 0.5, 0, 255).astype(np.uint8)
    return out


def quilt_sidecar(cols, rows, aspect, focus=0.0, zoom=1.0, duration=10.0):
    """The Go's <image>.json sidecar for a quilt."""
    return {'movie': False, 'mediaType': 'quilt',
            'quilt_settings': {'viewX': cols, 'viewY': rows, 'viewTotal': cols * rows,
                               'aspect': aspect, 'invertViews': False},
            'focus': focus, 'zoom': zoom, 'duration': duration}


def make_quilt(photo_path, out_dir, depth_path=None, model=paths.MODEL, cols=11, rows=6, **kw):
    """Photo -> <name>_qs{cols}x{rows}a{aspect}.jpg + .json in out_dir. Returns the jpg path."""
    from PIL import Image, ImageOps
    photo = sources.upright(Image.open(photo_path))
    if depth_path:
        depth = Image.open(depth_path)
    else:
        sys.path.insert(0, HERE)
        import depthmap
        proc, net = depthmap.load(model)
        depth = depthmap.to_gray(depthmap.predict(proc, net, photo.convert('RGB')))
    aspect = round(photo.width / photo.height, 4)
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(photo_path))[0]
    jpg = os.path.join(out_dir, '%s_qs%dx%da%g.jpg' % (base, cols, rows, aspect))
    Image.fromarray(quilt(photo, depth, cols, rows, **kw)).save(jpg, quality=92)
    with open(jpg + '.json', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(quilt_sidecar(cols, rows, aspect), f, indent=4)
    return jpg


# Which end of a quilt is the left view on the lens. Unflipped came out inside-out on the Go
# ("everything sucked into the middle"), as the depth renderer's sign did on the Portrait.
QUILT_FLIP = True


def quilt_thumb(img, cols, rows):
    """The middle view of a quilt (for thumbnails)."""
    vw, vh = img.width // cols, img.height // rows
    r, c = divmod((cols * rows) // 2, cols)
    return img.crop((c * vw, img.height - (r + 1) * vh, (c + 1) * vw, img.height - r * vh))


def render_quilt(img, cols, rows, aspect, c, crop=(0.5, 0.5, 1.0), flip=None):
    """A native frame from a quilt of finished views: each sub-pixel takes its view (blended with the
    next one) at its place in the picture. aspect: the picture's width/height (the quilt's 'a');
    crop: as crop_box() in fractions of the picture."""
    import numpy as np
    flip = QUILT_FLIP if flip is None else flip
    _, _, _, _, w, h = lens(c)
    q = np.asarray(img.convert('RGB'))
    H, W = q.shape[:2]
    vw, vh = W // cols, H // rows
    n = cols * rows
    # where each screen column/row samples the picture (fractions), through the crop window
    x0, y0, x1, y1 = crop_box(aspect * 10000, 10000, w / h, *crop)
    u = (x0 + (np.arange(w) + 0.5) / w * (x1 - x0)) / (aspect * 10000)
    v = (y0 + (np.arange(h) + 0.5) / h * (y1 - y0)) / 10000
    # within a view: nearest pixel (the lens blurs far more than that); across views: linear blend
    px = np.clip((u * vw).astype(np.int32), 0, vw - 1)
    py = np.clip((v * vh).astype(np.int32), 0, vh - 1)
    inview = (py[:, None] * W + px[None, :]).astype(np.int32)          # shared by all views/channels
    tiles = np.array([(H - (r + 1) * vh) * W + col * vw for r, col in (divmod(i, cols) for i in range(n))], np.int32)
    z = view_phase(c)
    out = np.empty((h, w, 3), np.uint8)
    for ch in range(3):
        qc = np.ascontiguousarray(q[..., ch]).ravel()
        f = z[..., ch] * np.float32(n - 1)
        if flip:
            f = np.float32(n - 1) - f
        i0 = f.astype(np.int32)
        t = f - i0
        a = np.take(qc, tiles[i0] + inview).astype(np.float32)
        b = np.take(qc, tiles[np.minimum(i0 + 1, n - 1)] + inview).astype(np.float32)
        out[..., ch] = np.clip(a + (b - a) * t + 0.5, 0, 255).astype(np.uint8)
    return out


# Studio encodes with Kvazaar (qp=22 ref=2 intra_period=64, Main tier); x265's defaults (High tier,
# B-pyramid, open GOP, WPP) showed as green diagonal lines on the Portrait. 'safe' keeps
# to plain Main-tier features; 'x265' is the first (failed) setting, kept for comparison.
CODECS = {
    'safe': ['-c:v', 'libx265', '-preset', 'medium', '-x265-params',
             'log-level=error:crf=18:ref=2:bframes=0:keyint=64:min-keyint=64:no-open-gop:no-wpp'
             ':high-tier=0:level-idc=51:repeat-headers=1', '-tag:v', 'hev1'],
    'x265': ['-c:v', 'libx265', '-preset', 'medium', '-crf', '16', '-x265-params', 'log-level=error', '-tag:v', 'hev1'],
    'h264': ['-c:v', 'libx264', '-preset', 'medium', '-crf', '16', '-profile:v', 'high', '-bf', '0'],
}


def encode(frame_png, out_mp4, seconds=9.83, codec='safe'):
    """Studio's format: HEVC (hev1), 12 fps, yuv420p, each column doubled (3072 x 2048 coded, shown
    as 1536 x 2048 through a 1:2 sample aspect), so colour survives 4:2:0 at the panel's resolution."""
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1', '-framerate', '12', '-i', frame_png,
           '-t', str(seconds), '-vf', 'scale=iw*2:ih:flags=neighbor,setsar=1/2'] + CODECS[codec] + [
           '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out_mp4]
    subprocess.run(cmd, check=True)


def fit(studio_png, c):
    """How well the lens model explains a Studio frame: sub-pixels binned by (cell, view) should be
    near-uniform if the phases are right. Prints the unexplained share for the model and variants."""
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(studio_png).convert('RGB'), np.float32)
    if a.shape[1] == 2 * int(c['screenW']):
        a = a[:, 0::2]
    h, w = a.shape[:2]
    cell = 32
    cy = (np.arange(h) // cell)[:, None, None] * np.ones((1, w, 3), np.int64)
    cx = (np.arange(w) // cell)[None, :, None] * np.ones((h, 1, 3), np.int64)
    ncx = (w + cell - 1) // cell

    def residual(z, bins=24):
        vb = np.minimum((z * bins).astype(np.int64), bins - 1)
        key = ((cy * ncx + cx) * bins + vb).ravel()
        val = a.ravel()
        n = np.bincount(key); s = np.bincount(key, val); s2 = np.bincount(key, val * val)
        m = n > 0
        within = (s2[m] - s[m] ** 2 / n[m]).sum()
        return within / ((val - val.mean()) ** 2).sum()

    rows = [('calibrated model', view_phase(c)), ('rows counted from the top', view_phase(c, flip_v=True))]
    # a small pitch error only offsets the phase slowly across the screen, which per-cell binning can't
    # see; these variants change the fine structure and must all score clearly worse
    for name, key, val in (('pitch +10%', 'pitch', c['pitch'] * 1.1), ('pitch -10%', 'pitch', c['pitch'] * 0.9),
                           ('slope +10%', 'slope', c['slope'] * 1.1), ('tilt mirrored', 'flipImageX', 1 - (c.get('flipImageX') or 0)),
                           ('sub-pixels reversed', 'flipSubp', 1 - (c.get('flipSubp') or 0))):
        c2 = dict(c); c2[key] = val
        rows.append((name, view_phase(c2)))
    rows.append(('random phases', np.random.default_rng(0).random(a.shape)))
    for name, z in rows:
        print('%-28s unexplained %.3f' % (name, residual(z)))


def push(photo_path, drive, depth_path=None, model=paths.MODEL, **kw):
    from PIL import Image, ImageOps
    root = drive.rstrip('\\/') + os.sep
    c = load_calib(os.path.join(root, 'LKG_calibration', 'visual.json'))
    name = os.path.basename(photo_path)
    mp4 = name + '__lkgrec.mp4'
    for f in ('playlist.m3u', 'playlist.json'):
        if not os.path.exists(os.path.join(root, f)):
            sys.exit('%s has no %s; is it the Portrait?' % (root, f))
    with open(os.path.join(root, 'playlist.m3u'), encoding='utf-8') as f:
        m3u = [l.rstrip('\r\n') for l in f if l.strip()]
    if mp4 in m3u:
        sys.exit('%s is already on the device' % name)
    t = time.time()
    photo = sources.upright(Image.open(photo_path))
    if depth_path:
        depth = Image.open(depth_path)
    else:
        sys.path.insert(0, HERE)
        import depthmap
        proc, net = depthmap.load(model)
        depth = depthmap.to_gray(depthmap.predict(proc, net, photo.convert('RGB')))
    work = os.path.join(paths.OUT, 'push')
    os.makedirs(work, exist_ok=True)
    frame = os.path.join(work, name + '.frame.png')
    Image.fromarray(render(photo, depth, c, **kw)).save(frame)
    local = os.path.join(work, mp4)
    encode(frame, local)
    # back up both playlists before the first change of the day
    bak = os.path.join(paths.BACKUP, time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(bak, exist_ok=True)
    for f in ('playlist.m3u', 'playlist.json'):
        shutil.copy2(os.path.join(root, f), bak)
    # copy under a temporary name and rename once complete, so an unplug mid-copy
    # leaves no half file under the real name, and the playlists are only touched after it
    dest, part = os.path.join(root, mp4), os.path.join(root, mp4 + '.part')
    try:
        shutil.copyfile(local, part)
        if os.path.getsize(part) != os.path.getsize(local):
            raise OSError('short copy')
        os.replace(part, dest)
    except OSError:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    with open(os.path.join(root, 'playlist.json'), encoding='utf-8') as f:
        pj = json.load(f)
    pj.append({'filename': name, 'last_updated': time.strftime('%a %b %d %H:%M:%S %Y'), 'needs_sync': False})
    with open(os.path.join(root, 'playlist.json'), 'w', encoding='utf-8', newline='\n') as f:
        json.dump(pj, f, indent=4, ensure_ascii=False)
        f.write('\n')
    with open(os.path.join(root, 'playlist.m3u'), 'a', encoding='utf-8', newline='\n') as f:
        f.write(mp4 + '\n')
    print('pushed %s -> %s%s in %.1fs (playlists backed up to %s)' % (photo_path, root, mp4, time.time() - t, bak))


def soften(depth, radius=0.015, step=0.08):
    """Blur the depth only around sharp jumps (subject outlines), so the warp stretches there instead
    of tearing a gap. radius: blur as a fraction of the width; step: the depth jump counted as an edge."""
    import numpy as np
    from PIL import Image, ImageFilter
    g = depth.convert('L')
    small = g.resize((1000, max(1, round(1000 * g.height / g.width))), Image.BILINEAR)
    r = max(1, round(radius * small.width))
    # the edge mask is found at quarter size (min/max filters cost k^2) and blurred anyway
    q = small.resize((250, max(1, round(250 * small.height / small.width))), Image.BILINEAR)
    k = 2 * max(1, round(radius * 250) // 2) + 1
    rng = (np.asarray(q.filter(ImageFilter.MaxFilter(k)), np.float32)
           - np.asarray(q.filter(ImageFilter.MinFilter(k)), np.float32)) / 255.0
    mask = Image.fromarray((np.clip((rng - step) / (2 * step), 0, 1) * 255).astype(np.uint8)).resize(small.size, Image.BILINEAR)
    mask = np.asarray(mask.filter(ImageFilter.GaussianBlur(r)), np.float32) / 255.0
    d = np.asarray(small, np.float32)
    db = np.asarray(small.filter(ImageFilter.GaussianBlur(r)), np.float32)
    out = Image.fromarray(np.clip(d * (1 - mask) + db * mask + 0.5, 0, 255).astype(np.uint8))
    return out.resize(g.size, Image.BILINEAR)


def region_boost(depth, crop_depths, boxes, amounts):
    """Merge depth computed on crops back into the whole-picture depth (all L images, near = white).
    boxes: pixel boxes on `depth`; crop_depths: the model's depth of each crop (any size); amounts:
    how much to amplify the crop's own depth differences (1 = as the crop model saw them).
    Each crop's depth is first mapped onto the range the whole picture had there (5th..95th
    percentile), so near/far stay consistent; the edges are feathered."""
    import numpy as np
    from PIL import Image, ImageFilter
    d = np.asarray(depth.convert('L'), np.float32)
    for (x0, y0, x1, y1), cd, amt in zip(boxes, crop_depths, amounts):
        w, h = x1 - x0, y1 - y0
        if w < 8 or h < 8:
            continue
        c = np.asarray(cd.convert('L').resize((w, h), Image.BILINEAR), np.float32)
        g = d[y0:y1, x0:x1]
        glo, ghi = np.percentile(g, (5, 95))
        clo, chi = np.percentile(c, (5, 95))
        aligned = glo + (c - clo) * (max(ghi - glo, 8.0) / max(chi - clo, 1e-3))
        mean = float(aligned.mean())
        boosted = mean + amt * (aligned - mean)
        # feathered mask: 1 inside, falling to 0 over ~12% of the box at its edges
        m = Image.new('L', (w, h), 0)
        fx, fy = max(2, int(w * 0.12)), max(2, int(h * 0.12))
        m.paste(255, (fx, fy, w - fx, h - fy))
        m = np.asarray(m.filter(ImageFilter.GaussianBlur(min(fx, fy) / 1.5)), np.float32) / 255.0
        d[y0:y1, x0:x1] = g * (1 - m) + boosted * m
    return Image.fromarray(np.clip(d + 0.5, 0, 255).astype(np.uint8))


def limit_near(depth, near):
    """Everything nearer than `near` (0..1) is flattened to it and the rest stretched to the full range,
    so a mid-distance subject becomes the front instead of the ground at the bottom of the photo."""
    import numpy as np
    from PIL import Image
    if near >= 1:
        return depth
    a = np.asarray(depth.convert('L'), np.float32) / max(1.0, near * 255)
    return Image.fromarray(np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8))


def pop(depth, amount, radius=0.06):
    """Local depth contrast: things nearer than their surroundings (people on a ground plane) come
    forward, by `amount` times their difference to a blurred depth (radius: fraction of the width)."""
    import numpy as np
    from PIL import Image, ImageFilter
    if amount <= 0:
        return depth
    g = depth.convert('L')
    small = g.resize((500, max(1, round(500 * g.height / g.width))), Image.BILINEAR)
    base = small.filter(ImageFilter.GaussianBlur(max(1, radius * 500))).resize(g.size, Image.BILINEAR)
    d = np.asarray(g, np.float32)
    out = d + amount * (d - np.asarray(base, np.float32))
    lo, hi = np.percentile(out, (0.5, 99.5))
    out = (out - lo) / max(hi - lo, 1e-3) * 255
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))


# Go defaults, chosen by eye on a Go: strong softening, depthiness 0.12
GO_DEPTHINESS, GO_SOFTEN = 0.12, 0.03
# --compare on the Go: (label, depthiness, soften radius or None); the label is drawn on the frame
GO_VARIANTS = [('D', 0.15, 0.015), ('E', 0.15, 0.03), ('F', 0.12, 0.03), ('G', 0.12, 0.015)]


def stamp(frame, text):
    """Big flat label in the top-left corner (flat white reads the same from every view)."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    img = Image.fromarray(frame)
    dr = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype('arialbd.ttf', 160)
    except OSError:
        font = ImageFont.load_default()
    dr.rectangle((30, 30, 250, 230), fill=(0, 0, 0))
    dr.text((60, 40), text, fill=(255, 255, 255), font=font)
    return np.asarray(img)


def go_show(photos, calib_path, model=paths.MODEL, compare=False, **kw):
    """Desktop mode: render each photo for the attached display and show them full-screen on it."""
    from PIL import Image, ImageOps
    sys.path.insert(0, HERE)
    import depthmap, goview
    c = load_calib(calib_path)
    rect = goview.find_monitor(int(c['screenW']), int(c['screenH']))
    if not rect:
        sys.exit('no %dx%d monitor attached; is the Go plugged in and switched on?' % (c['screenW'], c['screenH']))
    proc, net = depthmap.load(model)
    frames = []
    for p in photos:
        t = time.time()
        photo = sources.upright(Image.open(p))
        depth = depthmap.to_gray(depthmap.predict(proc, net, photo.convert('RGB')))
        if compare:
            for i, (label, dep, rad) in enumerate(GO_VARIANTS):
                f = render(photo, soften(depth, rad) if rad else depth, c, dep, kw.get('focus', 0.5))
                frames.append(stamp(f, label))
                print('  %d/%d %s: depthiness %g, soften %s' % (i + 1, len(GO_VARIANTS), label, dep, rad))
        else:
            frames.append(render(photo, soften(depth, GO_SOFTEN), c,
                                 kw.get('depthiness') or GO_DEPTHINESS, kw.get('focus', 0.5)))
        print('%s: %.1fs' % (os.path.basename(p), time.time() - t))
    goview.show(frames, rect)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('cmd', choices=['render', 'encode', 'push', 'fit', 'quilt', 'go'])
    p.add_argument('args', nargs='+')
    p.add_argument('--depth')
    p.add_argument('--calib')
    p.add_argument('--drive', default=None, help='the Looking Glass drive; default: found by its calibration')
    p.add_argument('--out')
    p.add_argument('--model', default=paths.MODEL)
    p.add_argument('--depthiness', type=float, default=None, help='default 0.2 (Portrait), 0.15 for go')
    p.add_argument('--focus', type=float, default=0.5)
    p.add_argument('--compare', action='store_true', help='go: show GO_VARIANTS of each photo')
    a = p.parse_args()
    if not a.drive and not (a.calib and a.cmd != 'push'):
        import device
        roots = device.calib_roots()                # any drive letter: whichever holds a calibration
        if a.cmd == 'push':
            roots = device.find() or roots          # push needs a Portrait's drive
        a.drive = roots[0].rstrip('\\') if roots else 'D:'   # none plugged in: the old default
    calib = a.calib or os.path.join(a.drive + os.sep, 'LKG_calibration', 'visual.json')
    if a.cmd == 'fit':
        return fit(a.args[0], load_calib(calib))
    if a.cmd == 'encode':
        return encode(a.args[0], a.args[1])
    if a.cmd == 'go':
        return go_show(a.args, calib, a.model, a.compare,
                       depthiness=a.depthiness, focus=a.focus)
    if a.depthiness is None:
        a.depthiness = 0.2
    if a.cmd == 'push':
        return push(a.args[0], a.drive, a.depth, a.model, depthiness=a.depthiness, focus=a.focus)
    if a.cmd == 'quilt':
        t = time.time()
        jpg = make_quilt(a.args[0], a.out or os.path.join(paths.OUT, 'quilt'), a.depth, a.model,
                         depthiness=a.depthiness, focus=a.focus)
        return print('wrote %s in %.1fs' % (jpg, time.time() - t))
    from PIL import Image, ImageOps
    photo = sources.upright(Image.open(a.args[0]))
    frame = render(photo, Image.open(a.depth), load_calib(calib), a.depthiness, a.focus)
    out = a.out or os.path.splitext(a.args[0])[0] + '_portrait.png'
    Image.fromarray(frame).save(out)
    print('wrote', out)


if __name__ == '__main__':
    main()
