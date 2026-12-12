"""Breathing zoom: the camera drifts slowly toward the scene and back, like slow breathing.

Not a flat zoom: each pixel moves away from the centre by an amount that grows with its depth, so near
things grow more than far ones (a gentle dolly with parallax). The loop goes out and back, so only the
outward half is rendered.
"""
import math

EFFECT = {
    'name': 'breathe', 'label': 'Breathing zoom', 'kind': 'loop', 'version': 1, 'pingpong': True,
    'help': 'the scene slowly comes closer and goes back, near things more than far ones',
    'params': [
        {'key': 'amount', 'label': 'Zoom', 'type': 'number', 'min': 1, 'max': 8, 'step': 0.5, 'default': 3.0, 'unit': '%'},
        {'key': 'seconds', 'label': 'One breath', 'type': 'number', 'min': 2, 'max': 10, 'step': 0.5, 'default': 4.0, 'unit': 's'},
        {'key': 'frames', 'label': 'Frames (one way)', 'type': 'number', 'min': 6, 'max': 24, 'step': 1, 'default': 12},
    ],
}


def fps(params):
    """Playback rate: the out-and-back loop (2 * frames - 2 steps) lasts one breath."""
    return max(1.0, (2 * params['frames'] - 2) / params['seconds'])


def frames(photo, depth, params, ctx):
    """photo (RGB) and depth (L, white = near) at the screen's size -> [(photo, depth)] for the outward half."""
    import numpy as np
    from PIL import Image
    rgb = np.asarray(photo.convert('RGB'), np.float32)
    d = np.asarray(depth.convert('L').resize(photo.size, Image.BILINEAR), np.float32) / 255.0
    h, w = d.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    rgbd = np.concatenate([rgb, d[..., None] * 255.0], axis=2)          # sampled together
    n = int(params['frames'])
    zs = [params['amount'] / 100.0 * (0.5 - 0.5 * math.cos(math.pi * k / max(1, n - 1))) for k in range(n)]  # eased 0 -> amount
    try:
        return _frames_torch(rgbd, d, zs)
    except ImportError:
        pass
    out = []
    for k in range(n):
        z = params['amount'] / 100.0 * (0.5 - 0.5 * math.cos(math.pi * k / max(1, n - 1)))   # eased 0 -> amount
        s = 1.0 + z * (0.3 + 0.7 * d)             # near (1) grows the most, far (0) a little
        o = _sample(rgbd, cx + (xs - cx) / s, cy + (ys - cy) / s).astype(np.uint8)
        out.append((Image.fromarray(o[..., :3]), Image.fromarray(o[..., 3])))
    return out


def _frames_torch(rgbd, d, zs):
    """The same warp as the numpy loop, all in torch (~10x faster on the CPU)."""
    import numpy as np
    import torch
    import torch.nn.functional as F
    from PIL import Image
    h, w = d.shape
    with torch.no_grad():
        t = torch.from_numpy(np.ascontiguousarray(rgbd.transpose(2, 0, 1)))[None]
        dd = torch.from_numpy(d)
        gy, gx = torch.meshgrid(torch.linspace(-1, 1, h), torch.linspace(-1, 1, w), indexing='ij')   # align_corners grid
        out = []
        for z in zs:
            s = 1.0 + z * (0.3 + 0.7 * dd)
            o = F.grid_sample(t, torch.stack([gx / s, gy / s], -1)[None], mode='bilinear', padding_mode='border', align_corners=True)
            o = (o[0] + 0.5).clamp(0, 255).to(torch.uint8).permute(1, 2, 0).numpy()
            out.append((Image.fromarray(np.ascontiguousarray(o[..., :3])), Image.fromarray(np.ascontiguousarray(o[..., 3]))))
    return out


def _sample(img, sx, sy):
    """Bilinear sample of img (H, W, C float) at (sx, sy), clamped at the edges (torch if present: ~20x faster)."""
    import numpy as np
    h, w = img.shape[:2]
    try:
        import torch
        import torch.nn.functional as F
        grid = torch.from_numpy(np.stack([sx / (w - 1) * 2 - 1, sy / (h - 1) * 2 - 1], -1)[None].astype(np.float32))
        t = torch.from_numpy(np.ascontiguousarray(img.transpose(2, 0, 1))[None])
        with torch.no_grad():
            o = F.grid_sample(t, grid, mode='bilinear', padding_mode='border', align_corners=True)
        return np.clip(o[0].numpy().transpose(1, 2, 0) + 0.5, 0, 255)
    except ImportError:
        pass
    sx = np.clip(sx, 0, w - 1); sy = np.clip(sy, 0, h - 1)
    x0 = np.floor(sx).astype(np.int32); y0 = np.floor(sy).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1); y1 = np.minimum(y0 + 1, h - 1)
    fx = (sx - x0)[..., None]; fy = (sy - y0)[..., None]
    top = img[y0, x0] * (1 - fx) + img[y0, x1] * fx
    bot = img[y1, x0] * (1 - fx) + img[y1, x1] * fx
    return np.clip(top * (1 - fy) + bot * fy + 0.5, 0, 255)
