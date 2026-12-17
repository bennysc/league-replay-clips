"""Monotone motion timing, independent of spatial path and replay speed.

Custom Bezier handles use normalized (time, progress) coordinates. Invert the
time coordinate before evaluating progress; substituting time as the Bezier
parameter produces the wrong curve for weighted handles.
"""
import math


PRESETS = ('smoothstep', 'smootherstep', 'linear', 'ease_in', 'ease_out', 'ease_in_out')
CHANNELS = ('translation', 'rotation', 'zoom')
_BEZIERS = {
    'ease_in': (.42, 0., 1., 1.),
    'ease_out': (0., 0., .58, 1.),
    'ease_in_out': (.42, 0., .58, 1.),
}


def validate_curve(curve):
    if isinstance(curve, str):
        if curve not in PRESETS:
            raise ValueError('Unknown motion curve: ' + curve)
        return
    if not isinstance(curve, dict) or set(curve) != {'kind', 'control_points'}:
        raise ValueError('Motion curve must be a named preset or {kind, control_points}')
    if curve['kind'] != 'cubic_bezier':
        raise ValueError('Custom motion curve kind must be cubic_bezier')
    points = curve['control_points']
    if not isinstance(points, (list, tuple)) or len(points) != 4:
        raise ValueError('cubic_bezier requires [x1, y1, x2, y2]')
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or not 0 <= v <= 1 for v in points):
        raise ValueError('Bezier time/progress controls must be finite numbers in [0, 1]; overshoot is unsupported')


def validate_move_curves(move):
    validate_curve(move.get('curve', 'smoothstep'))
    overrides = move.get('curves', {})
    if not isinstance(overrides, dict) or set(overrides) - set(CHANNELS):
        raise ValueError('Move curves may override only translation, rotation and zoom')
    for curve in overrides.values():
        validate_curve(curve)


def _coordinate(t, a, b):
    q = 1 - t
    return 3 * q * q * t * a + 3 * q * t * t * b + t * t * t


def _bezier(u, points):
    x1, y1, x2, y2 = points
    # All controls in the unit square give a monotone time/progress mapping,
    # including reversed handle Xs and the flat-derivative case x1=1,x2=0.
    lo, hi = 0., 1.
    for _ in range(48):
        t = (lo + hi) / 2
        x = _coordinate(t, x1, x2)
        if x == u:
            return _coordinate(t, y1, y2)
        if x < u:
            lo = t
        else:
            hi = t
    return _coordinate((lo + hi) / 2, y1, y2)


def evaluate_curve(curve, u):
    """Return bounded progress; fail explicitly for malformed or nonfinite input."""
    validate_curve(curve)
    if isinstance(u, bool) or not isinstance(u, (int, float)) or not math.isfinite(u):
        raise ValueError('Motion curve time must be finite')
    if u <= 0:
        return 0.
    if u >= 1:
        return 1.
    if curve == 'smoothstep':
        return u * u * (3 - 2 * u)
    if curve == 'smootherstep':
        return u * u * u * (u * (u * 6 - 15) + 10)
    if curve == 'linear':
        return u
    points = _BEZIERS[curve] if isinstance(curve, str) else curve['control_points']
    return max(0., min(1., _bezier(u, points)))


def move_progress(move, u):
    validate_move_curves(move)
    default = move.get('curve', 'smoothstep')
    overrides = move.get('curves', {})
    base = evaluate_curve(default, u)
    return {channel: evaluate_curve(overrides[channel], u) if channel in overrides else base
            for channel in CHANNELS}


def describe_move_curves(move):
    """Serializable resolved configuration for capture/compile provenance."""
    validate_move_curves(move)
    return {channel: move.get('curves', {}).get(channel, move.get('curve', 'smoothstep'))
            for channel in CHANNELS}
