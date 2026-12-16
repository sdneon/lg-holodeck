"""The Looking Glass Portrait as Studio leaves it: a USB drive of `<source>__lkgrec.mp4` videos, played
in the order of playlist.m3u (playlist.json is Studio's bookkeeping, kept in step), plus the unit's
lens calibration in LKG_calibration/visual.json.

Writes are made safe for a drive that can drop mid-write: videos are copied as `.part` and renamed
when complete; the playlists are backed up on the PC, written as `.tmp` and swapped in.
"""
import json, os, shutil, time

SUFFIX = '__lkgrec.mp4'
CALIB = os.path.join('LKG_calibration', 'visual.json')


def calib_roots():
    """Drive roots holding a Looking Glass calibration (Portrait drive, the Go's small drive), without
    'no disk' pop-ups."""
    import ctypes, string
    k = ctypes.windll.kernel32
    k.SetErrorMode(0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
    mask = k.GetLogicalDrives()
    roots = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = letter + ':\\'
        if mask >> i & 1 and k.GetDriveTypeW(root) in (2, 3) and os.path.isfile(os.path.join(root, CALIB)):
            roots.append(root)
    return roots


def find():
    """Drive roots that look like a Portrait (calibration + playlist)."""
    return [r for r in calib_roots() if is_portrait(r)]


def read_calib(path):
    """visual.json with the {"value": x} wrappers removed."""
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    return {k: (v['value'] if isinstance(v, dict) and 'value' in v else v) for k, v in raw.items()}


def is_portrait_calib(c):
    return (int(c.get('screenW', 0)), int(c.get('screenH', 0))) == (1536, 2048)


def calib_kind(c):
    """'portrait' | 'gen1' (1st-generation, landscape: 8.9" or 15.6" Large) | 'go'."""
    if is_portrait_calib(c):
        return 'portrait'
    if c.get('gen1') or int(c.get('screenW', 0)) > int(c.get('screenH', 0)):
        return 'gen1'
    return 'go'


def calib_name(c):
    """The device's name in messages: Go | Portrait | Large (15.6") | Looking Glass (other 1st gen)."""
    kind = calib_kind(c)
    if kind == 'gen1':
        return 'Large' if int(c.get('screenW', 0)) == 3840 else 'Looking Glass'
    return 'Portrait' if kind == 'portrait' else 'Go'


def is_portrait(root):
    return os.path.isfile(os.path.join(root, CALIB)) and os.path.isfile(os.path.join(root, 'playlist.m3u'))


def source_name(mp4):
    return mp4[:-len(SUFFIX)] if mp4.endswith(SUFFIX) else mp4


class Portrait:
    def __init__(self, root, backup_dir):
        self.root = root
        self.backup_dir = backup_dir

    def path(self, name):
        return os.path.join(self.root, name)

    def read(self):
        """Everything the app shows about the device, from one pass over the drive."""
        with open(self.path(CALIB), encoding='utf-8') as f:
            calib = {k: (v['value'] if isinstance(v, dict) and 'value' in v else v) for k, v in json.load(f).items()}
        with open(self.path('playlist.m3u'), encoding='utf-8') as f:
            playlist = [l.strip() for l in f if l.strip()]
        try:
            with open(self.path('playlist.json'), encoding='utf-8') as f:
                entries = json.load(f)
        except (OSError, ValueError):
            entries = []
        files = {e.name: e.stat().st_size for e in os.scandir(self.root) if e.is_file() and e.name.endswith(SUFFIX)}
        usage = shutil.disk_usage(self.root)
        return {'root': self.root, 'serial': calib.get('serial', '?'), 'calib': calib, 'playlist': playlist,
                'entries': entries, 'files': files, 'free': usage.free, 'total': usage.total}

    def copy_in(self, local, name, progress=None, chunk=1 << 20):
        dest, part = self.path(name), self.path(name + '.part')
        total = os.path.getsize(local)
        done = 0
        try:
            with open(local, 'rb') as src, open(part, 'wb') as out:
                while True:
                    buf = src.read(chunk)
                    if not buf:
                        break
                    out.write(buf)
                    done += len(buf)
                    if progress:
                        progress(done, total)
                out.flush()
                os.fsync(out.fileno())
            if os.path.getsize(part) != total:
                raise OSError('short copy: %d of %d bytes' % (os.path.getsize(part), total))
            os.replace(part, dest)
        except OSError:
            try:
                os.remove(part)
            except OSError:
                pass
            raise

    def delete(self, name):
        if not name.endswith(SUFFIX):
            raise ValueError('not a hologram video: %s' % name)
        os.remove(self.path(name))

    def backup(self):
        dest = os.path.join(self.backup_dir, time.strftime('%Y%m%d-%H%M%S'))
        os.makedirs(dest, exist_ok=True)
        for f in ('playlist.m3u', 'playlist.json'):
            if os.path.exists(self.path(f)):
                shutil.copy2(self.path(f), dest)
        return dest

    def write_playlist(self, names, old_entries):
        """names: mp4 file names in play order. Keeps Studio's json entries for items it knows."""
        by_name = {e.get('filename'): e for e in old_entries if isinstance(e, dict)}
        now = time.strftime('%a %b %d %H:%M:%S %Y')
        entries = [by_name.get(source_name(n)) or {'filename': source_name(n), 'last_updated': now, 'needs_sync': False}
                   for n in names]
        self._write('playlist.json', json.dumps(entries, indent=4, ensure_ascii=False) + '\n')
        self._write('playlist.m3u', ''.join(n + '\n' for n in names))

    def _write(self, name, text):
        tmp = self.path(name + '.tmp')
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path(name))
