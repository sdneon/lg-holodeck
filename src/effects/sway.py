"""Sway: the scene swings slowly left and right, as if you moved your head.

On a lenticular display, shifting the finished frame sideways by one pixel turns every view by
pitch/width of the view cone, so a small sine shift looks like a slow rotation. Nothing is re-rendered.
More than 0.3 of the cone each way crosses the cone's edge for each eye: the views jump.
"""
import math

from effects import Live

LEVELS = {'off': 0.0, 'subtle': 0.1, 'gentle': 0.2, 'strong': 0.3}   # fraction of the view cone each way

EFFECT = {
    'name': 'sway', 'label': 'Sway', 'kind': 'live', 'version': 1,
    'params': [
        {'key': 'level', 'label': 'Sway', 'type': 'choice', 'choices': list(LEVELS), 'default': 'off'},
        {'key': 'period', 'label': 'One swing', 'type': 'number', 'min': 2, 'max': 30, 'default': 5, 'unit': 's'},
    ],
}


def live(params, ctx):
    """ctx['px_per_cone']: pixels of shift that turn the views by one whole view cone."""
    amp = LEVELS.get(params.get('level'), 0.0) * ctx['px_per_cone']
    if not amp:
        return None
    period = max(1.0, float(params.get('period') or 5))
    return Live(lambda t: amp * math.sin(2 * math.pi * t / period), amp)
