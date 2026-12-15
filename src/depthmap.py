"""Offline photo -> depth map -> Looking Glass RGB-D (photo | depth, side by side).

    depthmap.py <photo or folder>... [--out DIR] [--model NAME] [--compare] [--force]
    depthmap.py --download NAME        fetch a model into models\\ (the only online step)

Output matches the Looking Glass samples: <name>_depth.jpg (8-bit gray, white = near, full 0-255,
same size as the upright photo) and <name>_rgbd.jpg ((2 x W) x H). --compare scores our depth
against an existing <name>_*_depth.jpg next to the photo instead of writing files.
"""
import argparse, glob, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from paths import MODELS, MODEL  # noqa: E402
import sources  # noqa: E402  (photos upright: sources.upright)
KNOWN = {
    'da2-small': 'depth-anything/Depth-Anything-V2-Small-hf',
    'da2-base': 'depth-anything/Depth-Anything-V2-Base-hf',
    'da2-large': 'depth-anything/Depth-Anything-V2-Large-hf',
    'depth-pro': 'apple/DepthPro-hf',
}
PHOTO_EXT = ('.jpg', '.jpeg', '.png', '.webp')


def parse():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('inputs', nargs='*')
    p.add_argument('--out', help='output folder (default: next to each photo)')
    p.add_argument('--model', default=MODEL, help='one of %s (default from config.json: %s)' % (', '.join(KNOWN), MODEL))
    p.add_argument('--download', metavar='NAME', help='download a model into models\\ and exit')
    p.add_argument('--compare', action='store_true', help='score against existing *_depth.jpg; write nothing')
    p.add_argument('--force', action='store_true', help='redo photos whose _rgbd.jpg exists')
    p.add_argument('--blur', type=float, default=0.0, help='Gaussian blur radius on the depth (px of output)')
    p.add_argument('--quality', type=int, default=95)
    p.add_argument('--threads', type=int, default=max(1, (os.cpu_count() or 2) // 2),
                   help='CPU threads (default: half, so the PC stays usable)')
    p.add_argument('--device', default='auto', choices=['auto', 'cpu', 'gpu'],
                   help='auto: a GPU if available (Intel via OpenVINO, NVIDIA via CUDA), else the CPU')
    return p.parse_args()


def download(name):
    # urllib, not huggingface_hub: on Windows urllib trusts the system certificate store, which a
    # TLS-inspecting proxy needs (huggingface_hub's httpx only trusts certifi)
    import json, ssl, urllib.request
    repo = KNOWN.get(name, name)
    dest = os.path.join(MODELS, name)
    os.makedirs(dest, exist_ok=True)
    ctx = ssl.create_default_context()
    api = 'https://huggingface.co/api/models/%s' % repo
    files = [s['rfilename'] for s in json.load(urllib.request.urlopen(api, context=ctx))['siblings']]
    for f in files:
        if '/' in f or not f.endswith(('.json', '.safetensors', '.txt', '.md')):
            continue
        print('  ', f)
        with urllib.request.urlopen('https://huggingface.co/%s/resolve/main/%s' % (repo, f), context=ctx) as r, \
                open(os.path.join(dest, f), 'wb') as out:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
    print('downloaded', repo, '->', dest)


def intel_gpu(core=None):
    """OpenVINO's name ('GPU' or 'GPU.<n>') of an Intel GPU, or None. Newer OpenVINO builds also
    list AMD cards as 'GPU' (seen with 2026.4), so the vendor is checked by name: other cards are
    used only through the opt-in graphics card setting (gpu.py)."""
    try:
        if core is None:
            import openvino as ov
            core = ov.Core()
        for d in core.available_devices:
            if d.startswith('GPU') and 'intel' in str(core.get_property(d, 'FULL_DEVICE_NAME')).lower():
                return d
    except Exception:  # noqa: BLE001 - no OpenVINO, or no driver
        pass
    return None


def pick_device(want='auto', dml=True):
    """'cpu' | 'dml' (any graphics card via DirectML: only when turned on in Settings, see gpu.py) |
    'ov-gpu' (Intel GPU via OpenVINO) | 'cuda'. auto: a GPU if there is one, else the CPU.
    An AMD GPU is never picked without that setting (see intel_gpu)."""
    if want == 'cpu':
        return 'cpu'
    try:
        import gpu
        if dml and gpu.activate():
            return 'dml'
    except Exception:  # noqa: BLE001
        pass
    try:
        if intel_gpu():
            return 'ov-gpu'
    except Exception:  # noqa: BLE001 - no OpenVINO, or no driver
        pass
    try:
        import torch
        if torch.cuda.is_available():
            return 'cuda'
    except Exception:  # noqa: BLE001
        pass
    if want == 'gpu':
        sys.exit('no usable GPU (Intel GPU via OpenVINO, or NVIDIA via CUDA) found')
    return 'cpu'


class OVModel:
    """The depth model compiled by OpenVINO, answering like the transformers model (predicted_depth)."""

    def __init__(self, torch_model, folder, device='GPU'):
        import openvino as ov
        core = ov.Core()
        xml = os.path.join(folder, 'model.xml')
        if not os.path.exists(xml):                  # converted once, then reused
            import torch
            print('converting the model for OpenVINO (once)...', flush=True)
            os.makedirs(folder, exist_ok=True)
            m = ov.convert_model(torch_model, example_input={'pixel_values': torch.zeros(1, 3, 518, 518)},
                                 input=[('pixel_values', [1, 3, -1, -1])])
            ov.save_model(m, xml)
        core.set_property({'CACHE_DIR': os.path.join(folder, 'cache')})   # GPU kernels compiled once
        self.compiled = core.compile_model(xml, device)
        self.device = device

    def __call__(self, pixel_values=None, **_):
        import torch
        from types import SimpleNamespace
        out = self.compiled(pixel_values.numpy())[0]
        return SimpleNamespace(predicted_depth=torch.from_numpy(out))

    def eval(self):
        return self


class DMLModel(OVModel):
    """The depth model's ONNX file (made by tools\\gpu-setup.bat) on the graphics card via DirectML."""

    def __init__(self, folder):
        import gpu
        self.sess = gpu.session(os.path.join(folder, 'onnx', 'model.onnx'))
        self.device = 'dml'

    def __call__(self, pixel_values=None, **_):
        import torch
        from types import SimpleNamespace
        out = self.sess.run(None, {'pixel_values': pixel_values.numpy()})[0]
        return SimpleNamespace(predicted_depth=torch.from_numpy(out))


def export_onnx(folder):
    """models/<name> -> models/<name>/onnx/model.onnx (dynamic picture size, opset 17), for the graphics card
    via DirectML (gpu.py). Needs the onnx package (tools\\gpu-setup.bat installs it)."""
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    import torch
    from transformers import AutoModelForDepthEstimation
    model = AutoModelForDepthEstimation.from_pretrained(folder).eval()

    class Wrap(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, pixel_values):
            return self.m(pixel_values=pixel_values).predicted_depth

    os.makedirs(os.path.join(folder, 'onnx'), exist_ok=True)
    path = os.path.join(folder, 'onnx', 'model.onnx')
    with torch.no_grad():
        torch.onnx.export(Wrap(model), (torch.zeros(1, 3, 518, 700),), path + '.tmp', input_names=['pixel_values'],
                          output_names=['predicted_depth'], opset_version=17, dynamo=False,
                          dynamic_axes={'pixel_values': {2: 'h', 3: 'w'}, 'predicted_depth': {1: 'h', 2: 'w'}})
    os.replace(path + '.tmp', path)
    return path


def load(name, device='auto', dml=True):
    """(processor, model). dml=False: never the graphics card via DirectML (autotune's CPU timing)."""
    # offline from here on: nothing may reach the network
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation
    path = os.path.join(MODELS, name)
    if not os.path.isdir(path):
        sys.exit('model %s not found in %s; run: depthmap.py --download %s (online PC)' % (name, MODELS, name))
    proc = AutoImageProcessor.from_pretrained(path)
    model = AutoModelForDepthEstimation.from_pretrained(path).eval()
    dev = pick_device(device, dml)
    if dev == 'dml':
        if not os.path.isfile(os.path.join(path, 'onnx', 'model.onnx')):
            print('no graphics-card copy of %s yet (run tools\\gpu-setup.bat again); not on the graphics card' % name, flush=True)
            dev = pick_device(device, dml=False)
        else:
            try:
                model = DMLModel(path)
            except Exception as e:  # noqa: BLE001 - fall back rather than fail
                print('graphics card (DirectML) unavailable (%s); not using it' % e, flush=True)
                dev = pick_device(device, dml=False)
    if dev == 'ov-gpu':
        try:
            model = OVModel(model, os.path.join(path, 'openvino'), intel_gpu() or 'GPU')
        except Exception as e:  # noqa: BLE001 - fall back rather than fail
            print('OpenVINO GPU unavailable (%s); using the CPU' % e, flush=True)
            dev = 'cpu'
    elif dev == 'cuda':
        model = model.to('cuda')
    load.device = dev
    return proc, model


load.device = None


def predict(proc, model, img):
    """Relative depth as float32 HxW at the photo's size, larger = nearer."""
    import numpy as np, torch
    inputs = proc(images=img, return_tensors='pt')
    if load.device == 'cuda':
        inputs = {k: v.to('cuda') for k, v in inputs.items()}
    with torch.inference_mode():
        out = model(**inputs)
    d = out.predicted_depth.cpu()
    if d.dim() == 3:
        d = d.unsqueeze(1)
    d = torch.nn.functional.interpolate(d, size=(img.height, img.width), mode='bicubic', align_corners=False)
    d = d[0, 0].float().numpy()
    if 'DepthPro' in type(model).__name__:
        d = 1.0 / np.maximum(d, 1e-3)  # metric distance -> inverse depth, so near is large
    return d


def to_gray(d, blur=0.0):
    import numpy as np
    from PIL import Image, ImageFilter
    lo, hi = np.percentile(d, (0.5, 99.5))
    g = np.clip((d - lo) / max(hi - lo, 1e-6), 0, 1) * 255
    im = Image.fromarray(g.round().astype(np.uint8), 'L')
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur > 0 else im


def reference_for(photo):
    stem = os.path.splitext(photo)[0]
    refs = [r for r in glob.glob(glob.escape(stem) + '[_-]*depth.jpg') if os.path.basename(r) != os.path.basename(photo)]
    return refs[0] if refs else None


def score(ours, ref_path):
    """Pearson and rank correlation between our depth and a reference depth map, at 512 px."""
    import numpy as np
    from PIL import Image
    ref = Image.open(ref_path).convert('L')
    size = (512, max(1, round(512 * ref.height / ref.width)))
    a = np.asarray(ours.resize(size, Image.BILINEAR), np.float64).ravel()
    b = np.asarray(ref.resize(size, Image.BILINEAR), np.float64).ravel()
    pear = float(np.corrcoef(a, b)[0, 1])
    ra, rb = a.argsort().argsort(), b.argsort().argsort()
    spear = float(np.corrcoef(ra, rb)[0, 1])
    return pear, spear


def photos(inputs):
    for i in inputs:
        if os.path.isdir(i):
            for f in sorted(os.listdir(i)):
                full = os.path.join(i, f)
                low = f.lower()
                if low.endswith(PHOTO_EXT) and not any(t in low for t in ('_depth', '_rgbd', '_quilt')):
                    yield full
        else:
            yield i


def main():
    a = parse()
    if a.download:
        return download(a.download)
    if not a.inputs:
        sys.exit('no photos given (see --help)')
    import torch
    from PIL import Image, ImageOps
    torch.set_num_threads(a.threads)
    proc, model = load(a.model, a.device)
    print('depth model %s on %s' % (a.model, {'cpu': 'the CPU (%d threads)' % a.threads, 'ov-gpu': 'the Intel GPU (OpenVINO)',
                                              'cuda': 'the NVIDIA GPU (CUDA)', 'dml': 'the graphics card (DirectML)'}[load.device]), flush=True)
    scores = []
    for photo in photos(a.inputs):
        stem = os.path.splitext(os.path.basename(photo))[0]
        out_dir = a.out or os.path.dirname(photo)
        rgbd_path = os.path.join(out_dir, stem + '_rgbd.jpg')
        ref = reference_for(photo) if a.compare else None
        if a.compare and not ref:
            continue
        if not a.compare and os.path.exists(rgbd_path) and not a.force:
            print('skip (done)', photo)
            continue
        t = time.time()
        img = sources.upright(Image.open(photo)).convert('RGB')
        depth = to_gray(predict(proc, model, img), a.blur)
        if a.compare:
            pear, spear = score(depth, ref)
            scores.append((pear, spear))
            print('%-40s pearson %.3f  spearman %.3f  %.1fs' % (os.path.basename(photo), pear, spear, time.time() - t))
            continue
        os.makedirs(out_dir, exist_ok=True)
        depth.save(os.path.join(out_dir, stem + '_depth.jpg'), quality=a.quality)
        rgbd = Image.new('RGB', (img.width * 2, img.height))
        rgbd.paste(img, (0, 0))
        rgbd.paste(depth.convert('RGB'), (img.width, 0))
        rgbd.save(rgbd_path, quality=a.quality, subsampling=0)
        print('%s -> %s  %.1fs' % (photo, rgbd_path, time.time() - t))
    if scores:
        n = len(scores)
        print('%s: %d photos, mean pearson %.3f, mean spearman %.3f' % (
            a.model, n, sum(s[0] for s in scores) / n, sum(s[1] for s in scores) / n))


if __name__ == '__main__':
    main()
