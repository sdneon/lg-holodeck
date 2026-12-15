"""Pick the depth model that suits this PC and save it in config.json ("model").

    autotune.py [--budget 4] [--models da2-small,da2-large] [--dry-run]

Times every installed Depth Anything V2 model (small -> base -> large) on this PC's best device
(Intel GPU via OpenVINO, NVIDIA via CUDA, else the CPU) with a synthetic 12 MP picture (no photos
are read), and keeps the largest one whose time per photo stays within --budget seconds.
Larger = better depth, slower. Offline only.
Once the graphics card option is installed (tools\\gpu-setup.bat) the models are timed on the card too:
with it turned on in Holodeck's Settings the model is chosen by those times; turned off, autotune says
whether turning it on is worth it. Not installed but an AMD/NVIDIA card is present: it says so.
"""
import argparse, datetime, gc, json, os, statistics, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402

ORDER = ['da2-small', 'da2-base', 'da2-large']      # quality ascending


def free_ram_gb():
    import ctypes

    class MS(ctypes.Structure):
        _fields_ = [('len', ctypes.c_ulong), ('load', ctypes.c_ulong)] + \
                   [(n, ctypes.c_ulonglong) for n in ('total', 'avail', 'tpf', 'apf', 'tv', 'av', 'aev')]
    m = MS()
    m.len = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail / 2 ** 30


def model_gb(name):
    p = os.path.join(paths.MODELS, name, 'model.safetensors')
    return os.path.getsize(p) / 2 ** 30 if os.path.exists(p) else 0


def test_picture():
    import numpy as np
    from PIL import Image
    h, w = 3024, 4032                                  # a typical phone photo
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rng = np.random.default_rng(0)
    a = np.stack([x / w * 255, y / h * 255, (x + y) / (w + h) * 255], -1) + rng.normal(0, 20, (h, w, 3))
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), 'RGB')


def other_cards():
    """Names of AMD / NVIDIA graphics cards (for the hint to install the graphics card option), or []."""
    import subprocess
    try:
        out = subprocess.run(['powershell', '-NoProfile', '-Command', '(Get-CimInstance Win32_VideoController).Name'],
                             capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
    except Exception:  # noqa: BLE001
        return []
    return [n.strip() for n in out.splitlines() if any(k in n.lower() for k in ('amd', 'radeon', 'nvidia', 'geforce'))]


def time_model(name, img, runs=3, dml=False):
    import depthmap
    t = time.time()
    proc, net = depthmap.load(name, dml=dml)
    load_s = time.time() - t
    depthmap.to_gray(depthmap.predict(proc, net, img))  # warm-up (GPU kernels)
    times = []
    for _ in range(runs):
        t = time.time()
        depthmap.to_gray(depthmap.predict(proc, net, img))
        times.append(time.time() - t)
    del proc, net
    gc.collect()
    return load_s, statistics.median(times), depthmap.load.device


def save(model, info):
    cfg = paths.read_config()
    cfg['model'] = model
    cfg['autotune'] = info
    tmp = paths.CONFIG + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(cfg, f, indent=2)
        f.write('\n')
    os.replace(tmp, paths.CONFIG)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--budget', type=float, default=4.0, help='max seconds per photo (default 4)')
    p.add_argument('--models', help='comma list to test (default: all installed of %s)' % ', '.join(ORDER))
    p.add_argument('--dry-run', action='store_true', help='measure only; do not write config.json')
    a = p.parse_args()

    import torch
    torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))    # half the cores: the PC stays usable
    want = a.models.split(',') if a.models else ORDER
    cands = [m for m in ORDER if m in want and os.path.isdir(os.path.join(paths.MODELS, m))]
    print('Models found in %s: %s' % (paths.MODELS, ', '.join(cands) or 'none'))
    print('Currently configured: %s' % paths.MODEL)
    if not cands:
        sys.exit('No depth model installed; nothing changed.')

    try:
        import gpu
    except ImportError:                                     # a build without the graphics card option
        gpu = None
    img = test_picture()
    print('\nOn the processor (or an Intel GPU):')
    results, best, device = run_pass(cands, img, a.budget, dml=False)
    # the graphics card (DirectML): timed only once it is installed (tools\gpu-setup.bat)
    gres, gbest, on = {}, None, bool(gpu and gpu.wanted())
    if gpu is None:
        pass
    elif gpu.installed():
        if gpu.activate(force=True):
            print('\nOn the graphics card (DirectML)%s:' % ('' if on else ', which is turned off in Holodeck\'s Settings'))
            gres, gbest, _ = run_pass(cands, img, a.budget, dml=True)
        else:
            print('\nGraphics card option installed but not usable: %s' % gpu.why)
    else:
        cards = other_cards()
        if cards:
            print('\nGraphics card found (%s): tools\\gpu-setup.bat lets Holodeck use it for depth maps and face'
                  ' effects, several times faster (opt-in); then run autotune again.' % ', '.join(cards))

    if not best:
        best = cands[0]
        print('No model met the budget on the processor; the fastest one is %s.' % best)
    use_card = bool(on and gbest)
    chosen = gbest if use_card else best
    print()
    if gbest and not on:
        faster = results.get(gbest, {}).get('seconds_per_photo')
        gper = gres[gbest]['seconds_per_photo']
        if ORDER.index(gbest) > ORDER.index(best) or (faster and faster >= 1.5 * gper):
            print('Recommended: turn on the graphics card (Holodeck -> Settings -> "Use the graphics card", restart'
                  ' Holodeck), then run autotune again: %s at %.2f s per photo there, against %s at %.2f s now.'
                  % (gbest, gper, best, results[best]['seconds_per_photo'] if 'seconds_per_photo' in results.get(best, {}) else float('nan')))
            print()
    print('Chosen model: %s%s' % (chosen, ' (on the graphics card)' if use_card else ''))
    if a.dry_run:
        print('(dry run: config.json not changed)')
        return
    save(chosen, {'date': datetime.date.today().isoformat(), 'device': 'dml' if use_card else device,
                  'budget_seconds': a.budget, 'results': results, 'results_graphics_card': gres or None})
    print('Saved to %s' % paths.CONFIG)
    if chosen != paths.MODEL:
        print('Restart Holodeck to use it. Depth maps and Go frames are then made again with %s,'
              ' once per photo, in the background.' % chosen)


def run_pass(cands, img, budget, dml):
    """Times the models smallest first and stops at the first that is too slow: (results, best, device)."""
    results, best, device = {}, None, None
    for name in cands:
        need = model_gb(name) * 3 + 1                       # weights + conversion/inference headroom
        free = free_ram_gb()
        if free < need:
            print('%-10s skipped: needs about %.1f GB free memory, %.1f GB free now' % (name, need, free))
            results[name] = {'skipped': 'memory'}
            break
        print('%-10s loading (the first time on a PC it is prepared for the GPU, which can take minutes)...'
              % name, flush=True)
        try:
            load_s, per, device = time_model(name, img, dml=dml)
        except BaseException as e:                          # noqa: BLE001 - incl. sys.exit from load()
            print('%-10s failed: %s' % (name, e))
            results[name] = {'failed': str(e)[:200]}
            break
        if dml and device != 'dml':                         # e.g. no graphics-card copy of this model
            print('%-10s not on the graphics card (run tools\\gpu-setup.bat again)' % name)
            results[name] = {'failed': 'no graphics-card copy'}
            continue
        ok = per <= budget
        results[name] = {'seconds_per_photo': round(per, 2), 'load_seconds': round(load_s, 1)}
        print('%-10s %.2f s per photo on %s  %s' % (name, per, device, 'OK' if ok else 'too slow (budget %.1f s)' % budget))
        if ok:
            best = name
        else:
            break                                           # larger ones are slower still
    return results, best, device


if __name__ == '__main__':
    main()
