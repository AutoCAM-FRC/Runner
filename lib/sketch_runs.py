"""Split a faceted DXF loop into straight edges and smooth runs.

The DXF reader facets every arc, ellipse and spline into short chords. Drawn
one line per chord, a curved outline becomes thousands of sketch lines, so the
solid gets thousands of side faces and every later step (validation, the
contour toolpath) walks all of them. A smooth run of chords is instead drawn
as one fitted spline through the very same points.
"""

import math

CORNER_DEGREES = 15.0  # a sharper turn than this between chords is a real corner
LONG_EDGE_IN = 0.25  # a chord this long is a straight edge, never part of a curve
MIN_RUN_CHORDS = 3  # shorter smooth runs stay as lines


def _turn_degrees(a, b, c):
    ux, uy = b[0] - a[0], b[1] - a[1]
    vx, vy = c[0] - b[0], c[1] - b[1]
    nu, nv = math.hypot(ux, uy), math.hypot(vx, vy)
    if nu == 0 or nv == 0:
        return 180.0
    cos = max(-1.0, min(1.0, (ux * vx + uy * vy) / (nu * nv)))
    return math.degrees(math.acos(cos))


def _is_long(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1]) >= LONG_EDGE_IN


def _breaks(points):
    """Vertices where a smooth run must end: corners and the ends of long edges."""
    n = len(points)
    out = []
    for i in range(n):
        prev, here, nxt = points[i - 1], points[i], points[(i + 1) % n]
        if (_turn_degrees(prev, here, nxt) > CORNER_DEGREES
                or _is_long(prev, here) or _is_long(here, nxt)):
            out.append(i)
    return out


def _pieces(points, start, chords):
    """`chords` chords from vertex `start` (wrapping), as lines or one spline."""
    n = len(points)
    span = [points[(start + k) % n] for k in range(chords + 1)]
    chords = len(span) - 1
    if chords >= MIN_RUN_CHORDS and not any(_is_long(a, b) for a, b in zip(span, span[1:])):
        return [("spline", span)]
    return [("line", [a, b]) for a, b in zip(span, span[1:])]


def runs(points):
    """Closed loop -> [("line", [a, b]) | ("spline", [p0, ..., pn]) | ("closed", pts)].

    Consecutive pieces share endpoints, and the last ends where the first starts.
    Every input point lies on the result, so the shape is unchanged at each point.
    """
    n = len(points)
    if n < 3:
        raise ValueError("a loop needs at least three points")
    breaks = _breaks(points)
    if not breaks:
        return [("closed", list(points))]
    result = []
    for k, start in enumerate(breaks):
        chords = (breaks[(k + 1) % len(breaks)] - start) % n or n  # one break: all the way round
        result.extend(_pieces(points, start, chords))
    return result
