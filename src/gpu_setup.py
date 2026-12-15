"""Install the graphics card option (DirectML) once: onnxruntime-directml in runtime\\extras\\directml, the
depth models' ONNX copies (models\\<name>\\onnx) and, when Faces is installed, its warp + decode
(models\\liveportrait\\ov\\warp_decode.onnx); then one short test run on the card.

    runtime\\python\\python.exe -I src\\gpu_setup.py [--from FOLDER]

--from: a folder with the wheels (onnxruntime_directml-*.whl ...) to use instead of downloading.
Close Holodeck first (its files are in use while it runs). Installing doesn't turn it on: Holodeck's
Settings -> "Use the graphics card" does, after a restart. Nothing is installed outside this app's folders.
"""
import glob, importlib.metadata, json, os, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
import gpu  # noqa: E402

PACKAGES = ['onnxruntime-directml==1.23.0', 'onnx==1.23.2']   # onnx: the exporter only


def prune(target):
    """Remove what the runtime has already (numpy, sympy, packaging...): the DirectML folder comes first on
    the import path, so a second copy would replace the runtime's own for torch and the rest."""
    gone = []
    for di in glob.glob(os.path.join(target, '*.dist-info')):
        try:
            name = importlib.metadata.Distribution.at(di).metadata['Name']
            importlib.metadata.version(name)          # in the runtime (target is not on sys.path here)
        except Exception:  # noqa: BLE001 - not in the runtime: keep
            continue
        rec = os.path.join(di, 'RECORD')
        tops = set()
        if os.path.exists(rec):
            with open(rec, encoding='utf-8') as f:
                for line in f:
                    rel = line.split(',')[0]
                    if rel and not rel.startswith('..'):
                        tops.add(rel.replace('\\', '/').split('/')[0])
        for t in tops | {os.path.basename(di)}:
            p = os.path.join(target, t)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.isfile(p):
                os.remove(p)
        gone.append(name)
    for p in ('bin', 'share', 'pyreadline3', 'readline.py', 'coloredlogs.pth'):   # console extras: not used, and
        p = os.path.join(target, p)                                            # readline.py would shadow Python's
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.isfile(p):
            os.remove(p)
    for p in glob.glob(os.path.join(target, 'pyreadline3-*.dist-info')):
        shutil.rmtree(p, ignore_errors=True)
    return gone


def main():
    src = sys.argv[sys.argv.index('--from') + 1] if '--from' in sys.argv else None
    os.environ['HF_HUB_OFFLINE'] = '1'               # the models are local: nothing but pip goes online
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    print('Graphics card option (DirectML). Files go to:\n  %s\n  %s\n' % (gpu.DIR, paths.MODELS))

    print('1/4 onnxruntime-directml')
    shutil.rmtree(gpu.DIR + '.old', ignore_errors=True)   # left by an older setup run
    if os.path.isdir(gpu.DIR):
        # Windows lets a folder with loaded DLLs be renamed, but never deletes a loaded DLL: try onnxruntime's own
        # first (loaded by any program using it), so a running Holodeck stops the setup before anything is removed
        probe = os.path.join(gpu.DIR, 'onnxruntime', 'capi', 'onnxruntime_pybind11_state.pyd')
        try:
            if os.path.exists(probe):
                os.remove(probe)
            shutil.rmtree(gpu.DIR)
        except OSError as e:
            raise RuntimeError('%s is in use: close Holodeck (and its tools) first, then run this again (%s)' % (gpu.DIR, e))
    os.makedirs(gpu.DIR)
    cons = os.path.join(gpu.DIR, 'constraints.txt')
    with open(cons, 'w') as f:                        # the runtime's own numpy, never a second copy
        f.write('numpy==%s\n' % importlib.metadata.version('numpy'))
    cmd = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location', '-q',
           '--target', gpu.DIR, '--cache-dir', os.path.join(paths.RUNTIME, 'pip-cache'), '-c', cons]
    if src:
        cmd += ['--find-links', src]
    r = subprocess.run(cmd + PACKAGES)
    if r.returncode:
        raise RuntimeError('pip failed (%d)' % r.returncode)
    os.remove(cons)
    print('    kept out (the runtime has them):', ', '.join(prune(gpu.DIR)) or 'nothing')

    sys.path.insert(0, gpu.DIR)
    import onnxruntime as ort
    if not os.path.abspath(ort.__file__).startswith(gpu.DIR):
        raise RuntimeError('loaded the wrong onnxruntime: %s' % ort.__file__)
    if 'DmlExecutionProvider' not in ort.get_available_providers():
        raise RuntimeError('DirectML is not available on this PC (needs a DirectX 12 graphics card and driver)')
    print('    onnxruntime %s, DirectML available' % ort.__version__)

    print('2/4 depth models for the graphics card')
    import depthmap
    names = sorted(n for n in os.listdir(paths.MODELS)
                   if os.path.isfile(os.path.join(paths.MODELS, n, 'model.safetensors'))
                   and os.path.isfile(os.path.join(paths.MODELS, n, 'config.json')))
    for n in names:
        if os.path.isfile(os.path.join(paths.MODELS, n, 'onnx', 'model.onnx')):
            print('    %-10s present' % n)
        else:
            t = time.time()
            depthmap.export_onnx(os.path.join(paths.MODELS, n))
            print('    %-10s converted (%.0f s)' % (n, time.time() - t))

    print('3/4 face effects (LivePortrait) for the graphics card')
    try:
        from effects import faces
    except ImportError:                              # a build without the face effects
        faces = None
    if faces is None:
        print('    not in this build: skipped')
    elif not faces.available()[0]:
        print('    Faces is not installed: skipped (run gpu-setup again after faces-setup)')
    elif os.path.isfile(faces.ONNX_WD):
        print('    present')
    else:
        t = time.time()
        faces.convert_onnx(log=lambda m: None)
        print('    converted (%.0f s)' % (time.time() - t))

    print('4/4 test run on the graphics card (%s)' % paths.MODEL)
    import numpy as np
    folder = os.path.join(paths.MODELS, paths.MODEL)
    if not os.path.isfile(os.path.join(folder, 'onnx', 'model.onnx')):
        folder = os.path.join(paths.MODELS, names[0]) if names else None
    if folder:
        from transformers import AutoImageProcessor
        proc = AutoImageProcessor.from_pretrained(folder)
        net = depthmap.DMLModel(folder)
        from PIL import Image
        img = Image.new('RGB', (768, 1024), (120, 150, 200))
        times = []
        for _ in range(3):
            t = time.time(); d = depthmap.predict(proc, net, img); times.append(time.time() - t)
        if not np.isfinite(d).all():
            raise RuntimeError('the graphics card gave invalid depth: leave the option off')
        print('    %s: %.2f s per photo (first %.2f s)' % (os.path.basename(folder), min(times[1:]), times[0]))
    with open(gpu.INSTALLED, 'w', encoding='utf-8') as f:
        json.dump({'packages': PACKAGES, 'onnxruntime': ort.__version__, 'date': time.strftime('%Y-%m-%d')}, f, indent=1)
    print('\nDone. To use it: Holodeck -> Settings (bottom of the page) -> "Use the graphics card", then restart Holodeck.')
    print('autotune.bat then also times the depth models on the graphics card.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print('\nSetup failed: %s' % e)
        sys.exit(1)
