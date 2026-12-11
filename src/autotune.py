"""Pick the depth model that suits this PC and save it in config.json ("model").

    autotune.py [--budget 4] [--models da2-small,da2-large] [--dry-run]

Times every installed Depth Anything V2 model (small -> base -> large) on this PC's best device
(Intel GPU via OpenVINO, NVIDIA via CUDA, else the CPU) with a synthetic 12 MP picture (no photos
are read), and keeps the largest one whose time per photo stays within --budget seconds.
Larger = better depth, slower. Nothing is written unless a model passes; offline only.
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


def time_model(name, img, runs=3):
    import depthmap
    t = time.time()
    proc, net = depthmap.load(name)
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

    img = test_picture()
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
            load_s, per, device = time_model(name, img)
        except BaseException as e:                          # noqa: BLE001 - incl. sys.exit from load()
            print('%-10s failed: %s' % (name, e))
            results[name] = {'failed': str(e)[:200]}
            break
        ok = per <= a.budget
        results[name] = {'seconds_per_photo': round(per, 2), 'load_seconds': round(load_s, 1)}
        print('%-10s %.2f s per photo on %s  %s' % (name, per, device, 'OK' if ok else 'too slow (budget %.1f s)' % a.budget))
        if ok:
            best = name
        else:
            break                                           # larger ones are slower still

    if not best:
        best = cands[0]
        print('No model met the budget; using the fastest one, %s.' % best)
    print()
    print('Chosen model: %s' % best)
    if a.dry_run:
        print('(dry run: config.json not changed)')
        return
    save(best, {'date': datetime.date.today().isoformat(), 'device': device, 'budget_seconds': a.budget,
                'results': results})
    print('Saved to %s' % paths.CONFIG)
    if best != paths.MODEL:
        print('Restart Holodeck to use it. Depth maps and Go frames are then made again with %s,'
              ' once per photo, in the background.' % best)


if __name__ == '__main__':
    main()
