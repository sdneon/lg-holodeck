# Writing an effect plug-in for Holodeck

An effect is **one Python file** in `src\effects\`. Holodeck finds it at start, and for a *loop* effect it
**adds the controls to the web page by itself**: you describe your settings, Holodeck draws the dropdown,
sliders and checkboxes in *Adjust → Effects (plug-ins)*, saves the values per photo and passes them to
your code. No HTML, no JavaScript.

> Plug-ins are ordinary Python code running with Holodeck's rights. Only add a file after reading it.
> Holodeck never downloads plug-ins.

## The kinds of effect

| kind | what it does | you write | cost | controls on the page |
|---|---|---|---|---|
| `loop` | a short loop of pictures, made once per photo and played instead of the still (on the Portrait: a looping video) | `frames(photo, depth, params, ctx)` | each frame is rendered (~3 s on a laptop CPU), then cached | **automatic** (this guide) |
| `live` | moves the finished picture on the screen many times a second (e.g. sway) | `live(params, ctx)` | none: nothing is re-rendered | Sway's are built in; automatic controls for other live effects are planned |
| `render` | changes the photo or its depth before the picture is made | `apply(photo, depth, params, ctx)` | once per photo | planned |

Most new ideas are **loop** effects: anything where the picture changes over time.

## A complete loop effect

Save this as `src\effects\pan.py`, restart Holodeck, and *Pan* appears in Adjust → *Loop effect*:

```python
"""Pan: the view drifts slowly sideways and back."""
EFFECT = {
    'name': 'pan',                 # unique, lower case: the key settings are saved under
    'label': 'Slow pan',           # shown in the Loop effect dropdown
    'kind': 'loop',
    'version': 1,                  # raise it when the same settings start giving different pictures
    'pingpong': True,              # you make the outward half; it plays out and back
    'help': 'the view drifts slowly sideways and back',   # shown under the dropdown
    'params': [
        {'key': 'amount', 'label': 'Distance', 'type': 'number', 'min': 1, 'max': 10, 'step': 0.5, 'default': 4.0, 'unit': '%'},
        {'key': 'seconds', 'label': 'One pan', 'type': 'number', 'min': 2, 'max': 10, 'step': 0.5, 'default': 5.0, 'unit': 's'},
        {'key': 'frames', 'label': 'Frames (one way)', 'type': 'number', 'min': 6, 'max': 24, 'step': 1, 'default': 10},
        {'key': 'right', 'label': 'Start on the right', 'type': 'bool', 'default': False},
    ],
}


def fps(params):
    """Playback speed: the whole out-and-back loop (2 * frames - 2 steps) takes `seconds`."""
    return max(1.0, (2 * params['frames'] - 2) / params['seconds'])


def frames(photo, depth, params, ctx):
    """photo: RGB, depth: L (white = near), both already cropped to the screen.
    Returns a list of (photo, depth) pairs: the frames of the outward half."""
    from PIL import Image
    w, h = photo.size
    n = int(params['frames'])
    shift = params['amount'] / 100.0 * w
    sign = -1 if params['right'] else 1
    big_p = photo.resize((int(w * 1.1), int(h * 1.1)), Image.LANCZOS)   # a little larger, so the crop never runs out
    big_d = depth.resize(big_p.size, Image.BILINEAR)
    x0, y0 = (big_p.width - w) // 2, (big_p.height - h) // 2
    out = []
    for k in range(n):
        dx = int(round(sign * shift * (k / max(1, n - 1) - 0.5)))
        box = (x0 + dx, y0, x0 + dx + w, y0 + h)
        out.append((big_p.crop(box), big_d.crop(box)))
    return out
```

Each frame you return goes through the same softening, refocus and 3D rendering as the still picture,
using the photo's own Adjust settings. The finished loop is cached and only made again when the photo's
settings or your effect's settings (or `version`) change.

## Settings become controls

Each entry in `params` becomes one control under the *Loop effect* dropdown. The values picked on the page are
checked against your limits and passed to your code as `params` (a dict by `key`).

| `type` | control on the page | fields | value you get |
|---|---|---|---|
| `number` | slider with the value shown | `min`, `max`, `step`, `default`, optional `unit` (shown after the value) | a float, or an int when `default` is an int |
| `bool` | checkbox | `default` | `True` / `False` |
| `choice` | dropdown | `choices` (a list of strings), `default` | one of the choices |

Every entry needs `key`, `label`, `type` and `default`. Values outside the limits are clamped, and missing
ones get the default, so your code can trust `params`.

Whoever uses your effect picks it, sets the controls and presses **Make loop**. The loop is made in the background;
the panel stays red until it is ready, and a 🔁 chip in the Live list shows progress.

## Optional functions

| function | when it's used |
|---|---|
| `fps(params)` | the playback speed in frames per second; without it, a `fps` param, or 10 |
| `available()` | return `(False, 'why')` when something your effect needs isn't installed; the page lists the effect as "(not installed)" with your reason |

## ctx: about the display

| key | meaning |
|---|---|
| `width`, `height` | the screen in pixels (Go 1440 × 2560, Portrait 1536 × 2048) |
| `device` | `'go'` or `'portrait'` |
| `px_per_cone` | pixels of sideways shift that turn the views by one whole viewing cone (~6) |
| `digest` | an id of the photo (loop effects), e.g. for your own cache |

## Tips

- **Keep the frame count low** (6–24). Rendering one frame takes ~3 s on a laptop CPU; with `'pingpong': True`
  10 frames give a smooth 18-step loop.
- **Return the depth too.** If your effect moves things, move the depth the same way, or the 3D won't match.
  If it doesn't move anything (colour, blur), return the depth unchanged.
- **Same size in, same size out**: return pictures the size of the ones you got.
- **Fail clearly**: raise an exception with a short sentence ("no face found in this photo"); it is shown
  on the page next to the effect.
- **Test without the page**: in a Python shell from the `src` folder,
  `import effects; m = effects.get('pan'); m.frames(photo, depth, effects.clean('pan', {}), {'width': 1536, 'height': 2048})`.
- A broken plug-in doesn't stop Holodeck: it is left out, with the error in the console window.

## live effects (for the curious)

`live(params, ctx)` returns `Live(offset, peak)` (from `effects`): `offset(t)` is the sideways shift in pixels
(fractions are blended smoothly) `t` seconds after the picture appeared, called ~30 times a second.
On a lenticular display a shift of `px_per_cone * f` turns every view by the fraction `f` of the viewing
cone; past about 0.3 each way the views jump. See `src\effects\sway.py`.
