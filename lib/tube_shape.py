"""Which faces of a straight rectangular tube are walls, cut-outs and slopes.

Pure geometry in cm, tube along Y, so it runs without Fusion. A tube's wall may
end in a shape (a taper, a radius, a step). Seen from the side that shape is a
plain 2D outline, which a contour in that wall's own setup cuts exactly. In the
wall the shape shortens, the same faces are slopes facing up at the cutter.
"""

import math

from .job_safety import JobValidationError

TOL = 1e-4
CROSS = (0, 2)  # the cross-section's axes

ANGLED = "Angled tube walls/end cuts need a custom setup."
SPLIT = (
    "Expected four distinct inside/outside wall planes per tube axis. "
    "Split walls and complex cutouts need manual CAM."
)
UNDERCUT = "A tube end is undercut: no side of the tube can reach it with a straight cutter. Use manual CAM."


def pick_walls(planes):
    """The outer and inner plane of each wall. `planes`: {id, axis, sign (which
    way the material's outside faces), at (position), area} for planes square to
    a cross-section axis. Returns {(axis, side): (outer plane, thickness)} and
    the ids of the planes that are not walls."""
    walls, used = {}, set()
    for axis in CROSS:
        rows = [p for p in planes if p["axis"] == axis]
        if len(rows) < 4:
            raise JobValidationError(SPLIT)
        thickness = {}
        for side in (-1, 1):
            facing_out = [p for p in rows if p["sign"] == side]
            facing_in = [p for p in rows if p["sign"] == -side]
            if not facing_out or not facing_in:
                raise JobValidationError(SPLIT)
            end = max(side * p["at"] for p in facing_out)
            outer = [p for p in facing_out if side * p["at"] > end - TOL]
            # The far wall's outer plane faces this way too, but outward.
            opposite = max(-side * p["at"] for p in facing_in)
            candidates = [p for p in facing_in if -side * p["at"] < opposite - TOL]
            if not candidates:
                raise JobValidationError(SPLIT)
            inner = max(candidates, key=lambda p: p["area"])
            level = [p for p in candidates if abs(p["at"] - inner["at"]) < TOL]
            if len(outer) != 1 or len(level) != 1:
                raise JobValidationError(SPLIT)
            thickness[side] = side * (outer[0]["at"] - inner["at"])
            if thickness[side] <= TOL:
                raise JobValidationError(SPLIT)
            walls[(axis, side)] = (outer[0], thickness[side])
            used.update((outer[0]["id"], inner["id"]))
        if abs(thickness[1] - thickness[-1]) > 0.00508:
            raise JobValidationError(
                "Tube opposing wall thicknesses differ by more than 0.002 in."
            )
        cavity = walls[(axis, 1)][0]["at"] - walls[(axis, -1)][0]["at"] - sum(thickness.values())
        if cavity <= 2 * max(thickness.values()):
            raise JobValidationError(
                "Tube cavity is too small for automatic wall breakthrough."
            )
    return walls, [p["id"] for p in planes if p["id"] not in used]


def sort_cuts(faces, walls):
    """Where each shaped face is cut from. `faces`: {id, normals (unit, a
    sample across the face), low, high (box corners)}. A face standing straight
    up in a wall is part of that wall's outline; one that leans is a slope, cut
    from above if it faces up everywhere. Returns ({wall: [ids standing]},
    {wall: [ids sloped]})."""
    standing = {key: [] for key in walls}
    sloped = {key: [] for key in walls}
    for face in faces:
        if any(abs(n[0]) > TOL and abs(n[2]) > TOL for n in face["normals"]):
            raise JobValidationError(ANGLED)  # swept along neither cross axis
        placed = False
        for (axis, side), (outer, thickness) in walls.items():
            edges = sorted((outer["at"], outer["at"] - side * thickness))
            if face["high"][axis] <= edges[0] + TOL or face["low"][axis] >= edges[1] - TOL:
                continue
            placed = True
            lean = [side * n[axis] for n in face["normals"]]
            if all(abs(v) < TOL for v in lean):
                standing[(axis, side)].append(face["id"])
            elif min(lean) < -TOL:
                raise JobValidationError(UNDERCUT)
            elif all(abs(n[1]) < TOL for n in face["normals"]):
                # Flat across the wall: a recess, not an end.
                raise JobValidationError(SPLIT)
            else:
                sloped[(axis, side)].append(face["id"])
        if not placed:
            raise JobValidationError(ANGLED)
    return standing, sloped


def outline_ends(edges):
    """The two ends of a wall's outline. `edges`: the outer loop in order,
    {kind, start, end (along the tube, across it)}. The long sides are the lines
    along the tube at the wall's full width; each run of edges between them is
    an end. Returns the runs as lists of indexes into `edges`."""
    across = [v for e in edges for v in (e["start"][1], e["end"][1])]
    limits = (min(across), max(across))

    def is_side(edge):
        return (
            edge["kind"] == "line"
            and abs(edge["start"][1] - edge["end"][1]) < TOL
            and any(abs(edge["start"][1] - limit) < TOL for limit in limits)
        )

    first = next((i for i, e in enumerate(edges) if is_side(e)), None)
    if first is None:
        raise JobValidationError(SPLIT)
    runs = [[]]
    for step in range(1, len(edges) + 1):
        i = (first + step) % len(edges)
        if is_side(edges[i]):
            runs.append([])
        else:
            runs[-1].append(i)
    runs = [r for r in runs if r]
    if len(runs) != 2:
        raise JobValidationError(SPLIT)
    return runs


def is_square_end(edges, run):
    """Whether an end is one straight cut across the wall."""
    return len(run) == 1 and edges[run[0]]["kind"] == "line" and (
        abs(edges[run[0]]["start"][0] - edges[run[0]]["end"][0]) < TOL
    )


def walk_area(edges):
    """Positive when the loop is walked counterclockwise (material on the left)."""
    points = []
    for edge in edges:
        points += [edge["start"], edge["mid"]]
    return 0.5 * sum(
        a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1])
    )


def reach_at_depth(samples, depth):
    """How far along the tube a slope reaches at a depth below the wall's top.
    `samples`: (depth, distance from the tube's middle) across its faces."""
    best = {}
    for d, y in samples:
        key = round(d, 5)
        best[key] = max(best.get(key, -math.inf), y)
    rows = sorted(best.items())
    if not rows:
        raise JobValidationError(ANGLED)
    if depth >= rows[-1][0]:
        return max(y for _, y in rows)
    reach = max((y for d, y in rows if d <= depth), default=rows[0][1])
    for (d0, y0), (d1, y1) in zip(rows, rows[1:]):
        if d0 <= depth <= d1 and d1 > d0:
            reach = max(reach, y0 + (y1 - y0) * (depth - d0) / (d1 - d0))
    return reach
