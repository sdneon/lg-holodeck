"""Opt-in: the graphics card through DirectML (onnxruntime-directml) for depth maps and the face effects.

Off unless both: tools\\gpu-setup.bat installed it (runtime\\extras\\directml) and config.json has
"gpu": "directml" (Holodeck: Settings -> Use the graphics card). A card is never used otherwise: a GPU
hang on some PCs means a hard reset. DirectML runs on any DirectX 12 card (AMD, Intel, NVIDIA).

The models run from ONNX files made by the setup (models\\<depth model>\\onnx\\model.onnx and
models\\liveportrait\\ov\\warp_decode.onnx); nothing is converted at run time, so a model without its ONNX
file simply stays on the CPU. The setting takes effect when Holodeck starts.
"""
import json, os, sys

import paths

DIR = os.path.join(paths.RUNTIME, 'extras', 'directml')
INSTALLED = os.path.join(DIR, 'installed.json')
KEY, VALUE = 'gpu', 'directml'
_active = None
why = ''                       # why it is not active, for the page and the log


def wanted():
    try:
        return paths.read_config().get(KEY) == VALUE
    except (OSError, ValueError):
        return False


def installed():
    return os.path.isfile(INSTALLED)


def set_wanted(on):
    """Write the setting into config.json (other keys kept). Takes effect at the next start."""
    try:
        cfg = paths.read_config()
    except ValueError:
        raise RuntimeError('config.json is not valid JSON: fix or delete it first')
    if on:
        cfg[KEY] = VALUE
    else:
        cfg.pop(KEY, None)
    tmp = paths.CONFIG + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, paths.CONFIG)


def activate(force=False):
    """True when the graphics card is to be used and works: puts the DirectML onnxruntime first on the
    import path. Call before anything imports onnxruntime (Holodeck does so at start); once per process.
    force: also when the setting is off (autotune's timing, once it is installed)."""
    global _active, why
    if _active is not None:
        return _active
    _active = False
    if not (wanted() or force):
        why = 'off (Settings)'
        return False
    if not installed():
        why = 'not installed: run tools\\gpu-setup.bat'
        return False
    ort = sys.modules.get('onnxruntime')
    if ort is not None and not os.path.abspath(ort.__file__).startswith(DIR + os.sep):
        why = 'another onnxruntime was loaded first (restart Holodeck)'
        return False
    if DIR not in sys.path:
        sys.path.insert(0, DIR)
    try:
        import onnxruntime as ort
        if 'DmlExecutionProvider' not in ort.get_available_providers():
            why = 'DirectML is not available on this PC (DirectX 12 card and driver needed)'
            return False
    except Exception as e:  # noqa: BLE001
        why = "onnxruntime-directml didn't load (%s): run tools\\gpu-setup.bat again" % e
        return False
    _active, why = True, ''
    return True


def session(path):
    """An onnxruntime session on the graphics card; raises if DirectML would not actually run it."""
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.enable_mem_pattern = False                         # required by DirectML
    o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    o.log_severity_level = 3
    s = ort.InferenceSession(path, o, providers=[('DmlExecutionProvider', {'device_id': 0}), 'CPUExecutionProvider'],
                             disabled_optimizers=['TransposeOptimizer'])   # its transpose optimisation breaks portrait-shaped pictures on some versions
    if s.get_providers()[0] != 'DmlExecutionProvider':
        raise RuntimeError('DirectML did not take the model')
    return s


def status():
    return {'wanted': wanted(), 'installed': installed(), 'active': bool(_active), 'why': why}
