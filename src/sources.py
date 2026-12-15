"""What a photo can be made from, and which input is best.

One picture may exist as several files next to each other:
    20211221_152656.jpg                          the original photo
    20211221_152656_47394_depth.jpg              Looking Glass's depth map (or ours: <stem>_depth.jpg)
    20211221_152656_47394_rgbd.jpg               photo | depth side by side (or ours: <stem>_rgbd.jpg)
    20211221_152656_47394_quilt_qs10x6a0.75.jpg  Looking Glass's finished views (cols x rows, aspect)
Best first: a quilt (finished views, background filled behind edges, nothing to compute), then RGB-D
or photo + depth (no depth model), then the photo alone (depth model needed).
A Samsung Portrait/Live Focus JPEG carries its own depth (and the photo without the background blur)
in a trailer after the image: the 'samsung' route (samsung_read).
"""
import math, os, re, struct

PHOTO_EXT = ('.jpg', '.jpeg', '.png', '.webp')
QUILT_RE = re.compile(r'_qs(\d+)x(\d+)a(\d+(?:\.\d+)?)', re.I)
MARKERS = ('_depth', '_rgbd', '_quilt', '_portrait')


def kind_of(path):
    s = os.path.splitext(os.path.basename(path))[0].lower()
    if QUILT_RE.search(s):
        return 'quilt'
    if s.endswith('_rgbd'):
        return 'rgbd'
    if s.endswith('_depth'):
        return 'depth'
    if s.endswith('_portrait'):
        return 'frame'
    return 'photo'


def quilt_layout(path):
    """(cols, rows, aspect) from a name like ..._qs10x6a0.75.jpg."""
    m = QUILT_RE.search(os.path.basename(path))
    return (int(m.group(1)), int(m.group(2)), float(m.group(3))) if m else None


def _seft_entries(f):
    """{name: (data offset, data size)} of a Samsung trailer (SEFH directory, 'SEFT' at the end of the
    file), {} if there is none. f: a file open for binary reading."""
    f.seek(0, 2)
    end = f.tell()
    if end < 16:
        return {}
    f.seek(end - 8)
    tail = f.read(8)
    if tail[4:] != b'SEFT':
        return {}
    dlen = struct.unpack('<I', tail[:4])[0]
    d0 = end - 8 - dlen
    if dlen < 12 or d0 < 0:
        return {}
    f.seek(d0)
    d = f.read(dlen)
    if d[:4] != b'SEFH':
        return {}
    out = {}
    for k in range(min(struct.unpack('<I', d[8:12])[0], (dlen - 12) // 12)):
        _, _, off, size = struct.unpack('<HHII', d[12 + 12 * k:24 + 12 * k])
        start = d0 - off
        if start < 0:
            continue
        f.seek(start)
        head = f.read(8)
        nlen = struct.unpack('<I', head[4:8])[0] if len(head) == 8 else 0
        if not 0 < nlen < 256:
            continue
        name = f.read(nlen).decode('latin1', 'replace')
        out[name] = (start + 8 + nlen, size - 8 - nlen)
    return out


def has_samsung_depth(path):
    """True for a Samsung Live Focus JPEG with its depth map in the trailer (a few small reads)."""
    if not path.lower().endswith(('.jpg', '.jpeg')):
        return False
    try:
        with open(path, 'rb') as f:
            return 'DualShot_DepthMap_1' in _seft_entries(f)
    except (OSError, struct.error):
        return False


# EXIF orientation -> PIL transpose (as ImageOps.exif_transpose), to turn the depth like the photo
_ORIENT = {2: 'FLIP_LEFT_RIGHT', 3: 'ROTATE_180', 4: 'FLIP_TOP_BOTTOM', 5: 'TRANSPOSE', 6: 'ROTATE_270',
           7: 'TRANSVERSE', 8: 'ROTATE_90'}


def turned_already(im):
    """True when a photo's quarter-turn orientation tag (5-8) is stale: an editor turned the pixels but left
    the camera's tag, so the camera's recorded size (EXIF PixelX/YDimension) is the pixels' size swapped.
    Viewers that ignore the tag show such a photo upright; obeying it would turn it twice. Works on a
    draft()-reduced image too (compares landscape/portrait, not exact sizes)."""
    try:
        ex = im.getexif()
        if ex.get(0x0112, 1) not in (5, 6, 7, 8):
            return False
        sub = ex.get_ifd(0x8769)
        cw, ch = int(sub.get(0xA002) or 0), int(sub.get(0xA003) or 0)
    except Exception:
        return False
    if not cw or not ch or cw == ch or im.width == im.height:
        return False
    return (cw > ch) != (im.width > im.height)


def upright(im):
    """The photo the way people see it: ImageOps.exif_transpose, except for a stale quarter-turn tag
    (turned_already), which is ignored."""
    from PIL import ImageOps
    if turned_already(im):
        return im
    return ImageOps.exif_transpose(im)


def samsung_read(path):
    """(upright RGB photo, depth L with near = white, same size) from a Samsung Live Focus JPEG.
    The photo is the embedded one without the background blur (DualShot_1) when present. The depth
    is raw 8-bit, near = dark (on every Galaxy model checked), in the sensor's orientation;
    its size comes from the byte count and the photo's shape (1000x750, 1024x768 seen)."""
    import io
    from PIL import Image, ImageOps
    with open(path, 'rb') as f:
        ent = _seft_entries(f)
        def blob(name):
            off, size = ent[name]
            f.seek(off)
            return f.read(size)
        raw = blob('DualShot_DepthMap_1')
        un = blob('DualShot_1') if 'DualShot_1' in ent else None
    main = Image.open(path)
    orient = main.getexif().get(0x0112, 1)
    photo = Image.open(io.BytesIO(un)) if un else main
    photo.load()
    w = round(math.sqrt(len(raw) * photo.width / photo.height))
    h = len(raw) // max(1, w)
    if w * h != len(raw):
        raise ValueError('unknown Samsung depth layout (%d bytes for a %dx%d photo)' % (len(raw), photo.width, photo.height))
    depth = ImageOps.invert(Image.frombytes('L', (w, h), raw)).resize(photo.size, Image.BILINEAR)
    photo = photo.convert('RGB')
    if orient in _ORIENT:
        op = getattr(Image.Transpose, _ORIENT[orient])
        photo, depth = photo.transpose(op), depth.transpose(op)
    return photo, depth


def siblings(path, names=None):
    """{'photo', 'quilt', 'rgbd', 'depth', 'samsung'} -> paths for the picture `path` belongs to (None if
    absent; 'samsung' = the photo itself when it carries Samsung depth).
    names: the folder's file names when already listed (saves listing it again per picture)."""
    out = {'photo': None, 'quilt': None, 'rgbd': None, 'depth': None, 'samsung': None}
    k = kind_of(path)
    if k in out:
        out[k] = path
    if k == 'photo' and has_samsung_depth(path):
        out['samsung'] = path
    folder, name = os.path.split(path)
    if names is None:
        try:
            names = os.listdir(folder or '.')
        except OSError:
            return out
    if k == 'photo':                  # its derived files start with its name
        stem = os.path.splitext(name)[0].lower() + '_'
        match = lambda f: f.lower().startswith(stem)
    else:                             # a derived file on its own: others with the same base name
        key = group_key(name)
        match = lambda f: kind_of(f) != 'photo' and group_key(f) == key
    for f in sorted(names):
        if f.lower().endswith(PHOTO_EXT) and match(f):
            fk = kind_of(f)
            if fk in out and out[fk] is None:
                out[fk] = os.path.join(folder, f)
    return out


def group_key(name):
    return re.split(r'_(rgbd|quilt|depth)', name.lower())[0]


def best(sib, prefer='auto'):
    """'rgbd' | 'photo+depth' | 'samsung' | 'photo' | 'quilt'. Quilts come last: our quilt renderer looked wrong
    on the Go (blurred, pulled to the middle in both view orders), so only a picture with
    nothing else uses one, or one switched to it in Adjust (prefer='quilt')."""
    if prefer == 'quilt' and sib.get('quilt'):
        return 'quilt'
    if prefer == 'model' and sib.get('photo'):
        return 'photo'                # our depth model on the original, ignoring depth files next to it
    if sib.get('rgbd'):
        return 'rgbd'
    if sib.get('photo') and sib.get('depth'):
        return 'photo+depth'
    if sib.get('samsung'):
        return 'samsung'
    if sib.get('photo'):
        return 'photo'
    if sib.get('quilt'):
        return 'quilt'
    return None


def pictures_in(folder):
    """One path per picture: the original photo when there is one (its siblings are found from it),
    else the derived file itself (an RGB-D or quilt with no original next to it)."""
    names = sorted(f for f in os.listdir(folder) if f.lower().endswith(PHOTO_EXT))
    originals = [f for f in names if kind_of(f) == 'photo']
    stems = [os.path.splitext(f)[0].lower() + '_' for f in originals]
    out = [os.path.join(folder, f) for f in originals]
    orphans = {}
    for f in names:
        k = kind_of(f)
        if k in ('rgbd', 'quilt') and not any(f.lower().startswith(s) for s in stems):
            # group orphan derived files of one picture (same name up to the marker)
            key = group_key(f)
            cur = orphans.get(key)
            if cur is None or (k == 'quilt' and kind_of(cur) != 'quilt'):
                orphans[key] = f
    out += [os.path.join(folder, f) for f in orphans.values()]
    return sorted(out)
