"""Holodeck effects: one module per effect in this folder, found at start (see README.md here).

Each module has an EFFECT dict (name, label, kind, version, params) and the function(s) of its kind:
  live    live(params, ctx) -> Live or None     moves the finished frame on the window, nothing re-rendered
  render  apply(photo, depth, params, ctx)      changes the prepared (cropped, fitted) photo / depth before the
                                                frame is made: -> (photo, depth) or (photo, depth, note);
                                                made once per photo + settings and cached
  loop    frames(photo, depth, params, ctx)     a short loop of frames, made once per photo and cached
An effect may also have available() -> (True, '') or (False, why), e.g. when it needs a separate install.
"""
import importlib
import pkgutil
import sys

KINDS = ('live', 'render', 'loop')
_registry = None


class Live:
    """A live effect for one photo: offset(t) = sideways shift in pixels (float; sub-pixel shifts are
    blended) t seconds after the photo appeared; peak = the largest |offset| (for messages)."""

    def __init__(self, offset, peak):
        self.offset, self.peak = offset, float(peak)


def registry():
    """{name: module} of every effect that loads; a broken one is reported and skipped."""
    global _registry
    if _registry is None:
        _registry = {}
        for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
            if m.name.startswith('_'):
                continue
            try:
                mod = importlib.import_module('%s.%s' % (__name__, m.name))
                meta = mod.EFFECT
                if meta.get('kind') not in KINDS or not meta.get('name'):
                    raise ValueError('EFFECT needs a name and a kind in %s' % (KINDS,))
                if meta['kind'] == 'live' and not callable(getattr(mod, 'live', None)):
                    raise ValueError('a live effect needs live(params, ctx)')
                if meta['kind'] == 'loop' and not callable(getattr(mod, 'frames', None)):
                    raise ValueError('a loop effect needs frames(photo, depth, params, ctx)')
                if meta['kind'] == 'render' and not callable(getattr(mod, 'apply', None)):
                    raise ValueError('a render effect needs apply(photo, depth, params, ctx)')
            except Exception as e:  # noqa: BLE001 - one bad plugin must not stop the app
                print('effect %s not loaded: %s' % (m.name, e), file=sys.stderr)
                continue
            _registry[meta['name']] = mod
    return _registry


def get(name):
    return registry().get(name)


def defaults(name):
    """The effect's parameter defaults."""
    return {p['key']: p.get('default') for p in get(name).EFFECT.get('params', [])}


def clean(name, params):
    """params limited to the effect's own keys, types and ranges (missing ones: defaults)."""
    out = {}
    for p in get(name).EFFECT.get('params', []):
        v = (params or {}).get(p['key'], p.get('default'))
        try:
            if p['type'] == 'number':
                v = min(float(p.get('max', v)), max(float(p.get('min', v)), float(v)))
                v = int(round(v)) if type(p.get('default')) is int else round(v, 4)   # whole-number params stay whole
            elif p['type'] == 'bool':
                v = bool(v)
            elif p['type'] == 'choice' and v not in p['choices']:
                v = p.get('default')
        except (TypeError, ValueError):
            v = p.get('default')
        out[p['key']] = v
    return out


def available(name):
    """(ok, why): whether the effect can run here (an optional available() in its module)."""
    mod = get(name)
    if not mod:
        return False, 'no such effect'
    fn = getattr(mod, 'available', None)
    try:
        return fn() if fn else (True, '')
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def describe(kind=None):
    """For the page: every effect (of a kind) with its label, params and availability."""
    out = []
    for name, mod in registry().items():
        if kind and mod.EFFECT['kind'] != kind:
            continue
        ok, why = available(name)
        out.append({'name': name, 'label': mod.EFFECT.get('label', name), 'kind': mod.EFFECT['kind'],
                    'help': mod.EFFECT.get('help', ''), 'params': mod.EFFECT.get('params', []), 'ok': ok, 'why': why})
    return out
