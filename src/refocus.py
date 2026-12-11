"""Synthetic refocus: blur each pixel by its depth distance from the focus depth (a phone's
"portrait mode" look, with the sharp plane wherever Focus is set)."""

LEVELS = 6


def refocus(photo, depth, focus=0.5, amount=0.5):
    """photo: RGB, depth: L (near = white), same size. focus: the depth (0..1) kept sharp; amount 0..1:
    the blur radius at full depth distance, up to ~2% of the width. Returns RGB."""
    import numpy as np
    from PIL import Image, ImageFilter
    if amount <= 0:
        return photo
    rmax = amount * 0.02 * photo.width
    d = np.asarray(depth.convert('L'), np.float32) / 255.0
    t = np.clip(np.abs(d - focus) / 0.5, 0, 1) * (LEVELS - 1)    # 0 = sharp .. LEVELS-1 = most blur
    rgb = photo.convert('RGB')
    stack = [np.asarray(rgb, np.float32)]
    for k in range(1, LEVELS):
        stack.append(np.asarray(rgb.filter(ImageFilter.GaussianBlur(rmax * k / (LEVELS - 1) / 2)), np.float32))
    lo = np.floor(t).astype(np.int64)
    hi = np.minimum(lo + 1, LEVELS - 1)
    w = (t - lo)[..., None]
    out = np.zeros_like(stack[0])
    for k in range(LEVELS):                                     # blend the two levels around each pixel's t
        out += np.where((lo == k)[..., None], stack[k] * (1 - w), 0)
        out += np.where((hi == k)[..., None], stack[k] * w, 0)
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))
