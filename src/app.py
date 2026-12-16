"""Holodeck: a local web app for Looking Glass Portrait and Go.

    app.py [--port 7460] [--device DIR]      then open http://127.0.0.1:7460

- Library: photos you add are converted ONCE (depth -> lenticular frame -> mp4) and cached on the PC
  (library\\). Changing a photo's depth settings makes a new cached version. Depth maps are cached
  per photo (library\\depth\\) and shared by every device.
- Portrait: the playlist is edited in the page; Apply copies only the videos the device lacks, then
  rewrites the playlist. Videos dropped from the playlist stay on the device ("parked") so putting
  them back is instant; they are deleted only when you say so.
- Go (tethered, desktop mode): a slideshow shown full-screen on the Go's own display. Frames are
  rendered once per photo and cached (library\\frames\\<serial>\\); switching is instant.
- Every step is shown as it happens.
Binds to 127.0.0.1 only; photos never leave this PC.
"""
import argparse, glob, hashlib, hmac, json, os, queue, re, secrets, shutil, sys, threading, time, traceback
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import device  # noqa: E402
import paths  # noqa: E402

LIB = paths.LIBRARY
PICK_TIMEOUT = 600                                # s a folder dialog may stay open before it is closed
UPLOAD_MAX = 300 << 20                            # bytes: the largest photo accepted by drag and drop
PHOTO_EXT = ('.jpg', '.jpeg', '.png', '.webp')
DEFAULTS = {'model': paths.MODEL, 'depthiness': 0.2, 'focus': 0.5}   # model: config.json (autotune.bat)
# the Go's settings, chosen by eye on a Go (holo.GO_DEPTHINESS / GO_SOFTEN)
GO_DEFAULTS = {'model': paths.MODEL, 'depthiness': 0.12, 'soften': 0.03, 'focus': 0.5,
               'crop': [0.5, 0.5, 1.0],    # centre x, centre y (fractions), scale (1 = fill the screen shape)
               'fit': 'crop',              # 'stretch' = the crop window keeps the photo's shape, squeezed to the screen;
                                           # 'pad' = it keeps its shape, with black side (or top/bottom) bars
               'invert': False,            # the depth is near = dark: flip it
               'sharp': False,             # Samsung Portrait photo: the unblurred copy instead of the phone's blurred one
               'bokeh': 0.0,               # refocus: blur by depth distance from the sharp depth (refocus.py), 0..1
               'sharpat': None,            # the depth kept sharp by `bokeh`; None = linked to `focus` (the still point)
               'pop': 0.0,                 # local depth contrast (holo.pop): lifts small subjects off the ground
               'near': 1.0,                # depth that counts as the front (holo.limit_near); 1 = as computed
               'boosts': []}               # region depth boosts: [{'box': [x0,y0,x1,y1] fractions, 'amount': a}]
# tethered on the Portrait: its standalone videos' depth
PORTRAIT_TETHER_DEFAULTS = dict(GO_DEFAULTS, depthiness=DEFAULTS['depthiness'])
# 1st gen (landscape screens, mostly shown portrait photos): the whole photo with side bars by default
GEN1_TETHER_DEFAULTS = dict(PORTRAIT_TETHER_DEFAULTS, fit='pad')
FITS = ('crop', 'stretch', 'pad')


import sources  # noqa: E402
import effects  # noqa: E402


def is_rgbd(path):
    return sources.kind_of(path) == 'rgbd'


def photos_in(folder):
    """One entry per picture (a photo and its _depth/_rgbd/_quilt files count as one)."""
    return sources.pictures_in(folder)


def path_store(p):
    """A photo path as saved: relative to the app folder when on the app's drive, else absolute."""
    if p and os.path.isabs(p) and os.path.splitdrive(p)[0].lower() == os.path.splitdrive(paths.ROOT)[0].lower():
        try:
            return os.path.relpath(p, paths.ROOT)
        except ValueError:
            pass
    return p


def path_load(p):
    return os.path.normpath(os.path.join(paths.ROOT, p)) if p and not os.path.splitdrive(p)[0] else p


def json_save(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def file_digest(path):
    with open(path, 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:16]


def base_digest(d):
    """A virtual copy '<digest>-v<N>' (same photo, own Go settings) -> the photo's digest."""
    return d if is_dv(d) else d.split('-v', 1)[0]


DV = 'dv:'                                           # playlist item: a video only on the Portrait ('dv:<mp4 name>')


def is_dv(d):
    return isinstance(d, str) and d.startswith(DV)


def pad_to(im, w, h, edge=False):
    """The whole picture scaled to fit inside w x h, centred: black bars (fit 'pad'). edge=True (the depth):
    the bars repeat the picture's edge instead, so there is no depth step at the photo's border."""
    import numpy as np
    from PIL import Image
    s = min(w / im.width, h / im.height)
    iw, ih = max(1, min(w, round(im.width * s))), max(1, min(h, round(im.height * s)))
    a = np.asarray(im.resize((iw, ih), Image.LANCZOS))
    x, y = (w - iw) // 2, (h - ih) // 2
    padw = ((y, h - ih - y), (x, w - iw - x)) + ((0, 0),) * (a.ndim - 2)
    a = np.pad(a, padw, mode='edge') if edge else np.pad(a, padw, mode='constant')
    return Image.fromarray(a)


class App:
    def __init__(self, device_dir=None):
        self.lock = threading.RLock()
        self.jobs = queue.Queue()
        self.device_dir = device_dir
        self.log_lines = []
        self.job = None                  # what the worker is doing right now
        self.device = None               # last device.read(), or None
        self.model = None
        os.makedirs(os.path.join(LIB, 'videos'), exist_ok=True)
        os.makedirs(os.path.join(LIB, 'thumbs'), exist_ok=True)
        os.makedirs(os.path.join(LIB, 'calib'), exist_ok=True)
        os.makedirs(os.path.join(LIB, 'depth'), exist_ok=True)
        self.model_lock = threading.Lock()
        self._pick_lock = threading.Lock()        # one folder dialog at a time
        self.render_busy = None                   # digest whose still effect is being made
        try:                                      # the opt-in graphics card (Settings), before onnxruntime loads
            import gpu
            self.log('graphics card (DirectML): %s' % ('on: depth and face effects use it' if gpu.activate() else gpu.why))
        except Exception as e:  # noqa: BLE001
            self.log('graphics card check failed: %r' % e)
        self.go_init()
        self.index_path = os.path.join(LIB, 'index.json')
        try:
            with open(self.index_path, encoding='utf-8') as f:
                self.items = json.load(f)
        except (OSError, ValueError):
            self.items = {}
        for it in self.items.values():
            it['source'] = path_load(it.get('source'))
        for it in self.items.values():   # work interrupted by a restart is queued again
            if it['status'] not in ('ready', 'error'):
                it['status'] = 'queued'
                self.jobs.put(('convert', it['id']))
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.watch_device, daemon=True).start()
        threading.Thread(target=self.go_worker, daemon=True).start()
        threading.Thread(target=self.go_ticker, daemon=True).start()
        threading.Thread(target=self.warm_up, daemon=True).start()
        threading.Thread(target=self.loop_worker, daemon=True).start()
        threading.Thread(target=self.drop_turned_twice, daemon=True).start()

    def warm_up(self):
        """Load the depth model and compile it for the region-boost input shape in the background,
        so the first boost doesn't wait ~30 s for the GPU (2 s afterwards)."""
        import depthmap
        from PIL import Image
        time.sleep(5)
        try:
            with self.model_lock:
                self.ensure_model(GO_DEFAULTS['model'])
                if depthmap.load.device != 'cpu':
                    t = time.time()
                    depthmap.predict(self.model[1], self.model[2], Image.new('RGB', (518, 518), (128, 128, 128)))
                    self.log('depth model warmed up for region boosts (%.0fs)' % (time.time() - t))
        except Exception as e:  # noqa: BLE001
            self.log('warm-up failed: %s' % e)

    # ---- bookkeeping -------------------------------------------------------------------------
    def log(self, msg):
        with self.lock:
            self.log_lines.append(time.strftime('%H:%M:%S ') + msg)
            del self.log_lines[:-300]
        try:
            print(msg, flush=True)
        except (UnicodeEncodeError, OSError):         # a console that can't show a character (■, some file names)
            try:                                      # must never stop the caller: print what it can
                enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
                print(msg.encode(enc, 'replace').decode(enc, 'replace'), flush=True)
            except Exception:                         # noqa: BLE001 - no console at all
                pass

    def save(self):
        with self.lock:
            json_save(self.index_path, {k: dict(it, source=path_store(it.get('source'))) for k, it in self.items.items()})

    def set_job(self, **kw):
        with self.lock:
            self.job = dict(kw, t=time.time()) if kw else None

    def state(self):
        with self.lock:
            dev = self.device
            items = sorted(self.items.values(), key=lambda i: i['added'], reverse=True)
            return {'items': items, 'device': dev and {k: v for k, v in dev.items() if k != 'entries'},
                    'job': self.job, 'queued': self.jobs.qsize(), 'log': self.log_lines[-80:],
                    'syncDone': getattr(self, 'sync_done', None),
                    'calibs': sorted(os.path.splitext(f)[0] for f in os.listdir(os.path.join(LIB, 'calib'))),
                    'go': self.go_state()}

    # ---- device ------------------------------------------------------------------------------
    def portrait(self):
        roots = [self.device_dir] if self.device_dir else device.find()
        roots = [r for r in roots if r and device.is_portrait(r)]
        return device.Portrait(roots[0], paths.BACKUP) if roots else None

    def rescan(self, quiet=False):
        p = self.portrait()
        try:
            info = p.read() if p else None
        except OSError as e:
            info = None
            self.log('device read failed: %s' % e)
        with self.lock:
            was = self.device and self.device['root']
            self.device = info
        if info:
            path = os.path.join(LIB, 'calib', info['serial'] + '.json')
            if not os.path.exists(path):
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(info['calib'], f, indent=1)
                self.log('saved the lens calibration of %s' % info['serial'])
            if not quiet and was != info['root']:
                self.log('Portrait %s found at %s: %d in playlist, %d videos on it, %.1f GB free' % (
                    info['serial'], info['root'], len(info['playlist']), len(info['files']), info['free'] / 1e9))
        elif was and not quiet:
            self.log('Portrait disconnected')
        return info

    def watch_device(self):
        while True:
            if not self.job or self.job.get('kind') != 'sync':
                self.rescan(quiet=False)
            try:
                self.go_rescan()
            except Exception as e:  # noqa: BLE001
                self.log('Go check failed: %s' % e)
            time.sleep(3)

    # ---- library -----------------------------------------------------------------------------
    def add(self, paths, settings=None):
        """Returns a one-line summary for the page."""
        files, missing = [], []
        for p in paths:
            p = p.strip().strip('"')
            if os.path.isdir(p):
                files += photos_in(p)
            elif os.path.isfile(p):
                files.append(p)
            elif p:
                missing.append(p)
                self.log('not found: %s' % p)
        if files and not ((self.device and self.device['serial']) or self.default_serial()):
            msg = 'Nothing added: the Portrait\'s lens calibration is unknown. Connect the Portrait once.'
            self.log(msg)
            return msg
        added = sum(1 for f in files if self.add_one(f, dict(DEFAULTS, **(settings or {}))))
        msg = 'Added %d of %d photo(s) for the Portrait' % (added, len(files))
        if len(files) > added:
            msg += ' (%d already in the library)' % (len(files) - added)
        if missing:
            msg += '; not found: %s' % ', '.join(missing)
        if not files and not missing:
            msg = 'No photos found there'
        self.log(msg)
        return msg

    def add_one(self, path, settings, serial=None):
        serial = serial or (self.device and self.device['serial']) or self.default_serial()
        if not serial:
            self.log('no lens calibration yet: connect the Portrait once, then add photos')
            return False
        with open(path, 'rb') as f:
            digest = hashlib.sha1(f.read()).hexdigest()[:16]
        iid = self.item_id(digest, serial, settings)
        with self.lock:
            if iid in self.items:
                return False
            name = os.path.basename(path)
            taken = {i['name'] for i in self.items.values() if i['digest'] != digest}
            stem, ext = os.path.splitext(name)
            n = 2
            while name in taken:                  # a different photo with the same file name
                name = '%s (%d)%s' % (stem, n, ext); n += 1
            versions = [i for i in self.items.values() if i['digest'] == digest]
            if versions:                          # same photo, other settings: a distinct device name
                name = '%s [d%.3g f%.2g]%s' % (stem, settings['depthiness'], settings['focus'], ext)
            lp = settings.get('loop')
            if lp:                                # a loop effect: its own video, named by effect + settings
                st, ex = os.path.splitext(name)
                name = '%s [%s %s]%s' % (st, lp['name'], hashlib.sha1(json.dumps(lp['params'], sort_keys=True).encode()).hexdigest()[:4], ex)
            rf = settings.get('render')
            if rf:                                # a still effect: likewise (e.g. "[expression Smile 3f2a]")
                st, ex = os.path.splitext(name)
                label = re.sub(r'[^\w -]+', '', str((rf.get('params') or {}).get('expression', '')))[:20]
                name = '%s [%s%s %s]%s' % (st, rf['name'], ' ' + label if label else '',
                                          hashlib.sha1(json.dumps(rf['params'], sort_keys=True).encode()).hexdigest()[:4], ex)
            self.items[iid] = {'id': iid, 'name': name, 'source': path, 'digest': digest, 'serial': serial,
                               'settings': settings, 'status': 'queued', 'error': None, 'added': time.time(),
                               'mp4': name + device.SUFFIX, 'size': 0, 'seconds': None}
        self.save()
        self.jobs.put(('convert', iid))
        return True

    @staticmethod
    def item_id(digest, serial, settings):
        k = [digest, serial, settings['model'], round(settings['depthiness'], 4), round(settings['focus'], 3)]
        if settings.get('loop'):                     # only loop items carry it: older ids stay the same
            k.append(settings['loop'])
        if settings.get('render'):                   # likewise a still effect
            k.append({'render': settings['render']})
        key = json.dumps(k, sort_keys=True)
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def default_serial(self):
        """The one known Portrait calibration (Go calibrations don't count here)."""
        cal = [s for s, c in self.calibs().items() if device.is_portrait_calib(c)]
        return cal[0] if len(cal) == 1 else None

    def calibs(self):
        out = {}
        for f in sorted(os.listdir(os.path.join(LIB, 'calib'))):
            try:
                with open(os.path.join(LIB, 'calib', f), encoding='utf-8') as fh:
                    out[os.path.splitext(f)[0]] = json.load(fh)
            except (OSError, ValueError):
                pass
        return out

    # ---- depth, cached per photo and shared by every device ------------------------------------
    def ensure_model(self, model):
        """Load the depth model (call with model_lock held)."""
        import depthmap
        if not self.model or self.model[0] != model:
            self.log('loading depth model %s' % model)
            import torch
            torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))
            self.model = (model,) + tuple(depthmap.load(model))
            self.log('depth model on %s' % depthmap.load.device)

    def boost_depth(self, photo, depth, digest, model, boosts):
        """Region depth boost: the model runs again on each box (cached), merged in by holo.region_boost."""
        import depthmap, holo
        from PIL import Image
        if not boosts:
            return depth
        boxes, cds, amts = [], [], []
        for b in boosts:
            x0, y0, x1, y1 = b['box']
            pbox = (round(x0 * photo.width), round(y0 * photo.height), round(x1 * photo.width), round(y1 * photo.height))
            dbox = (round(x0 * depth.width), round(y0 * depth.height), round(x1 * depth.width), round(y1 * depth.height))
            key = hashlib.sha1(json.dumps([base_digest(digest), model, b['box']]).encode()).hexdigest()[:10]
            path = os.path.join(LIB, 'depth', '%s_%s_box%s.png' % (base_digest(digest), model, key))
            if os.path.exists(path):
                cd = Image.open(path).convert('L')
            else:
                crop = photo.crop(pbox)
                with self.model_lock:
                    self.ensure_model(model)
                    # one fixed input shape: the GPU compiles once per shape (~40 s), and boxes vary
                    sq = crop.resize((518, 518), Image.BICUBIC)
                    cd = depthmap.to_gray(depthmap.predict(self.model[1], self.model[2], sq)).resize(crop.size, Image.BILINEAR)
                cd.save(path)
            boxes.append(dbox); cds.append(cd); amts.append(b['amount'])
        return holo.region_boost(depth, cds, boxes, amts)

    def sib_of(self, source, names=None):
        """The picture's files (photo / quilt / rgbd / depth), cached: the state page asks every second.
        names: its folder's listing, when the caller has it (big folders: one listing, not one per photo)."""
        cache = self.__dict__.setdefault('_sib', {})
        if source not in cache:
            cache[source] = sources.siblings(source, names)
        return cache[source]

    def kind(self, source, prefer='auto'):
        return sources.best(self.sib_of(source), prefer)

    def quilt_for(self, source):
        """(image, cols, rows, aspect) of the picture's quilt."""
        from PIL import Image
        q = self.sib_of(source)['quilt']
        return (Image.open(q).convert('RGB'),) + sources.quilt_layout(q)

    def picture_thumb(self, source):
        from PIL import Image, ImageOps
        sib = self.sib_of(source)
        if sib['photo']:
            return sources.upright(Image.open(sib['photo'])).convert('RGB')
        if sib['rgbd']:
            im = Image.open(sib['rgbd']).convert('RGB')
            return im.crop((0, 0, im.width // 2, im.height))
        import holo
        img, cols, rows, _ = self.quilt_for(source)
        return holo.quilt_thumb(img, cols, rows)

    def depth_for(self, source, digest, model, prefer='depth', sharp=False):
        """(upright RGB photo, depth image L) by the fastest route: an RGB-D file, a photo + its depth
        map, else the depth model (computed once per photo + model, cached). prefer='model' always
        uses our model on the original photo. A Samsung Portrait photo gives the phone's blurred
        photo, or with sharp=True its unblurred copy (our model always reads the unblurred one)."""
        import depthmap
        from PIL import Image, ImageOps
        sib = self.sib_of(source)
        route = sources.best(sib, 'model' if prefer == 'model' else 'depth')
        if route == 'rgbd':                          # photo | depth side by side: nothing to compute
            im = Image.open(sib['rgbd']).convert('RGB')
            half = im.width // 2
            return im.crop((0, 0, half, im.height)), im.crop((half, 0, 2 * half, im.height)).convert('L')
        if route is None:
            raise RuntimeError('only a quilt exists for this picture: no photo or depth to adjust')
        shown = None                                 # the photo shown, when not the one the depth is made from
        if sib.get('samsung'):
            photo, sdepth = sources.samsung_read(sib['samsung'])     # unblurred
            if not sharp:
                shown = sources.upright(Image.open(sib['samsung'])).convert('RGB')
                if shown.size != photo.size:
                    shown = shown.resize(photo.size, Image.LANCZOS)
            if route == 'samsung':
                return shown or photo, sdepth
        else:
            photo = sources.upright(Image.open(sib['photo'])).convert('RGB')
        if route == 'photo+depth':
            return shown or photo, Image.open(sib['depth']).convert('L').resize(photo.size, Image.BILINEAR)
        path = os.path.join(LIB, 'depth', '%s_%s.png' % (base_digest(digest), model))
        if os.path.exists(path):
            return shown or photo, Image.open(path).convert('L')
        with self.model_lock:
            self.ensure_model(model)
            depth = depthmap.to_gray(depthmap.predict(self.model[1], self.model[2], photo))
        depth.save(path + '.tmp.png')
        os.replace(path + '.tmp.png', path)
        return shown or photo, depth

    def remove(self, iid):
        with self.lock:
            it = self.items.pop(iid, None)
        if it:
            for p in (self.video(it), os.path.join(LIB, 'thumbs', iid + '.jpg')):
                if os.path.exists(p):
                    os.remove(p)
            self.save()
            self.log('removed %s from the library (the device is not changed)' % it['name'])

    def video(self, it):
        return os.path.join(LIB, 'videos', it['id'] + '.mp4')

    def thumb(self, iid):
        path = os.path.join(LIB, 'thumbs', iid + '.jpg')
        if not os.path.exists(path):
            im = self.picture_thumb(self.items[iid]['source'])
            im.thumbnail((240, 320))
            im.save(path, quality=85)
        return path

    # ---- worker: conversions and syncs, one at a time ---------------------------------------
    def worker(self):
        while True:
            kind, arg = self.jobs.get()
            # Go frames first: someone is waiting to see them; Portrait videos are background work
            while kind == 'convert' and (self.go_busy or not self.go_jobs.empty()):
                time.sleep(0.5)
            try:
                if kind == 'convert':
                    self.convert(arg)
                elif kind == 'sync':
                    self.sync(arg)
                elif kind == 'delete':
                    self.delete_parked(arg)
            except Exception as e:  # noqa: BLE001 - shown in the page, never kills the worker
                self.log('ERROR in %s: %s' % (kind, e))
                traceback.print_exc()
                if kind == 'convert' and arg in self.items:
                    with self.lock:
                        self.items[arg].update(status='error', error=str(e))
                    self.save()
                if kind == 'sync':
                    self.sync_done = {'at': time.time(), 'ok': False, 'msg': 'Apply to the Portrait failed at %s: %s' % (time.strftime('%H:%M'), e)}
            finally:
                self.set_job()

    def step(self, it, status):
        with self.lock:
            it['status'] = status
        self.set_job(kind='convert', id=it['id'], name=it['name'], step=status)

    def convert(self, iid):
        import holo
        from PIL import Image
        it = self.items.get(iid)
        if not it:
            return
        t0 = time.time()
        s = it['settings']
        with open(os.path.join(LIB, 'calib', it['serial'] + '.json'), encoding='utf-8') as f:
            calib = json.load(f)
        frame = os.path.join(LIB, 'videos', iid + '.frame.png')
        if s.get('loop') and self.kind(it['source'], s.get('source', 'auto')) != 'quilt':
            self.convert_loop(it, calib)
            with self.lock:
                it.update(status='ready', error=None, size=os.path.getsize(self.video(it)), seconds=round(time.time() - t0, 1))
            self.save()
            return
        if self.kind(it['source'], s.get('source', 'auto')) == 'quilt':     # finished views: no depth step
            self.step(it, 'render')
            img, cols, rows, aspect = self.quilt_for(it['source'])
            Image.fromarray(holo.render_quilt(img, cols, rows, aspect, calib)).save(frame)
            it['from'] = 'quilt'
        else:
            self.step(it, 'depth')
            photo, depth = self.depth_for(it['source'], it['digest'], s['model'])
            if s.get('render'):
                photo, depth = self.portrait_render_fx(it, photo, depth, calib)
            self.step(it, 'render')
            Image.fromarray(holo.render(photo, depth, calib, s['depthiness'], s['focus'])).save(frame)
            it['from'] = self.kind(it['source'], 'depth')
        self.step(it, 'encode')
        holo.encode(frame, self.video(it) + '.tmp.mp4')
        os.replace(self.video(it) + '.tmp.mp4', self.video(it))
        os.remove(frame)
        with self.lock:
            it.update(status='ready', error=None, size=os.path.getsize(self.video(it)), seconds=round(time.time() - t0, 1))
        self.save()
        self.log('converted %s in %.1fs (%.1f MB)' % (it['name'], it['seconds'], it['size'] / 1e6))

    def portrait_render_fx(self, it, photo, depth, calib):
        """A Portrait item's still effect (expression) on its photo, fitted to the Portrait's screen first
        (as on the tethered display). Raises if the effect can't run here (the item shows the error)."""
        import holo
        rf = it['settings']['render']
        mod = effects.get(rf.get('name'))
        if not mod or mod.EFFECT['kind'] != 'render':
            raise RuntimeError('still effect %s not found' % rf.get('name'))
        ok, why = effects.available(rf['name'])
        if not ok:
            raise RuntimeError('%s: %s' % (mod.EFFECT['label'], why))
        w, h = int(calib['screenW']), int(calib['screenH'])
        photo, depth = holo.fit_image(photo.convert('RGB'), w, h), holo.fit_image(depth.convert('L'), w, h)
        self.step(it, mod.EFFECT['label'])
        r = mod.apply(photo, depth, effects.clean(rf['name'], rf.get('params')), dict(self.fx_ctx(it['serial']), digest=it['digest']))
        if len(r) > 2 and r[2]:
            self.log('%s for %s: %s' % (mod.EFFECT['label'], it['name'], r[2]))
        return r[0], r[1]

    def convert_loop(self, it, calib):
        """A Portrait video that loops a loop effect: the effect's frames, each rendered, encoded as a sequence."""
        import holo, loops
        from PIL import Image
        s = it['settings']
        name = s['loop']['name']
        mod = effects.get(name)
        ok, why = effects.available(name) if mod else (False, 'effect %s not found' % name)
        if not ok:
            raise RuntimeError(why)
        params = effects.clean(name, s['loop'].get('params'))
        self.step(it, 'depth')
        photo, depth = self.depth_for(it['source'], it['digest'], s['model'])
        w, h = int(calib['screenW']), int(calib['screenH'])
        photo, depth = holo.fit_image(photo.convert('RGB'), w, h), holo.fit_image(depth.convert('L'), w, h)
        if s.get('render'):                          # a still effect first: the loop starts from it
            photo, depth = self.portrait_render_fx(it, photo, depth, calib)
        self.step(it, mod.EFFECT['label'])
        pairs = mod.frames(photo, depth, params, dict(self.fx_ctx(it['serial']), digest=it['digest']))
        tmp = os.path.join(LIB, 'videos', it['id'] + '.loop')
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        try:
            pngs = []
            for k, (ph, dp) in enumerate(pairs):
                self.step(it, 'render %d/%d' % (k + 1, len(pairs)))
                pngs.append(os.path.join(tmp, '%04d.png' % k))
                Image.fromarray(holo.render(ph, dp, calib, s['depthiness'], s['focus'])).save(pngs[-1], compress_level=1)
            self.step(it, 'encode')
            fps = mod.fps(params) if callable(getattr(mod, 'fps', None)) else float(params.get('fps', 10))
            loops.encode_loop(pngs, self.loop_order(mod, len(pngs)), fps, self.video(it) + '.tmp.mp4')
            os.replace(self.video(it) + '.tmp.mp4', self.video(it))
            it['from'] = 'loop:' + name
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def plan(self, wanted):
        """What Apply would do: copies needed, unknown names, space."""
        dev = self.device
        if not dev:
            return {'error': 'no Portrait connected'}
        by_mp4 = {i['mp4']: i for i in self.items.values()}
        copy, missing, waiting = [], [], []
        for n in wanted:
            if n in dev['files']:
                continue
            it = by_mp4.get(n)
            if not it:
                missing.append(n)
            elif it['status'] != 'ready':
                waiting.append(n)
            else:
                copy.append({'mp4': n, 'id': it['id'], 'size': it['size']})
        need = sum(c['size'] for c in copy)
        return {'copy': copy, 'copyBytes': need, 'missing': missing, 'waiting': waiting,
                'free': dev['free'], 'fits': need + (8 << 20) < dev['free'],
                'changed': wanted != dev['playlist']}

    def sync(self, wanted):
        p = self.portrait()
        if not p:
            raise RuntimeError('no Portrait connected')
        self.set_job(kind='sync', step='reading the device')
        self.rescan(quiet=True)
        plan = self.plan(wanted)
        if plan.get('error') or plan['missing'] or plan['waiting']:
            raise RuntimeError(plan.get('error') or 'not ready: %s' % ', '.join(plan['missing'] + plan['waiting']))
        if not plan['fits']:
            raise RuntimeError('not enough space on the device: need %.1f MB, %.1f MB free; delete parked videos first'
                               % (plan['copyBytes'] / 1e6, plan['free'] / 1e6))
        t0 = time.time()
        bak = p.backup()
        self.log('playlists backed up to %s' % bak)
        for k, c in enumerate(plan['copy'], 1):
            it = self.items[c['id']]
            label = 'copying %d of %d: %s' % (k, len(plan['copy']), c['mp4'])

            def progress(done, total, label=label):
                self.set_job(kind='sync', step=label, done=done, total=total)
            progress(0, c['size'])
            t = time.time()
            p.copy_in(self.video(it), c['mp4'], progress)
            self.log('copied %s (%.1f MB, %.1fs)' % (c['mp4'], c['size'] / 1e6, time.time() - t))
        if plan['changed'] or plan['copy']:
            self.set_job(kind='sync', step='writing the playlist')
            p.write_playlist(wanted, self.device.get('entries', []))
        self.rescan(quiet=True)
        self.log('applied: %d in playlist, %d copied, %.1fs' % (len(wanted), len(plan['copy']), time.time() - t0))
        self.sync_done = {'at': time.time(), 'ok': True, 'msg': 'Applied to the Portrait at %s: %d video(s) in its playlist, %d copied (%.0f s). You can unplug it.' % (
            time.strftime('%H:%M'), len(wanted), len(plan['copy']), time.time() - t0)}

    # ---- videos already on the Portrait: thumbnails, and showing one live -------------------
    def dev_frame_path(self, name):
        """Where dev_frame caches a video's frame (None: not on the connected Portrait)."""
        dev = self.device
        if not dev or name not in dev['files'] or not name.endswith(device.SUFFIX):
            return None
        key = hashlib.sha1(('%s|%d' % (name, dev['files'][name])).encode()).hexdigest()[:16]
        return os.path.join(LIB, 'devframes', dev['serial'], key + '.png')

    def dev_frame(self, name):
        """The native frame of a video on the connected Portrait (cached; the drive is only read).
        Studio's videos double each column (3072 coded for 1536), so pairs are averaged back."""
        import subprocess, numpy as np, holo
        from PIL import Image
        dev = self.device
        out = self.dev_frame_path(name)
        if not out:
            raise RuntimeError('not a video on the connected Portrait')
        key = os.path.splitext(os.path.basename(out))[0]
        if os.path.exists(out):
            return out, key
        w, h = int(dev['calib']['screenW']), int(dev['calib']['screenH'])
        sem = self.__dict__.setdefault('_dev_sem', threading.Semaphore(2))   # a list of thumbnails: 2 decodes at a time
        with sem:
            if os.path.exists(out):
                return out, key
            r = subprocess.run([holo.FFMPEG, '-hide_banner', '-loglevel', 'error', '-ss', '0.5', '-i', os.path.join(dev['root'], name),
                            '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                           capture_output=True, creationflags=0x08000000)
        raw = r.stdout
        if r.returncode or len(raw) not in (2 * w * h * 3, w * h * 3):
            raise RuntimeError('could not read a frame of %s (%s)' % (name, (r.stderr or b'').decode(errors='replace').strip()[-200:]))
        a = np.frombuffer(raw, np.uint8).reshape(h, -1, 3)
        if a.shape[1] == 2 * w:
            a = ((a[:, 0::2].astype(np.uint16) + a[:, 1::2]) // 2).astype(np.uint8)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = '%s.%d.tmp.png' % (out, threading.get_ident())
        Image.fromarray(a).save(tmp, compress_level=1)
        os.replace(tmp, out)
        return out, key

    def dev_thumb(self, name):
        """A thumbnail of a Portrait video: the centre view picked out of its interleaved frame."""
        import numpy as np, holo
        from PIL import Image
        frame, key = self.dev_frame(name)
        out = os.path.join(LIB, 'thumbs', 'dv_%s.jpg' % key)
        if not os.path.exists(out):
            a = np.asarray(Image.open(frame).convert('RGB'), np.float32)
            z = holo.view_phase(self.device['calib'])
            m = (np.abs(z - 0.5) < 0.03).astype(np.float32)   # sub-pixels seen from straight ahead
            b = 8
            h, w = (a.shape[0] // b) * b, (a.shape[1] // b) * b
            num = (a[:h, :w] * m[:h, :w]).reshape(h // b, b, w // b, b, 3).sum((1, 3))
            den = m[:h, :w].reshape(h // b, b, w // b, b, 3).sum((1, 3))
            im = Image.fromarray(np.clip(num / np.maximum(den, 1), 0, 255).astype(np.uint8))
            tmp = '%s.%d.tmp.jpg' % (out, threading.get_ident())
            im.save(tmp, quality=85)
            os.replace(tmp, out)
        return out

    def dev_show(self, name):
        """Show a video already on the Portrait (its first frame) in the live window; the slideshow pauses."""
        if not (self.go and self.device and self.go['serial'] == self.device['serial']):
            return 'show it live: the Portrait must be connected as a display (HDMI) too'
        if not self.go_window_open():
            self.go_open(True)
        frame, _ = self.dev_frame(name)
        with self.lock:
            self.show.update(playing=False, dev=frame)
        self.go_display()
        self.log('showing %s from the Portrait (the slideshow is paused; step or play to go back)' % device.source_name(name))

    def dv_live(self, d):
        """Can the live window show this Portrait-only video? (its Portrait tethered + its drive connected)"""
        return bool(self.go and self.device and self.go['serial'] == self.device['serial']
                    and d[len(DV):] in self.device['files'])

    def dv_thumb(self, d):
        """Thumbnail of a Portrait-only playlist item; a copy by name is kept, so it shows unplugged too."""
        import shutil
        name = d[len(DV):]
        keep = os.path.join(LIB, 'thumbs', 'dvn_%s.jpg' % hashlib.sha1(name.encode()).hexdigest()[:16])
        if self.device and name in self.device['files']:
            try:
                th = self.dev_thumb(name)
                if not os.path.exists(keep) or os.path.getmtime(th) > os.path.getmtime(keep):
                    shutil.copyfile(th, keep)
            except (OSError, RuntimeError):
                pass
        return keep if os.path.exists(keep) else None

    def delete_parked(self, name):
        p = self.portrait()
        if not p:
            raise RuntimeError('no Portrait connected')
        if name in (self.device or {}).get('playlist', []):
            raise RuntimeError('%s is in the playlist; remove it from the playlist first' % name)
        self.set_job(kind='sync', step='deleting %s' % name)
        p.delete(name)
        self.rescan(quiet=True)
        self.log('deleted parked video %s from the device' % name)

    # ---- Go: tethered slideshow on the Go's own display ---------------------------------------
    def go_init(self):
        import goview
        self.go = None                       # connected Go: {'serial', 'root', 'rect'}
        self.go_path = os.path.join(LIB, 'go.json')
        try:
            with open(self.go_path, encoding='utf-8') as f:
                self.go_cfg = json.load(f)
        except (OSError, ValueError):
            self.go_cfg = {}
        self.go_cfg.setdefault('sources', {})        # digest -> photo path (absolute in memory, see path_store)
        self.go_cfg['sources'] = {d: path_load(p) for d, p in self.go_cfg['sources'].items()}
        if 'playlists' not in self.go_cfg:           # named playlists on this PC; 'active' plays on the Go
            self.go_cfg['playlists'] = [{'id': 'p1', 'name': 'Go slideshow', 'items': self.go_cfg.get('playlist', [])}]
            self.go_cfg['active'] = 'p1'
        self.go_cfg.pop('playlist', None)
        self.go_cfg.setdefault('interval', 10)
        self.go_cfg.setdefault('cacheMB', 3000)       # Go frames kept on disk; least recently shown go first
        # slideshow position: its own small file, so stepping doesn't rewrite go.json (was in go.json)
        self.resume_path = os.path.join(LIB, 'resume.json')
        try:
            with open(self.resume_path, encoding='utf-8') as f:
                self.resume = json.load(f)
        except (OSError, ValueError):
            self.resume = self.go_cfg.get('resume') or {}
        self.resume = {'open': bool(self.resume.get('open')), 'index': int(self.resume.get('index', 0))}
        self.go_cfg.pop('resume', None)
        self.resume_saved = (dict(self.resume), time.time())
        self.export_job = None
        self.go_jobs = queue.PriorityQueue()         # (priority, seq, digest); 0 = being looked at
        self.go_seq = 0
        self.go_busy = None                          # digest being rendered
        self.go_errors = {}
        self.loop_jobs = queue.Queue()               # digests whose loop effect frames are to be made
        self.loop_status = {}                        # digest -> {'state': queued|making|error, 'done', 'total', 'error', 'dir'}
        self.viewer = goview.Viewer(on_key=self.go_key)
        self.splash = None                           # token while the "found" welcome card is on (splash_show)
        self.show = {'index': self.resume['index'], 'playing': False, 'changed': 0.0, 'shown': None}

    RESUME_EVERY = 60          # s: the position alone is saved at most this often while playing
    SPLASH_SECONDS = 6         # s the "found" welcome card stays on a newly found device

    def go_window_open(self):
        """The slideshow window is open (the welcome card alone does not count)."""
        return self.viewer.is_open and not self.splash

    def splash_frame(self, serial, name, empty=False):
        """The welcome card as a native frame for this device: text standing out in front of a flat
        background, so it also shows the lens calibration works. empty=True: the "playlist is empty" card.
        Cached in library\\splash."""
        import math
        import numpy as np
        import holo
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
        calib = self.calibs()[serial]
        w, h = int(calib['screenW']), int(calib['screenH'])
        path = os.path.join(LIB, 'splash', '%s_%dx%d_%s.png' % (serial, w, h, 'empty3' if empty else 'v3'))
        if os.path.exists(path):
            return np.asarray(Image.open(path).convert('RGB'))
        # Built in layers, so text never tears or doubles between views (v1 put the text in front of a flat
        # background in one depth map: thin letters broke into "blinds" from the side, user 2026-12-17):
        # 1. background (dots + frame) recessed behind the screen, rendered alone (no text to smear into it);
        # 2. a glow, then the title as a neon tube: rounded depth (edges on the screen plane, the middle of each
        #    stroke slightly nearer, kept under ~0.7 of the stroke's half width at the outermost views);
        # 3. the small lines flat on the screen plane (no shift in any view).
        u = min(w, h)
        dep = self.go_defaults(serial)['depthiness']
        rng = np.random.default_rng(7)
        bg = Image.new('RGB', (w, h), (10, 12, 32))
        bp = ImageDraw.Draw(bg)
        for _ in range(max(60, int(260 * w * h / (3840 * 2160)))):
            x, y, r = int(rng.integers(0, w)), int(rng.integers(0, h)), max(2, int(rng.integers(3, 9)) * u // 2160)
            v = int(rng.integers(70, 160))
            bp.ellipse((x - r, y - r, x + r, y + r), fill=(v // 2, v // 2 + 20, v + 60))
        m = u // 25
        bp.rectangle((m, m, w - m, h - m), outline=(60, 90, 160), width=max(2, u // 200))
        out = holo.render(bg, Image.new('L', (w, h), 0), calib, depthiness=dep, focus=0.5).astype(np.float32)

        def font(size):
            for f in ('segoeuib.ttf', 'arialbd.ttf', 'segoeui.ttf', 'arial.ttf'):
                try:
                    return ImageFont.truetype(f, size)
                except OSError:
                    pass
            return ImageFont.load_default()

        ft = font(u // 7)
        small = [('Looking Glass %s found' % name, font(u // 18), (255, 255, 255)),
                 (serial, font(u // 30), (190, 200, 225)),
                 ('Start the slideshow from the Live tab', font(u // 30), (190, 200, 225))]
        if empty:
            small = [('This playlist is empty', font(u // 18), (255, 255, 255)),
                     ('Add photos to it, or choose another playlist', font(u // 30), (190, 200, 225))]
        lines = [('Holodeck', ft, None)] + small
        d0 = ImageDraw.Draw(Image.new('L', (1, 1)))
        sizes = [d0.textbbox((0, 0), t, font=f, stroke_width=2) for t, f, _ in lines]
        gap = u // 30
        y = (h - sum(b[3] - b[1] for b in sizes) - gap * (len(lines) - 1)) // 2
        pos = []
        for b in sizes:
            pos.append(((w - (b[2] - b[0])) // 2 - b[0], y - b[1]))
            y += b[3] - b[1] + gap
        # the neon title
        tm = Image.new('L', (w, h))
        ImageDraw.Draw(tm).text(pos[0], 'Holodeck', font=ft, fill=255, stroke_width=3, stroke_fill=255)
        a = np.asarray(tm, np.float32) / 255
        sw = max(2, u // 63)                         # about a title stroke's half width, px
        prof = np.sqrt(np.clip((np.asarray(tm.filter(ImageFilter.GaussianBlur(sw / 2)), np.float32) / 255 - 0.5) * 2, 0, 1)) * a
        glow = np.asarray(tm.filter(ImageFilter.GaussianBlur(sw * 1.6)), np.float32)[..., None] / 255
        # rainbow from left to right, its bands tilted 3 degrees (user 2026-12-17): red .. violet across the title
        tb = ImageDraw.Draw(Image.new('L', (1, 1))).textbbox(pos[0], 'Holodeck', font=ft, stroke_width=3)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        t = np.clip((xx - tb[0] + (yy - (tb[1] + tb[3]) / 2) * math.tan(math.radians(3))) / max(1, tb[2] - tb[0]), 0, 1)
        hue = t * 0.8 * 6                                  # HSV hue in sixths, full saturation and value
        rgb = np.stack([np.clip(np.abs(hue - 3) - 1, 0, 1), np.clip(2 - np.abs(hue - 2), 0, 1),
                        np.clip(2 - np.abs(hue - 4), 0, 1)], -1)
        del yy, xx, t, hue
        cyan = 40 + rgb * 215                             # the tube's colour at each pixel (name kept from v2)
        core = 255 * 0.55 + cyan * 0.45                   # the bright middle: whiter, still tinted
        out = out * (1 - 0.6 * glow) + cyan * 0.6 * glow
        crown = min(0.08, 1.4 * sw / max(1.0, dep * w))   # nearest depth step: outermost shift <= ~0.7 half width
        tube = Image.fromarray(np.clip(cyan * (1 - prof[..., None] ** 2) + core * prof[..., None] ** 2, 0, 255).astype(np.uint8))
        del rgb, cyan, core
        tdepth = Image.fromarray(np.clip(128 + prof * crown * 255, 0, 255).astype(np.uint8))
        tf = holo.render(tube, tdepth, calib, depthiness=dep, focus=128 / 255).astype(np.float32)
        out = out * (1 - a[..., None]) + tf * a[..., None]
        # the small lines, flat on the screen plane
        sm, st = Image.new('L', (w, h)), Image.new('RGB', (w, h))
        sp, mp = ImageDraw.Draw(st), ImageDraw.Draw(sm)
        for (t, f, col), p in zip(small, pos[1:]):
            sp.text(p, t, font=f, fill=col, stroke_width=2, stroke_fill=col)
            mp.text(p, t, font=f, fill=255, stroke_width=2, stroke_fill=255)
        s = np.asarray(sm, np.float32)[..., None] / 255
        frame = np.clip(out * (1 - s) + np.asarray(st, np.float32) * s + 0.5, 0, 255).astype(np.uint8)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Image.fromarray(frame).save(path)
        return frame

    def empty_show(self, serial):
        """The "playlist is empty" card, once made, if the window still shows the empty playlist. Never raises."""
        try:
            frame = self.splash_frame(serial, self.go_devname(serial), empty=True)
            if self.show['shown'] == 'empty-making' and self.go_current() is None and self.go_window_open():
                self.viewer.set_frame(frame)
                self.show['shown'] = 'empty'
        except Exception as e:  # noqa: BLE001 - the black screen stays
            self.log('could not show the empty-playlist card: %s' % e)
            if self.show['shown'] == 'empty-making':
                self.show['shown'] = 'empty'

    def splash_show(self, found, name):
        """Show the welcome card on a newly found device for SPLASH_SECONDS, unless the slideshow is opened
        meanwhile (Live tab, or a button on the device). Never raises."""
        try:
            frame = self.splash_frame(found['serial'], name)
            if self.viewer.is_open or self.go is not found:
                return                               # the slideshow got there first, or it went away again
            token = object()
            self.splash = token
            self.viewer.open(found['rect'])
            self.viewer.set_frame(frame)
            self.log('showing the welcome card on the %s' % name)
            time.sleep(self.SPLASH_SECONDS)
            if self.splash is token:
                self.splash = None
                self.viewer.close()
        except Exception as e:  # noqa: BLE001 - a missing welcome card must never stop anything
            self.splash = None
            self.log('could not show the welcome card: %s' % e)

    def go_remember(self, force=False):
        """Window state and position, so the slideshow comes back where it was (auto-resume).
        Opening/closing is saved at once; the photo index at most every RESUME_EVERY s."""
        self.resume = {'open': self.go_window_open(), 'index': self.show['index']}
        last, when = self.resume_saved
        if self.resume == last:
            return
        if force or self.resume['open'] != last['open'] or time.time() - when >= self.RESUME_EVERY:
            with self.lock:
                json_save(self.resume_path, self.resume)
            self.resume_saved = (dict(self.resume), time.time())

    TURN_CHECK = 1           # bump to check every known photo again for orientation fixes

    def drop_turned_twice(self):
        """Once (go_cfg 'turn_check'): photos whose pixels an editor turned but whose camera tag still says
        'turn' (sources.turned_already) were shown turned twice before r163. Their cached depth maps,
        thumbnails, frames, loops and still effects are removed, then remade upright as needed."""
        if self.go_cfg.get('turn_check', 0) >= self.TURN_CHECK:
            return
        from PIL import Image
        try:
            bad = {}
            for d, src in list(self.go_cfg['sources'].items()):
                try:
                    if sources.kind_of(src) == 'photo':
                        with Image.open(src) as im:
                            if sources.turned_already(im):
                                bad[base_digest(d)] = src
                except (OSError, ValueError):
                    continue                         # not on this PC now: checked again next time
            names = {}
            if bad:
                for p in bad.values():               # the Add photos gallery's thumbnail (by path + date)
                    st = os.stat(p)
                    names['f_%s' % hashlib.sha1(('%s|%d|%d' % (os.path.normcase(p), st.st_mtime, st.st_size)).encode()).hexdigest()[:16]] = 1
                gone = 0
                for sub in ('depth', 'thumbs', 'frames', 'loops', 'fx'):
                    for root, dirs, files in os.walk(os.path.join(LIB, sub), topdown=True):
                        for n in list(dirs):
                            if any(b in n for b in bad):
                                shutil.rmtree(os.path.join(root, n), ignore_errors=True); dirs.remove(n); gone += 1
                        for n in files:
                            if any(b in n for b in bad) or os.path.splitext(n)[0] in names:
                                try:
                                    os.remove(os.path.join(root, n)); gone += 1
                                except OSError:
                                    pass
                self.log('Orientation fix: %d photo(s) had been shown turned twice (an old editor turned them but left the camera tag); '
                         '%d cached file(s) removed, they are remade upright' % (len(bad), gone))
                self.go_queue_all()
            self.go_cfg['turn_check'] = self.TURN_CHECK
            self.go_save()
        except Exception as e:                       # never stops Holodeck; tried again next start
            self.log('Orientation check failed: %r' % e)

    def go_save(self):
        with self.lock:
            json_save(self.go_path, dict(self.go_cfg, sources={d: path_store(p) for d, p in self.go_cfg['sources'].items()}))

    def go_serial(self):
        """The connected display (Go or Portrait), else the last one tethered, else the one Go
        calibration seen before (frames can be made unplugged)."""
        if self.go:
            return self.go['serial']
        cals = self.calibs()
        if self.go_cfg.get('last') in cals:
            return self.go_cfg['last']
        gos = [s for s, c in cals.items() if device.calib_kind(c) == 'go']
        return gos[0] if len(gos) == 1 else None

    def _calib_info(self, serial):
        """(kind, name) of a known serial: 'portrait' | 'gen1' | 'go' and Go | Portrait | Large ..."""
        serial = serial or self.go_serial()
        kinds = self.__dict__.setdefault('_kinds', {})
        if serial and serial not in kinds:
            c = self.calibs().get(serial)
            if c is None:
                return 'go', 'Go'
            kinds[serial] = (device.calib_kind(c), device.calib_name(c))
        return kinds.get(serial, ('go', 'Go'))

    def go_kind(self, serial=None):
        """'portrait' | 'gen1' | 'go' for a tethered serial (from its calibration)."""
        return self._calib_info(serial)[0]

    def go_devname(self, serial=None):
        return self._calib_info(serial)[1]

    def go_defaults(self, serial=None):
        # the Portrait and the 1st gen (same 40° view cone, deeper blocks than the Go): the Portrait's depth
        kind = self.go_kind(serial)
        return GO_DEFAULTS if kind == 'go' else GEN1_TETHER_DEFAULTS if kind == 'gen1' else PORTRAIT_TETHER_DEFAULTS

    def gen1_calibs(self):
        """Calibrations of plugged-in 1st-generation units (read over USB once per plug-in); read
        errors are logged once each, never raised."""
        try:
            import lkg_hid
            out = lkg_hid.calibs()
        except Exception as e:                       # noqa: BLE001 - detection must never stop the scan
            out = [{'error': repr(e)}]
        said = self.__dict__.setdefault('_gen1_said', set())
        for c in out:
            if 'error' in c and c['error'] not in said:
                said.add(c['error'])
                self.log('1st-gen Looking Glass on USB, but its calibration could not be read: %s' % c['error'])
        return [dict(c, gen1=1) for c in out if 'error' not in c and c.get('screenW') and c.get('screenH')]

    def gen1_hint(self, c):
        """A 1st-gen unit is on USB but no monitor has its exact size: say how to fix it (once per plug-in)."""
        import goview
        key = (c.get('serial'), tuple(goview.monitors()))
        if self.__dict__.get('_gen1_hint') == key:
            return
        self._gen1_hint = key
        self.log('%s Looking Glass found on USB, but no display is set to %dx%d: in Windows display settings set '
                 'it to %dx%d at 100%% scale' % (device.calib_name(c), c['screenW'], c['screenH'], c['screenW'], c['screenH']))

    def go_rescan(self):
        import goview
        found = None
        roots = device.calib_roots()
        roots.sort(key=device.is_portrait)          # both plugged in: the Go first
        cands = [(device.read_calib(os.path.join(root, device.CALIB)), root) for root in roots]
        cands += [(c, None) for c in self.gen1_calibs()]   # 1st gen: calibration over USB, no drive
        for c, root in cands:
            rect = goview.find_monitor(int(c['screenW']), int(c['screenH']))
            if not rect and root is None:
                self.gen1_hint(c)
            if rect and c.get('serial'):
                found = {'serial': c['serial'], 'root': root, 'rect': rect, 'kind': device.calib_kind(c)}
                path = os.path.join(LIB, 'calib', c['serial'] + '.json')
                if not os.path.exists(path):
                    with open(path, 'w', encoding='utf-8') as f:
                        json.dump(c, f, indent=1)
                    self.log('saved the lens calibration of %s' % c['serial'])
                break
        was = self.go
        if not found and was:
            # the USB link can blink for a few seconds; 3 misses = gone
            self.go_misses = getattr(self, 'go_misses', 0) + 1
            if self.go_misses < 3:
                return
        self.go_misses = 0
        if found and was and found['serial'] != was['serial']:
            self.log('%s disconnected' % self.go_devname(was['serial']))
            self.viewer.close()
            was = None
        self.go = found
        if found and not was:
            name = self.go_devname(found['serial'])
            self.log('%s %s found: display at %d,%d (%dx%d)' % ((name, found['serial']) + tuple(found['rect'])))
            if self.go_cfg.get('last') != found['serial']:
                self.go_cfg['last'] = found['serial']
                self.go_save()
            self.go_queue_all()
            if self.resume.get('open') and not self.viewer.is_open:
                self.log('resuming the slideshow on the %s at photo %d' % (name, self.show['index'] + 1))
                self.go_open(True)
            elif not self.viewer.is_open:
                threading.Thread(target=self.splash_show, args=(found, name), daemon=True).start()
        elif was and not found:
            self.log('%s disconnected' % self.go_devname(was['serial']))
            self.splash = None
            self.viewer.close()

    # ---- playlists (on this PC) --------------------------------------------------------------
    def go_pl(self, pid=None):
        """A playlist by id; the active one (tethered on the Go) by default."""
        pid = pid or self.go_cfg.get('active')
        return next((p for p in self.go_cfg['playlists'] if p['id'] == pid), None)

    def go_list(self):
        """Photo digests of the active playlist, in play order (hidden ones included: they keep their place)."""
        p = self.go_pl()
        return p['items'] if p else []

    @staticmethod
    def pl_hidden(p):
        """The playlist's hidden photos (still in it, but skipped by the slideshow, packs and Send to Portrait)."""
        return set(p.get('hidden') or []) & set(p['items']) if p else set()

    def go_hidden(self):
        return self.pl_hidden(self.go_pl())

    def pl_hide(self, pid, digest, hidden):
        p = self.go_pl(pid)
        if not p or digest not in p['items']:
            return 'no such photo in that playlist'
        with self.lock:
            h = self.pl_hidden(p)
            if hidden:
                h.add(digest)
            else:
                h.discard(digest)
            p['hidden'] = [d for d in p['items'] if d in h]       # in playlist order, gone items dropped
            if not p['hidden']:
                p.pop('hidden')
        self.go_save()
        if not hidden and p is self.go_pl():
            self.go_queue(digest)                    # shown again: its frame is wanted

    def pl_new(self, name, copy_from=None):
        src = self.go_pl(copy_from) if copy_from else None
        pid = 'p%d' % int(time.time() * 1000)
        name = (name or '').strip() or ('%s (copy)' % src['name'] if src else 'New playlist')
        with self.lock:
            p = {'id': pid, 'name': name[:80], 'items': list(src['items']) if src else []}
            if src and self.pl_hidden(src):
                p['hidden'] = [d for d in src['items'] if d in self.pl_hidden(src)]
            self.go_cfg['playlists'].append(p)
        self.go_save()
        self.log('playlist "%s" created' % name)
        return pid

    def pl_rename(self, pid, name):
        p = self.go_pl(pid)
        if p and (name or '').strip():
            p['name'] = name.strip()[:80]
            self.go_save()

    def pl_delete(self, pid):
        p = self.go_pl(pid)
        if not p:
            return None
        if len(self.go_cfg['playlists']) == 1:
            return 'the last playlist can\'t be deleted'
        with self.lock:
            self.go_cfg['playlists'].remove(p)
            if self.go_cfg.get('active') == pid:
                self.go_cfg['active'] = self.go_cfg['playlists'][0]['id']
                self.show['index'] = 0
        self.go_save()
        self.log('playlist "%s" deleted (the photos are not touched)' % p['name'])
        self.go_queue_all()
        self.go_display()

    def pl_activate(self, pid):
        """Make this playlist the one shown on the Go (tethered)."""
        p = self.go_pl(pid)
        if not p:
            return
        with self.lock:
            self.go_cfg['active'] = pid
            self.show.update(index=0, compare=None, changed=time.time())
        self.go_save()
        self.log('the Go now plays "%s" (%d photos)' % (p['name'], len(p['items'])))
        self.go_queue_all()
        self.go_display()

    def portrait_items(self, mp4s):
        """Playlist items for Portrait videos, in order: the photo a video was made from on this PC (if it
        still exists), else the video itself ('dv:<name>', on the Portrait only). No duplicates."""
        serial = self.device and self.device['serial']
        by = {}
        with self.lock:
            for it in sorted(self.items.values(), key=lambda i: i['serial'] != serial):   # this Portrait's first
                by.setdefault(it['mp4'], it)
        out = []
        for m in mp4s or []:
            it = by.get(m)
            if it and os.path.exists(it['source']):
                d = it['digest']
                with self.lock:
                    self.go_cfg['sources'][d] = it['source']
            else:
                d = DV + m
            if d not in out:
                out.append(d)
        return out

    def pl_from_portrait(self, mp4s, name):
        """A new playlist from Portrait videos. Returns (playlist id, photos, Portrait-only videos)."""
        digests = self.portrait_items(mp4s)
        dvs = sum(1 for d in digests if is_dv(d))
        pid = self.pl_new(name or 'From the Portrait')
        with self.lock:
            self.go_pl(pid)['items'] = digests
        self.go_save()
        self.log('"%s" from the Portrait: %d photo(s), %d video(s) kept as they are on the Portrait' % (name, len(digests) - dvs, dvs))
        return pid, len(digests) - dvs, dvs

    def pl_add_portrait(self, pid, mp4s):
        """Append Portrait videos to a playlist (see portrait_items); returns a one-line summary."""
        pl = self.go_pl(pid)
        if not pl:
            return 'No such playlist'
        new = self.portrait_items(mp4s)
        with self.lock:
            add = [d for d in new if d not in pl['items']]
            pl['items'].extend(add)
        self.go_save()
        if pl is self.go_pl():
            for d in add:
                self.go_queue(d)
        dvs = sum(1 for d in add if is_dv(d))
        msg = 'Added %d of %d to "%s"' % (len(add), len(new), pl['name'])
        if dvs:
            msg += ' (%d as Portrait-only videos)' % dvs
        if len(new) > len(add):
            msg += ' (%d already in it)' % (len(new) - len(add))
        self.log(msg)
        return msg

    def pl_to_portrait(self, pid):
        """Convert the playlist's photos for the Portrait; returns their video names in order."""
        p = self.go_pl(pid)
        serial = (self.device and self.device['serial']) or self.default_serial()
        if not p or not serial:
            return None, 'the Portrait\'s lens calibration is unknown: connect the Portrait once'
        on_dev = set(self.device['files']) if self.device and self.device['serial'] == serial else set()
        mp4s = []
        hidden = self.pl_hidden(p)
        for d in p['items']:
            if d in hidden:                          # hidden in the playlist: not sent
                continue
            if is_dv(d):                             # already a video on the Portrait: as it is
                mp4s.append(d[len(DV):])
                continue
            src = self.go_cfg['sources'].get(d)
            if not src or not os.path.exists(src):
                continue
            lp = self.loop_of(d, serial)             # a loop effect: its own looping video
            want = {'name': lp[0].EFFECT['name'], 'params': lp[1]} if lp else None
            rf = self.render_of(d, serial)           # a still effect (expression): in the video too
            want_r = {'name': rf[0].EFFECT['name'], 'params': rf[1]} if rf else None
            fd = file_digest(src)                    # items are keyed by the file (a virtual copy shares it)
            with self.lock:                          # a video of this photo already on the Portrait (any depth settings,
                have = next((it['mp4'] for it in self.items.values()   # the same effects or none): keep it
                             if it['digest'] == fd and it['serial'] == serial and it['mp4'] in on_dev
                             and it['settings'].get('loop') == want and it['settings'].get('render') == want_r), None)
            if have:
                mp4s.append(have)
                continue
            settings = dict(DEFAULTS)
            if want:
                settings['loop'] = want
            if want_r:
                settings['render'] = want_r
            self.add_one(src, settings, serial)
            iid = self.item_id(fd, serial, settings)
            if iid in self.items:
                mp4s.append(self.items[iid]['mp4'])
        self.log('"%s" for the Portrait: %d video(s), converting the missing ones' % (p['name'], len(mp4s)))
        return mp4s, None

    # ---- per-photo edits, one set per screen shape: 'settings' = tall (Go, Portrait), 'settings_wide' = 1st gen.
    # A wide set starts as the tall one without crop and fit (their meaning differs on a wide screen); after its
    # first edit on a wide screen the photo has its own wide set. Display time and sway stay shared.
    WIDE_FRESH = ('crop', 'fit')

    def is_wide(self, serial=None):
        return self.go_kind(serial or self.go_serial()) == 'gen1'

    def go_sets(self, serial=None):
        """The {digest: own settings} dict of this device's screen shape (created if missing), to write to."""
        return self.go_cfg.setdefault('settings_wide' if self.is_wide(serial) else 'settings', {})

    def go_own(self, digest, serial=None):
        """This photo's own settings on this device's screen shape ({} = defaults). Read only."""
        if self.is_wide(serial):
            wide = self.go_cfg.get('settings_wide', {})
            if digest in wide:
                return wide[digest]
            return {k: v for k, v in self.go_cfg.get('settings', {}).get(digest, {}).items() if k not in self.WIDE_FRESH}
        return self.go_cfg.get('settings', {}).get(digest, {})

    def go_own_edit(self, digest, serial=None):
        """This photo's own settings to change (call with self.lock): a wide set is started from go_own."""
        sets = self.go_sets(serial)
        if digest not in sets:
            sets[digest] = json.loads(json.dumps(self.go_own(digest, serial)))
        return sets

    def go_tidy(self, sets, digest):
        """After an edit: an empty tall set is dropped (= defaults); an empty wide one is kept, since dropping it
        would bring back the tall edits."""
        if not sets.get(digest, True) and sets is not self.go_cfg.get('settings_wide'):
            sets.pop(digest, None)

    def go_settings(self, digest, serial=None):
        return dict(self.go_defaults(serial), **self.go_own(digest, serial))

    def go_frame(self, digest, serial=None, defaults=False):
        serial = serial or self.go_serial()
        base = self.go_defaults(serial)
        s = dict(base) if defaults else self.go_settings(digest, serial)
        s.pop('loop', None)                          # a loop effect has its own frames (loop_dir), never the still's
        rf = self.render_of(digest, serial) if not defaults else None
        s.pop('render', None)
        if rf:                                       # a still effect changes the picture: only then in the key
            s['render'] = [rf[0].EFFECT['name'], rf[0].EFFECT.get('version', 1), rf[1]]
        for k in ('crop', 'fit', 'invert', 'sharp', 'bokeh', 'sharpat', 'pop', 'near', 'boosts'):  # added later: at their defaults, older frames stay valid
            if s[k] == base[k] and not (k == 'fit' and base[k] == 'pad'):
                del s[k]
        # 'pad' is always in the key: it became the 1st gen's default after frames had been made there with the
        # then-default crop under the same name, so those stale cropped frames were shown for "side bars" (r195)
        src = self.go_cfg['sources'].get(digest)
        route = src and self.kind(src, s.pop('source', 'auto'))
        if route == 'quilt':
            import holo                              # depth settings don't apply to a quilt
            s = {'from': 'quilt-flip' if holo.QUILT_FLIP else 'quilt', 'crop': s.get('crop')}
        elif route and route != self.kind(src, 'auto'):
            s['from'] = route                        # a non-default input makes a different frame
        key = hashlib.sha1(json.dumps([s[k] for k in sorted(s)]).encode()).hexdigest()[:8]
        return os.path.join(LIB, 'frames', serial or 'none', '%s_%s.png' % (digest, key))

    def go_queue(self, digest, priority=1):
        if not is_dv(digest) and not os.path.exists(self.go_frame(digest)):
            self.go_seq += 1
            self.go_jobs.put((priority, self.go_seq, digest, False))
        self.loop_queue(digest)

    def go_queue_all(self):
        if self.go_serial():
            hidden = self.go_hidden()
            for d in self.go_list():
                if d not in hidden:                  # hidden: made only if it is shown
                    self.go_queue(d)

    def go_worker(self):
        mem = {}                                     # digest+model -> (photo, depth): live edits skip decoding
        while True:
            _, _, digest, defaults = self.go_jobs.get()
            try:
                self.go_make(digest, defaults, mem)
            except Exception as e:  # noqa: BLE001 - the worker must outlive any one photo
                self.log('ERROR in the frame worker: %r' % e)
                traceback.print_exc()

    def go_make(self, digest, defaults=False, mem=None):
        """One photo's frame for the tethered display (go_worker's job); errors are kept for the page."""
        import holo
        mem = {} if mem is None else mem
        serial = self.go_serial()
        out = self.go_frame(digest, serial, defaults=defaults)
        if not serial or os.path.exists(out) or digest not in self.go_cfg['sources']:
            return
        self.go_busy = digest
        t0 = time.time()
        try:
            s = dict(self.go_defaults(serial)) if defaults else self.go_settings(digest, serial)   # defaults: for Compare
            calib = self.calibs()[serial]
            src = self.go_cfg['sources'][digest]
            if self.kind(src, s.get('source', 'auto')) == 'quilt':
                kq = ('quilt', digest)
                if kq not in mem:
                    if len(mem) >= 4:
                        mem.pop(next(iter(mem)))
                    mem[kq] = self.quilt_for(src)
                img, cols, rows, aspect = mem[kq]
                frame = holo.render_quilt(img, cols, rows, aspect, calib, s['crop'])
                self.go_save_frame(digest, out, frame, t0)
                return
            photo, depth, ratio = self.go_prepare(digest, serial, s, calib, mem)
            frame = self.go_finish(photo, depth, ratio, s, calib)
            self.go_save_frame(digest, out, frame, t0)
        except Exception as e:  # noqa: BLE001 - shown in the page
            self.go_errors[digest] = str(e)
            self.log('ERROR rendering Go frame: %s' % e)
            traceback.print_exc()
        finally:
            self.go_busy = None

    def go_prepare(self, digest, serial, s, calib, mem):
        """(photo, depth, ratio) cropped and fitted to the screen, cached in `mem` (live edits skip decoding).
        ratio: the photo's width / the crop's width (softening is a fraction of the photo's width)."""
        import holo
        from PIL import Image, ImageOps
        k = (digest, s['model'], serial, json.dumps(s['crop']), s['fit'], s['invert'], s['sharp'], s.get('source'), json.dumps(s['boosts']))
        if k not in mem:
            if len(mem) >= 4:
                mem.pop(next(iter(mem)))
            photo, depth = self.depth_for(self.go_cfg['sources'][digest], digest, s['model'],
                                          s.get('source', 'depth'), sharp=s['sharp'])
            if s['invert']:
                depth = ImageOps.invert(depth)
            if s['boosts']:
                depth = self.boost_depth(photo, depth, digest, s['model'], s['boosts'])
                th = depth.copy(); th.thumbnail((320, 427))
                th.save(os.path.join(LIB, 'thumbs', 'zb_%s.png' % digest))
            w, h = int(calib['screenW']), int(calib['screenH'])
            own = s['fit'] in ('stretch', 'pad')     # the crop window keeps the photo's shape
            box = holo.crop_box(photo.width, photo.height, photo.width / photo.height if own else w / h, *s['crop'])
            dbox = holo.crop_box(depth.width, depth.height, depth.width / depth.height if own else w / h, *s['crop'])
            pc, dc = photo.crop(box), depth.crop(dbox)
            if s['fit'] == 'pad':
                mem[k] = (pad_to(pc, w, h), pad_to(dc, w, h, edge=True), photo.width / max(1, pc.width))
            else:
                fit = (lambda im: im.resize((w, h), Image.LANCZOS)) if own else (lambda im: holo.fit_image(im, w, h))
                mem[k] = (fit(pc), fit(dc), photo.width / max(1, pc.width))
        photo, depth, ratio = mem[k]
        if s.get('render') and self.go_own(digest, serial):
            photo, depth = self.render_apply(digest, serial, k, photo, depth)
        return photo, depth, ratio

    # ---- render effects: change the still once (effects/*.py of kind 'render'), cached in library\fx ----
    def render_of(self, digest, serial=None):
        """(effect module, clean params) of the photo's still effect, or None."""
        if is_dv(digest):
            return None
        rf = self.go_own(digest, serial).get('render')
        mod = rf and effects.get(rf.get('name'))
        if not mod or mod.EFFECT['kind'] != 'render':
            return None
        return mod, effects.clean(rf['name'], rf.get('params'))

    def render_apply(self, digest, serial, prep_key, photo, depth):
        """The prepared photo (+ depth) through the photo's still effect, cached on disk per prepared picture
        + effect + params (the slow face work runs once). Raises if the effect can't run (shown as ⚠)."""
        from PIL import Image
        rf = self.render_of(digest, serial)
        if not rf:
            return photo, depth
        mod, params = rf
        name = mod.EFFECT['name']
        key = hashlib.sha1(json.dumps([list(prep_key), name, mod.EFFECT.get('version', 1), params],
                                      sort_keys=True, default=str).encode()).hexdigest()[:10]
        folder = os.path.join(LIB, 'fx', serial or 'none')
        ph_path, dp_path = [os.path.join(folder, '%s_%s_%s.png' % (digest, key, x)) for x in ('photo', 'depth')]
        if os.path.exists(ph_path) and os.path.exists(dp_path):
            return Image.open(ph_path).convert('RGB'), Image.open(dp_path).convert('L')
        ok, why = effects.available(name)
        if not ok:
            raise RuntimeError('%s: %s' % (mod.EFFECT['label'], why))
        t0 = time.time()
        self.render_busy = digest
        try:
            r = mod.apply(photo, depth, params, dict(self.fx_ctx(serial), digest=digest))
        finally:
            self.render_busy = None
        photo2, depth2 = r[0], r[1]
        note = r[2] if len(r) > 2 else ''
        os.makedirs(folder, exist_ok=True)
        for old in glob.glob(os.path.join(folder, digest + '_*')):          # older results for this photo
            os.remove(old)
        photo2.convert('RGB').save(ph_path + '.tmp.png', compress_level=1)
        depth2.convert('L').save(dp_path + '.tmp.png', compress_level=1)
        os.replace(dp_path + '.tmp.png', dp_path)
        os.replace(ph_path + '.tmp.png', ph_path)
        self.log('%s for %s: %s (%.0f s)' % (mod.EFFECT['label'], os.path.basename(self.go_cfg['sources'].get(digest, '?')),
                                             note or 'done', time.time() - t0))
        return photo2, depth2

    def go_set_render(self, digest, name, params=None):
        """A photo's still effect (name None = none); its frame is made again in the background."""
        if digest not in self.go_cfg['sources']:
            return 'no such photo'
        if name and (not effects.get(name) or effects.get(name).EFFECT['kind'] != 'render'):
            return 'no such still effect: %s' % name
        if name:
            ok, why = effects.available(name)
            if not ok:
                return why
        with self.lock:
            all_ = self.go_own_edit(digest)
            cur = all_[digest]
            if name:
                cur['render'] = {'name': name, 'params': effects.clean(name, params)}
            else:
                cur.pop('render', None)
                self.go_tidy(all_, digest)
        self.go_errors.pop(digest, None)
        self.go_save()
        self.go_queue(digest, priority=0)
        self.go_display()

    def render_state(self, digest):
        """For the page: the photo's still effect and whether its frame is ready, or None."""
        rf = self.render_of(digest)
        if not rf:
            return None
        mod, params = rf
        out = {'name': mod.EFFECT['name'], 'label': mod.EFFECT['label'], 'params': params}
        if os.path.exists(self.go_frame(digest)):
            out['state'] = 'ready'
        elif self.go_errors.get(digest):
            out.update(state='error', error=self.go_errors[digest])
        else:
            out['state'] = 'making' if self.render_busy == digest else 'queued'
        return out

    @staticmethod
    def go_finish(photo, depth, ratio, s, calib):
        """The native frame from a prepared photo + depth: cut-off, pop, softening, refocus, then the views."""
        import holo
        if s['near'] < 1:
            depth = holo.limit_near(depth, s['near'])
        if s['pop']:
            depth = holo.pop(depth, s['pop'], 0.06 * ratio)
        depth = holo.soften(depth, s['soften'] * ratio) if s['soften'] else depth
        if s['bokeh']:
            import refocus
            photo = refocus.refocus(photo, depth, s['focus'] if s['sharpat'] is None else s['sharpat'], s['bokeh'])
        return holo.render(photo, depth, calib, s['depthiness'], s['focus'])

    # ---- loop effects: a short loop of frames per photo (effects/*.py of kind 'loop') ----------
    def loop_of(self, digest, serial=None):
        """(effect module, clean params) of the photo's loop effect, or None."""
        if is_dv(digest):
            return None
        lp = self.go_own(digest, serial).get('loop')
        mod = lp and effects.get(lp.get('name'))
        if not mod or mod.EFFECT['kind'] != 'loop':
            return None
        return mod, effects.clean(lp['name'], lp.get('params'))

    def loop_dir(self, digest, serial=None):
        """The folder of this photo's loop frames (its still's settings + the effect + its params), or None."""
        serial = serial or self.go_serial()
        lp = self.loop_of(digest, serial)
        if not lp or not serial:
            return None
        mod, params = lp
        key = hashlib.sha1(json.dumps([os.path.basename(self.go_frame(digest, serial)), mod.EFFECT['name'],
                                       mod.EFFECT.get('version', 1), params], sort_keys=True).encode()).hexdigest()[:10]
        return os.path.join(LIB, 'loops', serial, '%s_%s' % (digest, key))

    @staticmethod
    def loop_order(mod, n):
        """Play order: out and back for a 'pingpong' effect (0..n-1..1), else 0..n-1."""
        return list(range(n)) + list(range(n - 2, 0, -1)) if mod.EFFECT.get('pingpong') and n > 2 else list(range(n))

    def loop_queue(self, digest):
        d = self.loop_dir(digest)
        if not d or os.path.exists(os.path.join(d, 'loop.json')):
            return
        st = self.loop_status.get(digest)
        if st and st.get('dir') == d and st['state'] in ('queued', 'making', 'error'):
            return
        ok, why = effects.available(self.loop_of(digest)[0].EFFECT['name'])
        if not ok:
            self.loop_status[digest] = {'state': 'error', 'error': why, 'dir': d}
            return
        self.loop_status[digest] = {'state': 'queued', 'dir': d}
        self.loop_jobs.put(digest)

    def loop_worker(self):
        """Makes loop frames one photo at a time: the still's prepared photo + depth -> the effect's frames ->
        each through the same finishing and rendering as the still."""
        mem = {}
        while True:
            self.loop_make(self.loop_jobs.get(), mem)

    def loop_make(self, digest, mem):
        """One photo's loop: the still's prepared photo + depth -> the effect's (photo, depth) frames ->
        each through the same finishing and rendering as the still -> loop_dir with loop.json."""
        from PIL import Image
        serial = self.go_serial()
        d = self.loop_dir(digest, serial)
        lp = self.loop_of(digest, serial)
        if not d or not lp or os.path.exists(os.path.join(d, 'loop.json')) or digest not in self.go_cfg['sources']:
            self.loop_status.pop(digest, None)
            return
        mod, params = lp
        t0 = time.time()
        st = self.loop_status[digest] = {'state': 'making', 'dir': d, 'done': 0, 'total': 0, 'step': 'preparing'}
        tmp = d + '.tmp'
        try:
            calib = self.calibs()[serial]
            s = self.go_settings(digest, serial)
            photo, depth, ratio = self.go_prepare(digest, serial, s, calib, mem)
            st['step'] = mod.EFFECT['label']
            pairs = mod.frames(photo, depth, params, dict(self.fx_ctx(serial), digest=digest))
            st.update(total=len(pairs), step='rendering')
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            for k, (ph, dp) in enumerate(pairs):
                Image.fromarray(self.go_finish(ph, dp, ratio, s, calib)).save(os.path.join(tmp, '%04d.png' % k), compress_level=1)
                st['done'] = k + 1
            fps = mod.fps(params) if callable(getattr(mod, 'fps', None)) else float(params.get('fps', 10))
            with open(os.path.join(tmp, 'loop.json'), 'w', encoding='utf-8') as f:
                json.dump({'effect': mod.EFFECT['name'], 'params': params, 'frames': len(pairs),
                           'order': self.loop_order(mod, len(pairs)), 'fps': round(fps, 3)}, f)
            for old in glob.glob(os.path.join(os.path.dirname(d), digest + '_*')):   # older loops of this photo
                if os.path.normcase(old) not in (os.path.normcase(tmp), os.path.normcase(d)):
                    shutil.rmtree(old, ignore_errors=True)
            os.replace(tmp, d)
            self.loop_status.pop(digest, None)
            self.log('%s loop for %s ready: %d frames (%.0f s)' % (
                mod.EFFECT['label'], os.path.basename(self.go_cfg['sources'][digest]), len(pairs), time.time() - t0))
            if self.go_current() == digest:
                self.go_display()
        except Exception as e:  # noqa: BLE001 - shown in the page
            shutil.rmtree(tmp, ignore_errors=True)
            self.loop_status[digest] = {'state': 'error', 'error': str(e), 'dir': d}
            self.log('loop effect failed for %s: %s' % (os.path.basename(self.go_cfg['sources'].get(digest, '?')), e))
            traceback.print_exc()

    def go_set_loop(self, digest, name, params=None):
        """A photo's loop effect (name None = none); its frames are made in the background."""
        if digest not in self.go_cfg['sources']:
            return 'no such photo'
        if name and (not effects.get(name) or effects.get(name).EFFECT['kind'] != 'loop'):
            return 'no such loop effect: %s' % name
        with self.lock:
            all_ = self.go_own_edit(digest)
            cur = all_[digest]
            if name:
                cur['loop'] = {'name': name, 'params': effects.clean(name, params)}
            else:
                cur.pop('loop', None)
                self.go_tidy(all_, digest)
        self.loop_status.pop(digest, None)
        self.go_save()
        self.loop_queue(digest)
        self.go_display()

    def loop_state(self, digest):
        """For the page: the photo's loop effect and how far its frames are, or None."""
        lp = self.loop_of(digest)
        if not lp:
            return None
        mod, params = lp
        d = self.loop_dir(digest)
        out = {'name': mod.EFFECT['name'], 'label': mod.EFFECT['label'], 'params': params}
        if d and os.path.exists(os.path.join(d, 'loop.json')):
            out['state'] = 'ready'
        else:
            st = self.loop_status.get(digest) or {}
            out.update(state=st.get('state', 'waiting'), done=st.get('done', 0), total=st.get('total', 0),
                       step=st.get('step', ''), error=st.get('error'))
        return out

    def loop_show(self, digest):
        """Start the photo's loop on the window if its frames are ready (loaded in the background)."""
        d = self.loop_dir(digest)
        ready = d and os.path.exists(os.path.join(d, 'loop.json'))
        if not ready:
            if self.show.get('loop'):
                self.show['loop'] = None
                self.viewer.set_loop(None, None, 1)
            return
        if self.show.get('loop') == d:
            return
        self.show['loop'] = d

        def load():
            import numpy as np
            from PIL import Image
            with open(os.path.join(d, 'loop.json'), encoding='utf-8') as f:
                meta = json.load(f)
            frames = [np.asarray(Image.open(os.path.join(d, '%04d.png' % k)).convert('RGB')) for k in range(meta['frames'])]
            if self.show.get('loop') == d and self.go_current() == digest and self.go_window_open():
                self.viewer.set_loop(frames, meta['order'], meta['fps'])
        threading.Thread(target=load, daemon=True).start()

    def go_save_frame(self, digest, out, frame, t0):
        from PIL import Image
        os.makedirs(os.path.dirname(out), exist_ok=True)
        Image.fromarray(frame).save(out + '.tmp.png', compress_level=1)
        os.replace(out + '.tmp.png', out)
        self.go_errors.pop(digest, None)
        # live edits make a frame per setting (~10 MB each): keep only this one and the default
        keep = {os.path.normcase(out), os.path.normcase(self.go_frame(digest, defaults=True)), os.path.normcase(self.go_frame(digest))}
        folder = os.path.dirname(out)
        for f in os.listdir(folder):
            pth = os.path.join(folder, f)
            if f.startswith(digest + '_') and f.endswith('.png') and os.path.normcase(pth) not in keep:
                try:
                    os.remove(pth)
                except OSError:
                    pass
        cur = self.go_current()
        keep_now = [out, self.go_frame(digest, defaults=True)]          # its default: what Compare shows
        if cur and not is_dv(cur):
            keep_now += [self.go_frame(cur), self.go_frame(cur, defaults=True)]
        self.go_prune_cache(os.path.basename(folder), keep_now)
        src = self.go_cfg['sources'][digest]
        self.log('Go frame for %s ready (%.1fs, from %s)' % (
            os.path.basename(src), time.time() - t0, self.kind(src, self.go_settings(digest).get('source', 'auto'))))
        if self.go_current() == digest:
            self.go_display()

    def go_add(self, ids=(), paths=(), pid=None):
        """Append photos (library item ids and/or file paths) to a playlist (the active one by default)."""
        pl = self.go_pl(pid)
        if not pl:
            return 'No such playlist'
        active = pl is self.go_pl()
        srcs = [self.items[i]['source'] for i in ids if i in self.items]
        for p in paths:
            p = p.strip().strip('"')
            if os.path.isdir(p):
                srcs += photos_in(p)
            elif os.path.isfile(p):
                srcs.append(p)
            elif p:
                self.log('not found: %s' % p)
        n = 0
        for src in srcs:
            d = file_digest(src)
            with self.lock:
                self.go_cfg['sources'][d] = src
                if d not in pl['items']:
                    pl['items'].append(d); n += 1
            if active:
                self.go_queue(d)
        self.go_save()
        msg = 'Added %d of %d photo(s) to "%s"' % (n, len(srcs), pl['name'])
        if len(srcs) > n:
            msg += ' (%d already in it)' % (len(srcs) - n)
        if not srcs:
            msg = 'No photos found there'
        self.log(msg)
        if active and self.go_window_open() and self.show['shown'] in (None, 'empty', 'empty-making'):
            self.go_display()
        return msg

    def go_name(self, d, src):
        if is_dv(d):
            return device.source_name(d[len(DV):])
        n = os.path.basename(src or '')
        return n + ' (copy %s)' % d.split('-v', 1)[1] if d != base_digest(d) else n

    def go_vcopy(self, digest):
        """A virtual copy of a playlist photo: same file, its own settings (start: the original's),
        display time and sway; put right after it in the playing playlist and shown on the Go."""
        if digest not in self.go_cfg['sources']:
            return None
        base = base_digest(digest)
        with self.lock:
            n = 2
            while '%s-v%d' % (base, n) in self.go_cfg['sources']:
                n += 1
            vid = '%s-v%d' % (base, n)
            self.go_cfg['sources'][vid] = self.go_cfg['sources'][digest]
            for k in ('settings', 'settings_wide', 'durations', 'sways'):
                if digest in self.go_cfg.get(k, {}):
                    self.go_cfg[k][vid] = json.loads(json.dumps(self.go_cfg[k][digest]))
            items = self.go_list()
            items.insert(items.index(digest) + 1 if digest in items else len(items), vid)
            self.show['playing'] = False
        self.go_save()
        self.log('virtual copy: %s' % self.go_name(vid, self.go_cfg['sources'][vid]))
        self.go_nav(self.go_list().index(vid))
        self.go_queue(vid, priority=0)
        return vid

    def go_set_playlist(self, playlist, pid=None):
        pl = self.go_pl(pid)
        if not pl:
            return
        active = pl is self.go_pl()
        cur = self.go_current()
        with self.lock:
            pl['items'] = [d for d in dict.fromkeys(playlist) if d in self.go_cfg['sources'] or is_dv(d)]
            if active and cur in pl['items']:
                self.show['index'] = pl['items'].index(cur)
        self.go_save()
        if active:
            self.go_display()

    def go_set_settings(self, digest, settings=None, reset=False):
        """Live edit of one photo's Go settings; its frame is re-rendered first (shown when ready).
        reset: True = everything back to defaults but its effects (loop, still; sway and time are kept apart anyway);
        'keepcrop' = the same, also keeping its crop and fit."""
        if digest not in self.go_cfg['sources']:
            return
        with self.lock:
            all_ = self.go_own_edit(digest)
            if reset:
                keep = ('loop', 'render', 'crop', 'fit') if reset == 'keepcrop' else ('loop', 'render')
                all_[digest] = {k: v for k, v in all_[digest].items() if k in keep}
                self.go_tidy(all_, digest)
            else:
                cur = all_.setdefault(digest, {})
                for key, lo, hi in (('depthiness', 0.0, 0.5), ('soften', 0.0, 0.1), ('focus', 0.0, 1.0), ('pop', 0.0, 4.0), ('near', 0.2, 1.0), ('bokeh', 0.0, 1.0)):
                    if key in (settings or {}):
                        cur[key] = round(min(hi, max(lo, float(settings[key]))), 4)
                if (settings or {}).get('source') in ('auto', 'depth', 'quilt', 'model'):
                    if settings['source'] in ('auto', 'depth'):
                        cur.pop('source', None)
                    else:
                        cur['source'] = settings['source']
                if 'boosts' in (settings or {}):
                    bl = []
                    for b in (settings['boosts'] or [])[:8]:
                        x0, y0, x1, y1 = [min(1.0, max(0.0, float(v))) for v in b['box']]
                        if x1 - x0 > 0.02 and y1 - y0 > 0.02:
                            bl.append({'box': [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)],
                                       'amount': round(min(4.0, max(0.5, float(b.get('amount', 2.0)))), 2)})
                    if bl:
                        cur['boosts'] = bl
                    else:
                        cur.pop('boosts', None)
                if 'sharpat' in (settings or {}):            # None = linked to the still point
                    if settings['sharpat'] is None:
                        cur.pop('sharpat', None)
                    else:
                        cur['sharpat'] = round(min(1.0, max(0.0, float(settings['sharpat']))), 4)
                for key in ('invert', 'sharp'):              # booleans, stored only when on
                    if key in (settings or {}):
                        if settings[key]:
                            cur[key] = True
                        else:
                            cur.pop(key, None)
                if (settings or {}).get('fit') in FITS:      # stored only when not the device's default
                    if settings['fit'] == self.go_defaults(self.go_serial())['fit']:
                        cur.pop('fit', None)
                    else:
                        cur['fit'] = settings['fit']
                if 'crop' in (settings or {}):
                    c = settings['crop']
                    if c is None:
                        cur.pop('crop', None)
                    else:
                        cur['crop'] = [round(min(1, max(0, float(c[0]))), 4), round(min(1, max(0, float(c[1]))), 4),
                                       round(min(1, max(0.2, float(c[2]))), 3)]
                self.go_tidy(all_, digest)
            self.show['playing'] = False             # editing pauses the slideshow
            self.show['dev'] = None
        self.go_save()
        if self.go_current() != digest and digest in self.go_list():
            self.go_nav(self.go_list().index(digest))
        self.go_queue(digest, priority=0)
        self.go_display()

    def depth_image(self, digest):
        """The photo's depth map (L) as used (Invert depth applied), or None if not made yet."""
        from PIL import ImageOps
        im = self._depth_image(digest)
        return ImageOps.invert(im) if im is not None and self.go_settings(digest)['invert'] else im

    def _depth_image(self, digest):
        from PIL import Image
        src = self.go_cfg['sources'].get(digest)
        if not src:
            return None
        sib = self.sib_of(src)
        if sib['rgbd']:
            im = Image.open(sib['rgbd'])
            return im.crop((im.width // 2, 0, 2 * (im.width // 2), im.height)).convert('L')
        if sib['depth']:
            return Image.open(sib['depth']).convert('L')
        if sib.get('samsung') and self.kind(src, self.go_settings(digest).get('source', 'auto')) == 'samsung':
            return sources.samsung_read(sib['samsung'])[1]
        path = os.path.join(LIB, 'depth', '%s_%s.png' % (base_digest(digest), self.go_settings(digest)['model']))
        return Image.open(path).convert('L') if os.path.exists(path) else None

    def save_dropped(self, name, data):
        """A photo dropped on the page (the browser gives its bytes, never its path): the photo Holodeck
        already has with the same content, else a copy in library\\dropped\\<date>. {'path', 'reused'} or
        {'error'}. Only pictures; the name is reduced to a plain file name."""
        name = os.path.basename((name or '').replace('\\', '/')).strip()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', name)[:150]
        ext = os.path.splitext(name)[1].lower()
        if not name or ext not in PHOTO_EXT:
            return {'error': '%s: not a photo (%s)' % (name or 'file', ', '.join(PHOTO_EXT))}
        if not data:
            return {'error': '%s: empty file' % name}
        digest = hashlib.sha1(data).hexdigest()[:16]
        known = self.go_cfg['sources'].get(digest)
        if known and os.path.isfile(known) and os.path.basename(known).lower() == name.lower():
            return {'path': os.path.abspath(known), 'reused': True}
        folder = os.path.join(LIB, 'dropped', time.strftime('%Y-%m-%d'))
        os.makedirs(folder, exist_ok=True)
        stem, n, out = os.path.splitext(name)[0], 2, os.path.join(folder, name)
        while os.path.exists(out):
            if file_digest(out) == digest:            # dropped before today: the same copy
                return {'path': out, 'reused': True}
            out = os.path.join(folder, '%s (%d)%s' % (stem, n, ext)); n += 1
        with open(out + '.part', 'wb') as f:
            f.write(data)
        os.replace(out + '.part', out)
        return {'path': out, 'reused': False}

    def gpu_state(self):
        """Settings panel: the graphics card option. wanted = the setting, active = in use since this start."""
        import depthmap
        try:
            import gpu
        except ImportError:                                  # a build without the graphics card option
            return {'unavailable': True}
        s = gpu.status()
        s['depthDevice'] = depthmap.load.device              # None until the depth model first loads
        # changed since this start (it was off then, or it is in use but now turned off)
        s['restart'] = (s['wanted'] and s['installed'] and s['why'] in ('off (Settings)', 'not installed: run tools\\gpu-setup.bat')) \
            or (not s['wanted'] and s['active'])
        if s['installed']:
            try:
                with open(gpu.INSTALLED, encoding='utf-8') as f:
                    s['info'] = json.load(f)
            except (OSError, ValueError):
                pass
        return s

    def gpu_set(self, on):
        try:
            import gpu
        except ImportError:
            return {'error': 'This build has no graphics card option.'}
        try:
            gpu.set_wanted(on)
        except (OSError, RuntimeError) as e:
            return {'error': "Couldn't save the setting: %s" % e}
        self.log('graphics card setting: %s (from the next start)' % ('on' if on else 'off'))
        return dict(self.gpu_state(), ok=True)

    def photo_folder(self, digest):
        """Where a playlist photo lives, for the page to open its folder in the Add photos gallery.
        {'folder', 'path', 'exists'} or {'error'}."""
        if is_dv(digest or ''):
            return {'error': 'This video is stored on the Portrait only: there is no file on this PC.'}
        src = self.go_cfg['sources'].get(digest or '')
        if not src:
            return {'error': 'no such photo'}
        src = os.path.abspath(src)
        folder = os.path.dirname(src)
        if not os.path.isdir(folder):
            return {'error': "The photo's folder isn't there (another PC, or a drive not plugged in): %s" % folder}
        return {'folder': folder, 'path': src, 'exists': os.path.isfile(src)}

    def pick_folder(self, what='pick a folder of photos or RGB-D files', key='browse'):
        """The Explorer-style folder dialog on the PC screen (the app is local; the browser can't give
        paths), opened at the last folder picked for `key` (library\\picker.json; a folder that is gone
        falls back to its nearest existing parent, in pickfolder.ps1).
        {'path': picked or None} or {'error': text}: never raises, and always returns (a dialog left open
        is closed after PICK_TIMEOUT), so the page's button can't stay disabled."""
        import subprocess
        if not self._pick_lock.acquire(blocking=False):
            return {'error': 'The folder dialog is already open on the PC screen (it may be behind this window).'}
        try:
            mem_path = os.path.join(LIB, 'picker.json')
            try:
                with open(mem_path, encoding='utf-8') as f:
                    mem = json.load(f)
                if not isinstance(mem, dict):
                    mem = {}
            except (OSError, ValueError):
                mem = {}
            try:
                r = subprocess.run(['powershell', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File',
                                    os.path.join(HERE, 'pickfolder.ps1'), '-Title', 'Holodeck: ' + what,
                                    '-Start', str(mem.get(key) or '')],
                                   capture_output=True, text=True, encoding='utf-8', errors='replace',
                                   timeout=PICK_TIMEOUT, creationflags=0x08000000)  # CREATE_NO_WINDOW
            except subprocess.TimeoutExpired:
                self.log('folder dialog closed: left open for %d minutes' % (PICK_TIMEOUT // 60))
                return {'error': 'The folder dialog was closed after %d minutes unused.' % (PICK_TIMEOUT // 60)}
            path = (r.stdout or '').strip() or None
            if r.returncode and not path:
                err = (r.stderr or '').strip()
                self.log('folder dialog failed (exit %d): %s' % (r.returncode, err.splitlines()[-1] if err else 'no message'))
                return {'error': "The folder dialog couldn't open (see the Activity log). Paste the folder's path instead."}
            if path:
                mem[key] = path
                try:
                    with open(mem_path + '.tmp', 'w', encoding='utf-8') as f:
                        json.dump(mem, f, ensure_ascii=False, indent=1)
                    os.replace(mem_path + '.tmp', mem_path)
                except OSError as e:              # only the remembered folder is lost
                    self.log('could not remember the picked folder: %s' % e)
            return {'path': path}
        except Exception as e:  # noqa: BLE001 - e.g. no PowerShell; report, never hang the page
            self.log('folder dialog failed: %r' % e)
            return {'error': "The folder dialog couldn't open: %s. Paste the folder's path instead." % e}
        finally:
            self._pick_lock.release()

    def depth_at(self, digest, x, y):
        """Depth (0 far .. 1 near) at a point of the photo given as fractions; for click-to-focus."""
        im = self.depth_image(digest)
        if im is None:
            return None
        px, py = int(min(0.999, max(0, x)) * im.width), int(min(0.999, max(0, y)) * im.height)
        r = max(2, im.width // 100)               # a small patch, not one noisy pixel
        box = im.crop((max(0, px - r), max(0, py - r), min(im.width, px + r), min(im.height, py + r)))
        vals = sorted(box.getdata())
        return round(vals[len(vals) // 2] / 255.0, 3)

    def go_current(self):
        pl = self.go_list()
        return pl[self.show['index'] % len(pl)] if pl else None

    def go_frame_default(self, digest):
        """The frame path this photo would have with no settings of its own (for compare)."""
        return self.go_frame(digest, defaults=True)

    def go_compare(self, on):
        """While on, show the current photo as it is with default settings (ends on another photo or an edit)."""
        d = self.go_current()
        if is_dv(d):
            return 'a video from the Portrait has no settings to compare'
        self.show['compare'] = d if on and d is not None else None
        if self.show['compare'] and not os.path.exists(self.go_frame_default(d)):
            self.go_seq += 1                          # the default version first: shown as soon as it is made
            self.go_jobs.put((0, self.go_seq, d, True))
        self.go_display()

    def go_display(self):
        """Put the current photo's frame on the Go (if the window is open and the frame is ready)."""
        import numpy as np
        from PIL import Image
        d = self.go_current()
        if not self.go_window_open():                # closed, or the welcome card is on
            return
        dev = self.show.get('dev')                   # a video from the Portrait's own drive (dev_show)
        if dev and os.path.exists(dev):
            if self.show['shown'] != dev:
                self.viewer.set_frame(np.asarray(Image.open(dev).convert('RGB')))
                self.show['shown'] = dev
                self.show['loop'] = None
                self.show['shownAt'] = time.strftime('%H:%M:%S')
                self.viewer.set_motion(0.0, 5.0)
            return
        if d is None:                                # an empty playlist: the "empty" card (black while it is made)
            if self.show['shown'] not in ('empty', 'empty-making') and self.go:
                self.show['loop'] = None
                x, y, w, h = self.go['rect']
                self.viewer.set_frame(np.zeros((h, w, 3), np.uint8))   # the whole screen: no old hologram left
                self.show['shown'] = 'empty-making'
                threading.Thread(target=self.empty_show, args=(self.go['serial'],), daemon=True).start()
            return
        if is_dv(d):                                 # a Portrait-only video: its still, when the Portrait is live
            try:
                path = self.dev_frame(d[len(DV):])[0] if self.dv_live(d) else None
            except (OSError, RuntimeError) as e:
                self.log('could not show %s: %s' % (self.go_name(d, None), e)); path = None
            if path and self.show['shown'] != path:
                self.viewer.set_frame(np.asarray(Image.open(path).convert('RGB')))
                self.show['shown'] = path
                self.show['loop'] = None
                self.show['shownAt'] = time.strftime('%H:%M:%S')
            if path:
                self.go_remember()
                self.go_motion()
            return
        if self.show.get('compare') != d:
            self.show['compare'] = None
        path = self.go_frame_default(d) if self.show['compare'] else self.go_frame(d)
        if os.path.exists(path):
            if self.show['shown'] != path:
                self.viewer.set_frame(np.asarray(Image.open(path).convert('RGB')))   # also ends a playing loop
                self.show['shown'] = path
                self.show['loop'] = None
                self.show['shownAt'] = time.strftime('%H:%M:%S')
                try:
                    if time.time() - os.path.getmtime(path) > 3600:
                        os.utime(path)               # "recently shown", for the cache limit (hourly is enough)
                except OSError:
                    pass
            self.go_remember()
            self.go_motion()
            if self.show['compare']:
                if self.show.get('loop'):
                    self.show['loop'] = None
                    self.viewer.set_loop(None, None, 1)
            else:
                self.loop_show(d)
        else:
            self.go_queue(d, priority=0)             # keeps showing the previous frame meanwhile

    def go_nav(self, to):
        n = len(self.go_list())
        if not n:
            return
        with self.lock:
            self.show['dev'] = None                  # back to the slideshow
            hidden = self.go_hidden()
            if to in ('next', 'prev'):
                step, items = (1 if to == 'next' else -1), self.go_list()
                start = self.show['index']
                for _ in range(n):                   # stepping skips hidden photos and Portrait-only videos it can't show
                    self.show['index'] = (self.show['index'] + step) % n
                    d = items[self.show['index']]
                    if d not in hidden and (not is_dv(d) or self.dv_live(d)):
                        break
                else:
                    self.show['index'] = start       # nothing else to show: stay
            else:
                self.show['index'] = int(to) % n     # chosen directly: shown even if hidden
            self.show['changed'] = time.time()
        self.go_display()
        items = self.go_list()
        nxt = next((items[(self.show['index'] + k) % n] for k in range(1, n + 1)
                    if items[(self.show['index'] + k) % n] not in hidden), None)   # have the next one ready
        if nxt:
            self.go_queue(nxt, priority=0)

    def go_open(self, open_=True):
        self.splash = None                           # the welcome card (if on) gives way / closes with it
        if not open_:
            self.viewer.close()
            self.resume = {'open': False, 'index': self.show['index']}
            with self.lock:
                json_save(self.resume_path, self.resume)
            self.resume_saved = (dict(self.resume), time.time())
            return
        if not self.go:
            raise RuntimeError('no Go or Portrait display connected (switch it on; the Go over USB-C, the Portrait over HDMI + USB)')
        self.viewer.open(self.go['rect'])
        self.show['shown'] = None
        self.show['changed'] = time.time()
        self.go_display()
        self.go_remember()

    def go_order(self, mode, folder=None, pid=None):
        """Shuffle, sort by name, or remove every photo from one folder (in a playlist, the active one by default)."""
        import random
        p = self.go_pl(pid)
        if not p:
            return
        pl = list(p['items'])
        src = self.go_cfg['sources']
        if mode == 'shuffle':
            random.shuffle(pl)
        elif mode == 'name':
            pl.sort(key=lambda d: self.go_name(d, src.get(d, '')).lower())
        elif mode == 'removefolder' and folder:
            f = os.path.normcase(os.path.normpath(folder))
            before = len(pl)
            pl = [d for d in pl if os.path.normcase(os.path.dirname(src.get(d, ''))) != f]
            self.log('removed %d photo(s) of %s from "%s"' % (before - len(pl), folder, p['name']))
        self.go_set_playlist(pl, p['id'])

    def go_export(self, digests, folder):
        """Write <name>_rgbd.jpg (photo | depth) and <name>_depth.jpg for each photo, with its region
        boosts, cut-off and subject pop applied to the depth (not its crop)."""
        import holo
        from PIL import Image, ImageOps
        os.makedirs(folder, exist_ok=True)
        n = 0
        for k, d in enumerate(digests, 1):
            src = self.go_cfg['sources'].get(d)
            if not src:
                continue
            self.export_job = {'done': k - 1, 'total': len(digests), 'name': os.path.basename(src)}
            try:
                s = self.go_settings(d)
                photo, depth = self.depth_for(src, d, s['model'], s.get('source', 'depth'), sharp=s['sharp'])
                if s['invert']:
                    depth = ImageOps.invert(depth)
                depth = self.boost_depth(photo, depth, d, s['model'], s['boosts'])
                if s['near'] < 1:
                    depth = holo.limit_near(depth, s['near'])
                if s['pop']:
                    depth = holo.pop(depth, s['pop'])
                depth = depth.resize(photo.size, Image.BILINEAR)
                stem = os.path.splitext(os.path.basename(src))[0]
                if stem.lower().endswith('_rgbd'):
                    stem = stem[:-5]
                rgbd = Image.new('RGB', (photo.width * 2, photo.height))
                rgbd.paste(photo, (0, 0)); rgbd.paste(depth.convert('RGB'), (photo.width, 0))
                rgbd.save(os.path.join(folder, stem + '_rgbd.jpg'), quality=95)
                depth.save(os.path.join(folder, stem + '_depth.jpg'), quality=95)
                n += 1
            except Exception as e:  # noqa: BLE001
                self.log('export of %s failed: %s' % (os.path.basename(src), e))
        self.export_job = None
        self.log('exported %d RGB-D file(s) to %s' % (n, folder))

    def go_prune_cache(self, serial, keep=()):
        """Keep the Go frames under the size limit: delete the least recently shown first."""
        folder = os.path.join(LIB, 'frames', serial)
        try:
            files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith('.png')]
        except OSError:
            return
        st = sorted(((os.path.getmtime(f), os.path.getsize(f), f) for f in files))
        total = sum(s for _, s, _ in st)
        limit = float(self.go_cfg.get('cacheMB', 3000)) * 1e6
        keep = {os.path.normcase(k) for k in keep}
        for _, size, f in st:
            if total <= limit:
                break
            if os.path.normcase(f) in keep:
                continue
            try:
                os.remove(f); total -= size
            except OSError:
                pass

    def go_key(self, name):
        if self.splash:                              # a key/button on the welcome card: Esc/Q closes it,
            self.go_open(name not in ('esc', 'q'))   # any other starts the slideshow
            return
        if name in ('left', 'right'):
            self.go_nav('prev' if name == 'left' else 'next')
        elif name == 'space':
            self.show['playing'] = not self.show['playing']; self.show['changed'] = time.time()
        elif name in ('esc', 'q'):
            self.go_open(False)
        elif name == 'square':                       # 1st gen's ■: its action is a setting (Settings section)
            self.square_press()

    SQUARE_ACTIONS = [('compare', 'Compare with default (press again: your edit)'),
                      ('hide', 'Hide this photo (the slideshow skips it) and go to the next'),
                      ('close', 'Close the slideshow window'),
                      ('none', 'Nothing')]

    def square_action(self):
        a = self.go_cfg.get('square', 'compare')
        return a if a in dict(self.SQUARE_ACTIONS) else 'compare'

    def square_press(self):
        """The 1st gen's ■ button, as chosen in Settings. Every outcome goes to the log."""
        act, dev, d = self.square_action(), self.go_devname(), self.go_current()
        if act == 'compare':
            on = not self.show.get('compare')
            err = self.go_compare(on)
            self.log('%s: ■ %s' % (dev, err or ('compare: the default version' if on else 'compare off: your edit')))
        elif act == 'hide':
            if d is None:
                self.log('%s: ■ nothing to hide (the playlist is empty)' % dev)
                return
            err = self.pl_hide(self.go_cfg.get('active'), d, True)
            self.log('%s: ■ %s' % (dev, err or 'hid %s (the slideshow skips it; untick Hide to bring it back)' % self.go_name(d, self.go_cfg['sources'].get(d))))
            if not err:
                self.go_nav('next')
        elif act == 'close':
            self.log('%s: ■ closed the slideshow window' % dev)
            self.go_open(False)
        else:
            self.log('%s: ■ pressed (set to do nothing in Settings)' % dev)

    def set_square(self, action):
        if action not in dict(self.SQUARE_ACTIONS):
            return 'unknown action: %s' % action
        self.go_cfg['square'] = action
        self.go_save()
        self.log('the 1st-gen Looking Glass\'s ■ button now: %s' % dict(self.SQUARE_ACTIONS)[action])

    def go_interval(self, digest):
        """Seconds this photo stays on: its own time if set, else the slideshow's."""
        own = self.go_cfg.get('durations', {}).get(digest)
        return max(2.0, float(own if own else self.go_cfg['interval']))

    def go_set_duration(self, digest, seconds):
        """A photo's own display time (kept apart from the render settings: frames stay valid)."""
        d = self.go_cfg.setdefault('durations', {})
        if seconds in (None, '', 0):
            d.pop(digest, None)
        else:
            d[digest] = round(min(3600.0, max(2.0, float(seconds))), 1)
        self.go_save()

    SWAYS = effects.get('sway').LEVELS               # the sway plugin's levels (effects/sway.py)

    def go_sway(self, digest):
        """'off' | 'subtle' | 'gentle' | 'strong': the photo's own sway if set, else the slideshow's."""
        return self.go_cfg.get('sways', {}).get(digest) or self.go_cfg.get('sway', 'off')

    def go_set_sway(self, level, digest=None):
        """The slideshow's sway (digest None) or one photo's (level None = use the slideshow's).
        Kept apart from the render settings: it moves the finished frame, frames stay valid."""
        if level is not None and level not in self.SWAYS:
            return
        if digest:
            d = self.go_cfg.setdefault('sways', {})
            if level is None:
                d.pop(digest, None)
            else:
                d[digest] = level
        else:
            self.go_cfg['sway'] = level or 'off'
        self.go_save()
        amp = self.go_motion()
        d = self.go_current()
        if d:
            own = d in self.go_cfg.get('sways', {})
            self.log('sway on the Go: %s for %s (%s%s)' % (
                self.go_sway(d), os.path.basename(self.go_cfg['sources'].get(d, '')),
                'its own setting' if own else "the slideshow's",
                ', +-%.1f px' % amp if amp else '') + ('' if self.go_window_open() else '; the Go window is closed'))

    def fx_ctx(self, serial):
        """What a live effect knows about the display (effects/README.md)."""
        import holo
        c = holo.load_calib(os.path.join(LIB, 'calib', serial + '.json'))
        pitch, _, _, _, w, h = holo.lens(c)
        return {'px_per_cone': w / pitch, 'width': w, 'height': h, 'device': self.go_kind(serial), 'serial': serial}

    def go_motion(self):
        """Start/stop the current photo's live effect (sway) on the window; returns its peak shift in px."""
        d = self.go_current()
        serial = self.go_serial()
        live = None
        if d and serial and self.go_sway(d) != 'off':
            live = effects.get('sway').live({'level': self.go_sway(d), 'period': self.go_cfg.get('swaySec', 5)}, self.fx_ctx(serial))
        self.viewer.set_live(live.offset if live else None)
        return live.peak if live else 0.0

    def go_ticker(self):
        while True:
            time.sleep(0.5)
            if self.go_window_open():
                self.go_remember()                   # saves the position once RESUME_EVERY has passed
            if self.show['playing'] and self.go_window_open() and \
                    time.time() - self.show['changed'] >= self.go_interval(self.go_current()):
                self.go_nav('next')

    def go_state(self):
        serial = self.go_serial()
        pl = []
        for d in self.go_list():
            if is_dv(d):
                live = self.dv_live(d)
                pl.append({'digest': d, 'dv': True, 'name': self.go_name(d, None), 'source': 'on the Portrait: ' + d[len(DV):],
                           'status': 'ready' if live else 'portrait', 'copyOf': None, 'from': 'portrait', 'error': None,
                           'settings': self.go_settings(d), 'custom': False, 'hasDepthFile': False, 'canDepth': False,
                           'shown': live and bool(self.show['shown']) and self.show['shown'] == self.dev_frame_path(d[len(DV):])})
                continue
            src = self.go_cfg['sources'].get(d, '')
            st = 'ready' if serial and os.path.exists(self.go_frame(d, serial)) else (
                'rendering' if self.go_busy == d else 'error' if d in self.go_errors else 'queued')
            gs = self.go_settings(d)
            sib = self.sib_of(src) if src else {}
            pl.append({'digest': d, 'name': self.go_name(d, src), 'source': src, 'status': st, 'copyOf': base_digest(d) if d != base_digest(d) else None,
                       'from': src and self.kind(src, gs.get('source', 'auto')),
                       'hasQuilt': bool(sib.get('quilt')), 'hasPhoto': bool(sib.get('photo')), 'isSamsung': bool(sib.get('samsung')),
                       'hasDepthFile': bool(sib.get('rgbd') or sib.get('depth') or sib.get('samsung')), 'canDepth': bool(src) and self.kind(src, 'depth') not in (None, 'quilt'),
                       'error': self.go_errors.get(d), 'settings': gs, 'loop': self.loop_state(d), 'render': self.render_state(d),
                       'custom': bool(self.go_own(d, serial)),
                       'shown': bool(self.show['shown']) and self.show['shown'] == self.go_frame(d, serial)})
        hid = self.go_hidden()
        for row in pl:
            row['hidden'] = row['digest'] in hid
        cal = self.calibs().get(serial) if serial else None
        busy = self.go_cfg['sources'].get(self.go_busy) if self.go_busy else None
        srcs = self.go_cfg['sources']
        lists = [{'id': p['id'], 'name': p['name'], 'items': p['items'], 'hidden': sorted(self.pl_hidden(p))}
                 for p in self.go_cfg['playlists']]
        names = {d: self.go_name(d, srcs.get(d, '')) for p in lists for d in p['items']}
        return {'device': self.go, 'serial': serial, 'playlist': pl, 'interval': self.go_cfg['interval'],
                'lists': lists, 'active': self.go_cfg.get('active'), 'names': names,
                'durations': self.go_cfg.get('durations', {}),
                'sway': self.go_cfg.get('sway', 'off'), 'sways': self.go_cfg.get('sways', {}),
                'defaults': self.go_defaults(serial), 'aspect': cal and cal['screenW'] / cal['screenH'],
                'devName': self.go_devname(serial) if serial else 'Go',
                'devShown': bool(self.show.get('dev')),
                'portraitLive': bool(self.go and self.device and self.go['serial'] == self.device['serial']),
                'busyName': busy and os.path.basename(busy),
                'open': self.go_window_open(), 'index': self.show['index'] if pl else None,
                'playing': self.show['playing'], 'queued': self.go_jobs.qsize(), 'busy': self.go_busy,
                'shownAt': self.show.get('shownAt'), 'compare': bool(self.show.get('compare')),
                'compareReady': bool(self.show.get('compare')) and os.path.exists(self.go_frame_default(self.show['compare'])),
                'export': self.export_job, 'pack': getattr(self, 'pack_job', None),
                'packDone': getattr(self, 'pack_done', None), 'cacheMB': self.go_cfg.get('cacheMB'), 'cacheUsedMB': self.cache_used(serial),
                'square': self.square_action(), 'squareActions': self.SQUARE_ACTIONS}

    def cache_used(self, serial):
        folder = os.path.join(LIB, 'frames', serial or 'none')
        try:
            return round(sum(e.stat().st_size for e in os.scandir(folder) if e.is_file()) / 1e6)
        except OSError:
            return 0

    # ---- browsing folders (Add photos) and the Go gallery (Converted) -------------------------
    def browse(self, paths):
        """Pictures in the given folders/files (one per picture, siblings grouped) and, for a single
        folder, its subfolders. Nothing is added anywhere."""
        by_path = {os.path.normcase(s): d for d, s in self.go_cfg['sources'].items() if d == base_digest(d)}
        pics, dirs, missing, folder = [], [], [], None
        paths = [p.strip().strip('"') for p in paths if p.strip().strip('"')]
        for p in paths:
            if os.path.isdir(p):
                folder = os.path.abspath(p) if len(paths) == 1 else None
                try:
                    pics += photos_in(p)
                    if folder:
                        dirs = sorted((e.name, e.path) for e in os.scandir(p)
                                      if e.is_dir() and not e.name.startswith(('.', '$')))
                except OSError as e:
                    missing.append('%s (%s)' % (p, e.strerror))
            elif os.path.isfile(p) and p.lower().endswith(PHOTO_EXT):
                pics.append(p)
            else:
                missing.append(p)
        seen = set()                                 # a photo given twice (its folder + itself, e.g. dropped): once
        pics = [p for p in pics if not (os.path.normcase(os.path.abspath(p)) in seen or seen.add(os.path.normcase(os.path.abspath(p))))]
        out = []
        serial = self.go_serial()
        videos = {}                                  # source path -> Portrait video ready on this PC
        for it in self.items.values():
            if it['status'] == 'ready':
                videos[os.path.normcase(it['source'])] = True
        listed = {}                                  # folder -> its file names, listed once
        for p in pics:
            f = os.path.dirname(p)
            if f not in listed:
                try:
                    listed[f] = os.listdir(f or '.')
                except OSError:
                    listed[f] = None
            sib = self.sib_of(p, listed[f])
            d = by_path.get(os.path.normcase(p))
            out.append({'path': p, 'name': os.path.basename(p), 'kind': sources.kind_of(p),
                        'depth': bool(sib['rgbd'] or sib['depth'] or sib['samsung']), 'quilt': bool(sib['quilt']),
                        'digest': d, 'goFrame': bool(d and serial and os.path.exists(self.go_frame(d, serial))),
                        'portrait': os.path.normcase(p) in videos})
        with self.lock:
            self.browsable = getattr(self, 'browsable', set()) | {os.path.normcase(p) for p in pics}
        parent = os.path.dirname(folder) if folder and os.path.dirname(folder) != folder else None
        return {'folder': folder, 'parent': parent, 'dirs': [{'name': n, 'path': q} for n, q in dirs],
                'pics': out, 'missing': missing}

    def file_thumb(self, path):
        """A small cached thumbnail of a browsed file (only files a browse listed)."""
        from PIL import Image, ImageOps
        if os.path.normcase(path) not in getattr(self, 'browsable', set()):
            return None
        st = os.stat(path)
        key = hashlib.sha1(('%s|%d|%d' % (os.path.normcase(path), st.st_mtime, st.st_size)).encode()).hexdigest()[:16]
        out = os.path.join(LIB, 'thumbs', 'f_%s.jpg' % key)
        if not os.path.exists(out):
            sem = self.__dict__.setdefault('_thumb_sem', threading.Semaphore(max(1, (os.cpu_count() or 2) // 2)))
            with sem:
                if sources.kind_of(path) == 'photo':
                    im = Image.open(path)
                    im.draft('RGB', (480, 480))          # JPEG: decode at a reduced size (much faster)
                    im = sources.upright(im).convert('RGB')
                else:
                    im = self.picture_thumb(path)
                im.thumbnail((240, 320))
                im.save(out + '.tmp.jpg', quality=82)
                os.replace(out + '.tmp.jpg', out)
        return out

    def go_gallery(self):
        """Every photo the app knows for the Go, with what is ready for it and which playlists hold it."""
        serial = self.go_serial()
        lists = {}
        for p in self.go_cfg['playlists']:
            for d in p['items']:
                lists.setdefault(d, []).append(p['name'])
        out = []
        for d, src in self.go_cfg['sources'].items():
            s = self.go_settings(d)
            sib = self.sib_of(src)
            out.append({'digest': d, 'path': src, 'name': self.go_name(d, src), 'exists': os.path.exists(src),
                        'frame': bool(serial) and os.path.exists(self.go_frame(d, serial)),
                        'depth': bool(sib['rgbd'] or sib['depth'] or sib['samsung']) or os.path.exists(os.path.join(LIB, 'depth', '%s_%s.png' % (base_digest(d), s['model']))),
                        'custom': bool(self.go_own(d, serial)), 'lists': lists.get(d, [])})
        out.sort(key=lambda x: x['name'].lower())
        return {'serial': serial, 'items': out}

    def go_pack(self, pid, parent):
        """A playback-only copy of a playlist for the Go, tethered to any Windows PC: its finished Go frames
        + goplayer.ps1 (PowerShell, nothing to install). Missing frames are made first."""
        import shutil, holo
        p = self.go_pl(pid)
        serial = self.go_serial()
        if not p or not serial:
            msg = 'Pack: %s' % ('no such playlist' if not p else 'no Looking Glass known yet (plug it in once)')
            self.log(msg)
            self.pack_done = {'at': time.time(), 'msg': msg, 'path': None}
            return
        hidden = self.pl_hidden(p)
        items = [d for d in p['items'] if d in self.go_cfg['sources'] and d not in hidden]
        name = re.sub(r'[<>:"/\\|?*]+', '_', p['name']).strip() or 'slideshow'
        dest = os.path.join(parent, 'Holo %s - %s' % (self.go_devname(serial), name))
        try:
            self.pack_job = {'done': 0, 'total': len(items), 'name': p['name'], 'step': 'making missing Go frames'}
            for d in items:                              # frames first (the worker makes them)
                if not os.path.exists(self.go_frame(d, serial)):
                    self.go_queue(d, priority=0)
            for k, d in enumerate(items):
                t0 = time.time()
                while not os.path.exists(self.go_frame(d, serial)) and d not in self.go_errors and time.time() - t0 < 300:
                    time.sleep(0.5)
                self.pack_job['done'] = k
            missing = [d for d in items if not os.path.exists(self.go_frame(d, serial))]
            need = sum(os.path.getsize(self.go_frame(d, serial)) for d in items if d not in missing)
            free = shutil.disk_usage(parent).free
            if need > free - 200e6:
                msg = 'pack: not enough space in %s (%.1f GB needed, %.1f GB free)' % (parent, need / 1e9, free / 1e9)
                self.log(msg)
                self.pack_done = {'at': time.time(), 'msg': msg, 'path': None}
                return
            if os.path.isdir(os.path.join(dest, 'slides')):  # replacing an older pack of this playlist
                shutil.rmtree(os.path.join(dest, 'slides'))
            os.makedirs(os.path.join(dest, 'slides'), exist_ok=True)
            self.pack_job.update(step='copying', done=0)
            c = holo.load_calib(os.path.join(LIB, 'calib', serial + '.json'))
            pitch, _, _, _, w, h = holo.lens(c)
            lines = ['# Holodeck pack of "%s" (%s, %s %s). Edit interval / sway here if you like.' % (p['name'], time.strftime('%Y-%m-%d'), self.go_devname(serial), serial),
                     'device=%s' % self.go_devname(serial), 'width=%d' % w, 'height=%d' % h, 'interval=%g' % self.go_cfg['interval'],
                     'pxPerCone=%.4f' % (w / pitch), 'sway=%s' % self.go_cfg.get('sway', 'off')]
            n = 0
            for d in items:
                if d in missing:
                    continue
                n += 1
                fn = '%04d.png' % n
                shutil.copyfile(self.go_frame(d, serial), os.path.join(dest, 'slides', fn))
                lines.append('slide=%s|%s' % (fn, self.go_cfg.get('durations', {}).get(d, '')))
                self.pack_job['done'] = n
            with open(os.path.join(dest, 'show.txt'), 'w', encoding='utf-8', newline='\r\n') as f:
                f.write('\n'.join(lines) + '\n')
            shutil.copyfile(os.path.join(HERE, 'goplayer.ps1'), os.path.join(dest, 'player.ps1'))
            bat = ('@echo off\r\nrem Plays this slideshow full-screen on the Looking Glass (plugged in as a display).\r\n'
                   'start "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0player.ps1" {}\r\n')
            with open(os.path.join(dest, 'Play.bat'), 'w', newline='') as f:
                f.write(bat.format(''))
            with open(os.path.join(dest, 'Play with control panel.bat'), 'w', newline='') as f:
                f.write(bat.format('-Panel'))
            with open(os.path.join(dest, 'README.txt'), 'w', encoding='utf-8', newline='\r\n') as f:
                f.write(PACK_README % {'name': p['name'], 'n': n, 'dev': self.go_devname(serial)})
            msg = 'Pack ready: "%s", %d photo(s), %s, in %s%s' % (
                p['name'], n, '%.1f GB' % (need / 1e9) if need > 1e9 else '%d MB' % (need / 1e6), dest, ('; %d skipped (no frame: %s)' % (len(missing), ', '.join(
                    os.path.basename(self.go_cfg['sources'][d]) for d in missing[:5]))) if missing else '')
            self.log(msg)
            ndv = sum(1 for d in p['items'] if is_dv(d))
            if ndv:
                msg += '; %d Portrait-only video(s) left out (they play on the Portrait itself)' % ndv
            if hidden:
                msg += '; %d hidden photo(s) left out' % len(hidden)
            self.pack_done = {'at': time.time(), 'msg': msg + '. Start it with Play.bat there.', 'path': dest}
        except Exception as e:  # noqa: BLE001 - shown in the page log
            self.log('pack failed: %s' % e)
            self.pack_done = {'at': time.time(), 'msg': 'Pack failed: %s' % e, 'path': None}
            traceback.print_exc()
        finally:
            self.pack_job = None

    def go_on_device(self):
        """What is stored on the Go itself (MTP), read-only: its playlists and item counts (gomtp.ps1)."""
        import shutil, subprocess, tempfile
        work = tempfile.mkdtemp(prefix='hm-gomtp-')
        try:
            out = os.path.join(work, 'out.json')
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                            os.path.join(HERE, 'gomtp.ps1'), '-Work', os.path.join(work, 'files'), '-Out', out],
                           timeout=120, creationflags=0x08000000, capture_output=True)   # no console window
            if not os.path.exists(out):
                return {'found': False, 'error': 'reading the Go failed (no answer from gomtp.ps1)'}
            with open(out, encoding='utf-8-sig') as f:
                raw = json.load(f)
        except subprocess.TimeoutExpired:
            return {'found': False, 'error': 'reading the Go took over 2 minutes; replug it and try again'}
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if not raw.get('found'):
            return raw
        texts = {k.replace('/', '\\'): v for k, v in (raw.get('texts') or {}).items()}

        def parse(name):
            try:
                return json.loads(texts.get(name) or 'null')
            except ValueError:
                return None

        def entries(name):
            return [ln.strip() for ln in (texts.get(name) or '').splitlines() if ln.strip() and not ln.startswith('#')]

        playing = parse('currentlyPlaying.json') or {}
        play_paths = {p.get('path', '').split('/')[-2]: p.get('title') for p in playing.get('playlists', []) if p.get('path')}
        titles = {p.get('uuid'): p.get('title') for p in (parse('Content\\SyncPlaylistDatabase.json') or {}).get('playlists', [])}
        lists = []
        for f in raw.get('folders') or []:
            name = f['name']
            state = parse('Content\\%s\\playlist_state.json' % name) or {}
            items = entries('Content\\%s\\playlist.m3u' % name)
            lists.append({'folder': name, 'title': play_paths.get(name) or state.get('title') or titles.get(name) or '',
                          'items': len(items), 'media': f.get('media', 0), 'playing': name in play_paths})
        lists.sort(key=lambda x: (not x['playing'], -x['items']))
        demo = entries('demoplaylist.m3u')
        top_media = [n for n in raw.get('top') or [] if re.search(r'\.(jpe?g|png|mp4|webp)$', n, re.I)]
        return {'found': True, 'lists': lists, 'demo': demo, 'topMedia': len(top_media),
                'playingPaths': [p.get('path') for p in playing.get('playlists', [])], 'readAt': time.strftime('%H:%M:%S')}

    def thumb_digest(self, digest):
        path = os.path.join(LIB, 'thumbs', 'd_%s.jpg' % base_digest(digest))
        if not os.path.exists(path):
            im = self.picture_thumb(self.go_cfg['sources'][digest])
            im.thumbnail((240, 320))
            im.save(path, quality=85)
        return path


PACK_README = '''Holo %(dev)s slideshow: "%(name)s" (%(n)d photos), made by Holodeck.

Plays on a Looking Glass %(dev)s plugged into this PC as a display (tethered). Needs only Windows:
no Python, no models, nothing to install. The photos are finished %(dev)s frames (slides\\), made for
one %(dev)s unit's lens; on another %(dev)s they look wrong (make a pack from Holodeck for that one).

Start:  Play.bat                     (the show alone, no other window)
        Play with control panel.bat  (plus a small panel on the main screen)
The first start takes a few seconds. It continues where it was last closed (position.txt).

The %(dev)s's own buttons work: Next, Play/Pause, Previous.

Keys, from anywhere (no need to click the show window):
  Ctrl+Alt+Right / Left   next / previous photo
  Ctrl+Alt+Space          pause / play
  Ctrl+Alt+Up / Down      faster / slower (less / more time per photo)
  Ctrl+Alt+S              sway: off / subtle / gentle / strong
  Ctrl+Alt+C              show / hide the control panel
  Ctrl+Alt+Q              close the show
With the show window focused, the same keys work without Ctrl+Alt (and Esc closes).
The show also has a taskbar button (right-click > Close), and the control panel's X closes it.

show.txt: time per photo (interval, seconds) and the starting sway; per-photo times after "slide=".
'''

LOCKED_PAGE =b'''<!doctype html><meta charset="utf-8"><title>Holodeck - locked</title>
<body style="font:16px sans-serif;margin:3em">
<h2>Holodeck is locked</h2>
<p>Open it with the link shown in its console window (the one start.bat opened).<br>
A new link is made every time Holodeck starts.</p></body>'''


class Handler(BaseHTTPRequestHandler):
    app = None
    token = None        # made once per start (main); nothing is served without it
    port = None

    def log_message(self, *a):
        pass

    @classmethod
    def cookie_name(cls):
        return 'hm_%s' % cls.port          # cookies ignore ports: one name per instance

    def allowed(self, u):
        """Host must be this PC's loopback name (no DNS rebinding); the session cookie must match the
        token. GET /?k=<token> sets that cookie. Returns True, or sends the refusal and returns False."""
        if not self.token or self.headers.get('Host', '') not in ('127.0.0.1:%s' % self.port, 'localhost:%s' % self.port):
            self.send(403, {'error': 'refused'})
            return False
        k = parse_qs(u.query).get('k', [''])[0]
        if self.command == 'GET' and u.path in ('/', '/index.html') and k:
            if not hmac.compare_digest(k, self.token):
                self.send(403, LOCKED_PAGE, 'text/html; charset=utf-8')
                return False
            self.send_response(303)                     # drop the token from the address bar
            self.send_header('Set-Cookie', '%s=%s; Path=/; HttpOnly; SameSite=Strict' % (self.cookie_name(), self.token))
            self.send_header('Location', '/')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return False
        c = SimpleCookie(self.headers.get('Cookie', '')).get(self.cookie_name())
        if c and hmac.compare_digest(c.value, self.token):
            return True
        if self.command == 'GET' and u.path in ('/', '/index.html'):
            self.send(403, LOCKED_PAGE, 'text/html; charset=utf-8')
        else:
            self.send(403, {'error': 'locked: open Holodeck with the link in its console window'})
        return False

    def send(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def _safely(self, fn):
        """Any failure in a request becomes a JSON error answer and an Activity-log line, instead of
        a dropped connection that leaves the page waiting (and a button disabled)."""
        try:
            fn()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass                                  # the browser went away: nobody to answer
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self.app.log('error in %s: %r' % (urlparse(self.path).path, e))
            except Exception:  # noqa: BLE001
                pass
            try:
                self.send(500, {'error': 'Holodeck hit an error: %s (see the Activity log)' % e})
            except Exception:  # noqa: BLE001 - the answer had already started; the page's catch handles it
                pass

    def do_GET(self):
        self._safely(self._get)

    def do_POST(self):
        self._safely(self._post)

    def _get(self):
        u = urlparse(self.path)
        if not self.allowed(u):
            return
        if u.path in ('/', '/index.html'):
            with open(os.path.join(HERE, 'ui', 'index.html'), 'rb') as f:
                return self.send(200, f.read(), 'text/html; charset=utf-8')
        if u.path == '/api/state':
            return self.send(200, self.app.state())
        if u.path == '/api/depththumb':
            q = parse_qs(u.query)
            d = q.get('d', [''])[0]
            inv = d in self.app.go_cfg['sources'] and self.app.go_settings(d)['invert']
            th = os.path.join(LIB, 'thumbs', 'z_%s%s.png' % (d, '_inv' if inv else ''))
            boosted = os.path.join(LIB, 'thumbs', 'zb_%s.png' % d)
            if d in self.app.go_cfg['sources'] and self.app.go_settings(d)['boosts'] and os.path.exists(boosted):
                th = boosted                         # the depth as used, with region boosts merged in
            elif not os.path.exists(th):
                im = self.app.depth_image(d)
                if im is None:
                    return self.send(404, {'error': 'no depth yet'})
                im.thumbnail((320, 427)); im.save(th)
            near = float(q.get('near', ['1'])[0])
            if near >= 1:
                with open(th, 'rb') as f:
                    return self.send(200, f.read(), 'image/png')
            # the depth as it will be used: clipped at the cut-off, the clipped part tinted red
            import io
            import numpy as np
            from PIL import Image
            a = np.asarray(Image.open(th).convert('L'), np.float32)
            cut = a > near * 255
            g = np.clip(a / (near * 255) * 255, 0, 255)
            rgb = np.stack([g, g, g], -1)
            rgb[cut] = rgb[cut] * 0.45 + np.array([255, 40, 40]) * 0.55
            buf = io.BytesIO()
            Image.fromarray(rgb.astype(np.uint8)).save(buf, 'PNG')
            return self.send(200, buf.getvalue(), 'image/png')
        if u.path == '/api/gogallery':
            return self.send(200, self.app.go_gallery())
        if u.path == '/api/goondevice':
            return self.send(200, self.app.go_on_device())
        if u.path == '/api/effects':
            return self.send(200, {'loop': effects.describe('loop'), 'render': effects.describe('render')})
        if u.path == '/api/gpu':
            return self.send(200, self.app.gpu_state())
        if u.path == '/api/fthumb':
            p = parse_qs(u.query).get('p', [''])[0]
            try:
                th = self.app.file_thumb(p)
            except (OSError, ValueError) as e:
                return self.send(404, {'error': str(e)})
            if not th:
                return self.send(404, {'error': 'not a browsed file'})
            with open(th, 'rb') as f:
                return self.send(200, f.read(), 'image/jpeg')
        if u.path == '/api/devthumb':
            name = parse_qs(u.query).get('f', [''])[0]
            try:
                th = self.app.dev_thumb(name)
            except (OSError, RuntimeError, ValueError) as e:
                return self.send(404, {'error': str(e)})
            with open(th, 'rb') as f:
                return self.send(200, f.read(), 'image/jpeg')
        if u.path == '/api/thumb' and 'd' in parse_qs(u.query):
            d = parse_qs(u.query)['d'][0]
            if is_dv(d):
                th = self.app.dv_thumb(d)
                if not th:
                    return self.send(404, {'error': 'connect the Portrait once to see this video'})
                with open(th, 'rb') as f:
                    return self.send(200, f.read(), 'image/jpeg')
            if d not in self.app.go_cfg['sources']:
                return self.send(404, {'error': 'no such photo'})
            with open(self.app.thumb_digest(d), 'rb') as f:
                return self.send(200, f.read(), 'image/jpeg')
        if u.path == '/api/thumb':
            iid = parse_qs(u.query).get('id', [''])[0]
            if iid not in self.app.items:
                return self.send(404, {'error': 'no such item'})
            with open(self.app.thumb(iid), 'rb') as f:
                return self.send(200, f.read(), 'image/jpeg')
        self.send(404, {'error': 'not found'})

    def _post(self):
        if not self.allowed(urlparse(self.path)):
            return
        # same-origin only: a web page elsewhere must not drive this app
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        if origin and urlparse(origin).netloc != host:
            return self.send(403, {'error': 'cross-origin request refused'})
        n = int(self.headers.get('Content-Length') or 0)
        if urlparse(self.path).path == '/api/upload':    # a dropped photo's bytes (name in X-File-Name)
            if n > UPLOAD_MAX:
                return self.send(200, {'error': 'too big for a photo (over %d MB)' % (UPLOAD_MAX >> 20)})
            from urllib.parse import unquote
            data = self.rfile.read(n)
            return self.send(200, self.app.save_dropped(unquote(self.headers.get('X-File-Name', '')), data))
        body = json.loads(self.rfile.read(n) or b'{}')
        a, path = self.app, urlparse(self.path).path
        if path == '/api/add':
            return self.send(200, {'ok': True, 'msg': a.add(body.get('paths', []), body.get('settings'))})
        elif path == '/api/remove':
            a.remove(body['id'])
        elif path == '/api/plan':
            return self.send(200, a.plan(body.get('playlist', [])))
        elif path == '/api/apply':
            a.jobs.put(('sync', list(body.get('playlist', []))))
            a.log('apply queued')
        elif path == '/api/delete':
            a.jobs.put(('delete', body['mp4']))
        elif path == '/api/rescan':
            a.rescan()
        elif path == '/api/retry':
            it = a.items.get(body['id'])
            if it:
                it['status'] = 'queued'
                a.jobs.put(('convert', it['id']))
        elif path == '/api/go/add':
            return self.send(200, {'ok': True, 'msg': a.go_add(body.get('ids', []), body.get('paths', []), body.get('pid'))})
        elif path == '/api/go/playlist':
            a.go_set_playlist(body.get('playlist', []), body.get('pid'))
        elif path == '/api/go/duration':
            a.go_set_duration(body.get('digest'), body.get('seconds'))
        elif path == '/api/go/sway':
            a.go_set_sway(body.get('level'), body.get('digest'))
        elif path == '/api/go/loop':
            err = a.go_set_loop(body.get('digest'), body.get('name') or None, body.get('params'))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/go/render':
            err = a.go_set_render(body.get('digest'), body.get('name') or None, body.get('params'))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/browse':
            return self.send(200, a.browse(body.get('paths', [])))
        elif path == '/api/pl/new':
            return self.send(200, {'ok': True, 'id': a.pl_new(body.get('name'), body.get('copy'))})
        elif path == '/api/go/square':
            err = a.set_square(body.get('action'))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/pl/hide':
            err = a.pl_hide(body.get('pid') or a.go_cfg.get('active'), body.get('digest'), bool(body.get('hidden')))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/pl/rename':
            a.pl_rename(body.get('id'), body.get('name'))
        elif path == '/api/pl/delete':
            err = a.pl_delete(body.get('id'))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/pl/activate':
            a.pl_activate(body.get('id'))
        elif path == '/api/pl/addportrait':
            return self.send(200, {'ok': True, 'msg': a.pl_add_portrait(body.get('pid'), body.get('mp4s'))})
        elif path == '/api/pl/fromportrait':
            pid, n, dvs = a.pl_from_portrait(body.get('mp4s'), body.get('name'))
            return self.send(200, {'ok': True, 'id': pid, 'photos': n, 'videos': dvs})
        elif path == '/api/pl/toportrait':
            mp4s, err = a.pl_to_portrait(body.get('id'))
            return self.send(200, {'error': err} if err else {'ok': True, 'mp4s': mp4s})
        elif path == '/api/go/open':
            try:
                a.go_open(bool(body.get('open', True)))
            except RuntimeError as e:
                return self.send(200, {'error': str(e)})
        elif path == '/api/pickfolder':
            return self.send(200, a.pick_folder())
        elif path == '/api/go/vcopy':
            vid = a.go_vcopy(body.get('digest'))
            return self.send(200, {'ok': True, 'digest': vid} if vid else {'error': 'no such photo'})
        elif path == '/api/go/settings':
            a.show['compare'] = None                 # an edit ends the comparison
            r = body.get('reset')
            a.go_set_settings(body.get('digest'), body.get('settings'), 'keepcrop' if r == 'keepcrop' else bool(r))
        elif path == '/api/go/order':
            a.go_order(body.get('mode'), body.get('folder'), body.get('pid'))
        elif path == '/api/go/cache':
            a.go_cfg['cacheMB'] = max(300, float(body.get('mb', 3000))); a.go_save()
            if a.go_serial():
                a.go_prune_cache(a.go_serial())
        elif path == '/api/go/pack':
            if getattr(a, 'pack_job', None):
                return self.send(200, {'error': 'a pack is already being made'})
            pid = body.get('pid')
            pl = a.go_pl(pid)
            if not pl:
                return self.send(200, {'error': 'no such playlist'})
            folder = paths.OUT                       # "out" in config.json (no folder dialog)
            os.makedirs(folder, exist_ok=True)
            threading.Thread(target=a.go_pack, args=(pid, folder), daemon=True).start()
            return self.send(200, {'ok': True, 'msg': 'Packing "%s" (%d photos) into %s: missing Go frames are made first; a message here says when it is done' % (pl['name'], len(pl['items']), folder)})
        elif path == '/api/photofolder':             # a playlist photo's folder, for the Add photos gallery
            return self.send(200, a.photo_folder(body.get('digest')))
        elif path == '/api/gpu':                     # Settings: use the graphics card (from the next start)
            return self.send(200, a.gpu_set(bool(body.get('on'))))
        elif path == '/api/openfolder':              # Explorer on a finished pack (only inside "out")
            pth = os.path.abspath(body.get('path') or '')
            if os.path.isdir(pth) and os.path.normcase(pth).startswith(os.path.normcase(os.path.abspath(paths.OUT)) + os.sep):
                os.startfile(pth)
            else:
                return self.send(200, {'error': 'not a pack folder'})
        elif path == '/api/go/export':
            if a.export_job:
                return self.send(200, {'error': 'an export is already running'})
            digests = list(a.go_list()) if body.get('all') else [body.get('digest')]
            picked = a.pick_folder('pick a folder for the RGB-D files', key='export')
            if picked.get('error'):
                return self.send(200, {'error': picked['error']})
            folder = picked.get('path')
            if not folder:
                return self.send(200, {'ok': True, 'msg': 'Export cancelled'})
            threading.Thread(target=a.go_export, args=(digests, folder), daemon=True).start()
            return self.send(200, {'ok': True, 'msg': 'Exporting %d photo(s) to %s' % (len(digests), folder)})
        elif path == '/api/go/compare':
            err = a.go_compare(body.get('on'))
            if err:
                return self.send(200, {'error': err})
        elif path == '/api/go/depthat':
            v = a.depth_at(body.get('digest'), float(body.get('x', 0.5)), float(body.get('y', 0.5)))
            return self.send(200, {'error': 'no depth map yet'} if v is None else {'ok': True, 'raw': v})
        elif path == '/api/go/focusat':
            v = a.depth_at(body.get('digest'), float(body.get('x', 0.5)), float(body.get('y', 0.5)))
            if v is None:
                return self.send(200, {'error': 'no depth map yet'})
            near = a.go_settings(body.get('digest'))['near']
            f = round(min(1.0, v / near), 3)             # in the depth as rendered (after the near limit)
            a.go_set_settings(body.get('digest'), {'focus': f})
            return self.send(200, {'ok': True, 'focus': f, 'raw': v})
        elif path == '/api/go/nav':
            a.go_nav(body.get('to', 'next'))
        elif path == '/api/dev/show':
            try:
                err = a.dev_show(body.get('name', ''))
            except (OSError, RuntimeError) as e:
                err = str(e)
            return self.send(200, {'error': err} if err else {'ok': True})
        elif path == '/api/go/play':
            if 'interval' in body:
                a.go_cfg['interval'] = max(2, float(body['interval'])); a.go_save()
            if 'playing' in body:
                a.show['playing'] = bool(body['playing']); a.show['changed'] = time.time()
        elif path == '/api/variant':
            it = a.items.get(body['id'])
            if it:
                s = dict(it['settings'], depthiness=float(body['depthiness']), focus=float(body['focus']))
                threading.Thread(target=a.add_one, args=(it['source'], s, it['serial']), daemon=True).start()
        else:
            return self.send(404, {'error': 'not found'})
        self.send(200, {'ok': True})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--port', type=int, default=7460)
    ap.add_argument('--device', help='a folder to use as the Portrait (testing)')
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args()
    os.environ.setdefault('HF_HUB_OFFLINE', '1')
    Handler.token, Handler.port = secrets.token_urlsafe(24), a.port
    Handler.app = App(a.device)
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    url = 'http://127.0.0.1:%d/?k=%s' % (a.port, Handler.token)
    print('Holodeck on', url, flush=True)
    print('(this link is the key: a new one is made at every start; keep it to yourself)', flush=True)
    if not a.no_browser:
        import webbrowser
        webbrowser.open(url)
        import goview                        # the Go's window may have pulled the browser onto the Go
        threading.Thread(target=lambda: print('browser window:', goview.move_to_primary('Holodeck'),
                                              flush=True), daemon=True).start()
    srv.serve_forever()


if __name__ == '__main__':
    main()
