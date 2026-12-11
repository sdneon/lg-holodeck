"""Where the big folders live: config.json in the app folder (the one above src\\), else the defaults below.

config.json keys (all optional; relative paths are relative to the app folder):
    "library"  your playlists, depth maps, frames, thumbnails, converted videos   (default library)
    "runtime"  portable python + ffmpeg                                         (default runtime)
    "models"   depth models (+ OpenVINO GPU cache, so it must be writable)       (default models)
    "backup"   copies taken off devices before changing them                     (default device-backup)
    "out"      work files of the command-line tools                              (default out)
    "model"    depth model folder name in models\ (written by autotune.bat)      (default da2-small)
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE) if os.path.basename(HERE).lower() == 'src' else HERE   # the app folder
CONFIG = os.path.join(ROOT, 'config.json')
DEFAULTS = {'library': 'library', 'runtime': 'runtime', 'models': 'models',
            'backup': 'device-backup', 'out': 'out'}
DEFAULT_MODEL = 'da2-small'


def read_config():
    if not os.path.exists(CONFIG):
        return {}
    with open(CONFIG, encoding='utf-8-sig') as f:
        return json.load(f)


def _load(user):
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in user.items() if k in DEFAULTS and v})
    return {k: os.path.normpath(os.path.join(ROOT, os.path.expandvars(v))) for k, v in cfg.items()}


_user = read_config()
P = _load(_user)
LIBRARY, RUNTIME, MODELS, BACKUP, OUT = P['library'], P['runtime'], P['models'], P['backup'], P['out']
MODEL = _user.get('model') or DEFAULT_MODEL
if not os.path.isdir(os.path.join(MODELS, MODEL)):     # configured model not on this PC: use the default
    MODEL = DEFAULT_MODEL
P['model'] = MODEL

if __name__ == '__main__':          # used by the .cmd launchers: `python paths.py runtime`
    import sys
    print(P[sys.argv[1]] if len(sys.argv) > 1 else json.dumps(P, indent=2))
