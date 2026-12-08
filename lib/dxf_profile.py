"""Read a 2D DXF part outline into closed loops for plate CAM.

Pure Python on purpose: Fusion's bundled interpreter has no ezdxf, and the
same rules run in the offline tests. Coordinates come out in inches.

Supported input (what Onshape and the team's BOM uploader export):
- ASCII DXF, R12 through current versions
- LINE, ARC, CIRCLE, LWPOLYLINE (with bulges), POLYLINE/VERTEX, SPLINE, ELLIPSE
- Layer "POCKET_<depth>" holds pockets cut <depth> inches down from the top
- Bend lines, centre lines, dimensions, hatches, text and title blocks are ignored
"""

import math
import re

from .job_safety import JobValidationError

# Units from $INSUNITS; inches per drawing unit.
INSUNITS = {1: 1.0, 2: 12.0, 4: 1 / 25.4, 5: 1 / 2.54, 6: 1 / 0.0254}
MAX_PART_INCHES = 120.0
# Unitless drawings bigger than this are assumed to be millimetres.
UNITLESS_MM_THRESHOLD = 60.0
JOIN_TOLERANCE = 0.002  # inches; endpoints closer than this are joined
CURVE_SEGMENTS = 64  # samples per spline/ellipse
CHORD_TOLERANCE = 0.0005  # inches; max gap between a true arc and its facets
MAX_ARC_STEPS = 720
IGNORED_TYPES = {"TEXT", "MTEXT", "HATCH", "DIMENSION", "POINT", "INSERT", "LEADER",
                 "MLEADER", "SOLID", "VIEWPORT", "ATTDEF", "ATTRIB", "IMAGE", "WIPEOUT"}
IGNORED_LAYER = re.compile(r"BEND|CENTER|CENTRE|DIM|ANNOT|TEXT|TITLE|BORDER|HIDDEN|CONSTRUCTION|NOTE", re.I)
POCKET_LAYER = re.compile(r"^POCKET[_\- ]?(\d*\.?\d+)$", re.I)


class Loop:
    """A closed outline: a polygon in inches, plus its signed area."""

    def __init__(self, points, kind="polygon", circle=None):
        self.points = points
        self.kind = kind
        self.circle = circle  # (cx, cy, r) for exact circles
        self.area = signed_area(points)

    @property
    def size(self):
        return abs(self.area)

    def bounds(self):
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return min(xs), min(ys), max(xs), max(ys)


class Profile:
    def __init__(self, outer, holes, pockets, ignored, segments):
        self.outer = outer
        self.holes = holes
        self.pockets = pockets  # {depth_inches: [Loop]}
        self.ignored = ignored  # {reason: count}
        self.segments = segments  # drawable through-cut segments, inches

    def bounds(self):
        return self.outer.bounds()


def signed_area(points):
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))


def contains(loop, point):
    x, y = point
    inside = False
    pts = loop.points
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


# ── Reading ──────────────────────────────────────────────────────────────────

def group_pairs(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) < 2:
        raise JobValidationError("The DXF file is empty.")
    pairs = []
    for i in range(0, len(lines) - 1, 2):
        code = lines[i].strip()
        if not code.lstrip("-").isdigit():
            raise JobValidationError(
                "This is not an ASCII DXF. Export the part again as DXF (binary DXF is not supported)."
            )
        pairs.append((int(code), lines[i + 1].strip()))
    return pairs


def sections(pairs):
    result, name, start = {}, None, None
    for i, (code, value) in enumerate(pairs):
        if code == 0 and value == "SECTION" and i + 1 < len(pairs):
            name, start = pairs[i + 1][1], i + 2
        elif code == 0 and value == "ENDSEC" and name:
            result[name] = pairs[start:i]
            name = None
    return result


def header_scale(header):
    """Inches per drawing unit from the header, or None when it gives no units."""
    values = {}
    for i, (code, value) in enumerate(header):
        if code == 9 and i + 1 < len(header):
            values[value] = header[i + 1][1]
    insunits = int(float(values.get("$INSUNITS", "0") or 0))
    if insunits in INSUNITS:
        return INSUNITS[insunits]
    if "$MEASUREMENT" in values:
        return 1 / 25.4 if values["$MEASUREMENT"] == "1" else 1.0
    return None


def extent(paths):
    xs = [p[0] for _, pts, _ in paths for p in pts]
    ys = [p[1] for _, pts, _ in paths for p in pts]
    return max(max(xs) - min(xs), max(ys) - min(ys)) if xs else 0.0


def entities(section):
    items, current = [], None
    for code, value in section:
        if code == 0:
            current = {"type": value, "codes": []}
            items.append(current)
        elif current is not None:
            current["codes"].append((code, value))
    return items


def first(entity, code, default=None):
    for c, v in entity["codes"]:
        if c == code:
            return v
    return default


def floats(entity, code):
    return [float(v) for c, v in entity["codes"] if c == code]


def num(entity, code, default=0.0):
    value = first(entity, code)
    return float(value) if value is not None else default


# ── Geometry ─────────────────────────────────────────────────────────────────

def arc_steps(radius, sweep_radians, scale=1.0):
    """Facets needed so no chord strays more than CHORD_TOLERANCE from the arc."""
    r = abs(radius) * scale
    if r <= CHORD_TOLERANCE:
        return 4
    step = 2 * math.acos(1 - CHORD_TOLERANCE / r)
    return max(4, min(MAX_ARC_STEPS, int(math.ceil(abs(sweep_radians) / step))))


def arc_points(cx, cy, r, start_deg, end_deg, scale=1.0):
    sweep = (end_deg - start_deg) % 360 or 360
    steps = arc_steps(r, math.radians(sweep), scale)
    return [(cx + r * math.cos(math.radians(start_deg + sweep * i / steps)),
             cy + r * math.sin(math.radians(start_deg + sweep * i / steps))) for i in range(steps + 1)]


def bulge_points(p0, p1, bulge, scale=1.0):
    if abs(bulge) < 1e-9:
        return [p0, p1]
    angle = 4 * math.atan(bulge)
    chord = math.dist(p0, p1)
    r = chord / (2 * math.sin(angle / 2))
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    offset = r * math.cos(angle / 2)
    nx, ny = -(p1[1] - p0[1]) / chord, (p1[0] - p0[0]) / chord
    cx, cy = mx + nx * offset, my + ny * offset
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    steps = arc_steps(r, angle, scale)
    r = abs(r)
    return [(cx + r * math.cos(a0 + angle * i / steps), cy + r * math.sin(a0 + angle * i / steps))
            for i in range(steps + 1)]


def de_boor(degree, knots, ctrl, weights, t):
    k = max(degree, min(len(ctrl) - 1, next(
        (i - 1 for i in range(degree + 1, len(knots)) if t < knots[i]), len(ctrl) - 1)))
    d = [(ctrl[j][0] * weights[j], ctrl[j][1] * weights[j], weights[j]) for j in range(k - degree, k + 1)]
    for r in range(1, degree + 1):
        for j in range(degree, r - 1, -1):
            i = j + k - degree
            denom = knots[i + degree - r + 1] - knots[i]
            a = 0 if denom == 0 else (t - knots[i]) / denom
            d[j] = tuple((1 - a) * d[j - 1][n] + a * d[j][n] for n in range(3))
    x, y, w = d[degree]
    return x / w, y / w


def spline_points(entity):
    degree = int(num(entity, 71, 3))
    knots = floats(entity, 40)
    xs, ys = floats(entity, 10), floats(entity, 20)
    ctrl = list(zip(xs, ys))
    if not ctrl:
        fx, fy = floats(entity, 11), floats(entity, 21)
        if len(fx) < 2:
            raise JobValidationError("A spline in the DXF has no points.")
        return list(zip(fx, fy))
    weights = floats(entity, 41) or [1.0] * len(ctrl)
    if len(knots) != len(ctrl) + degree + 1 or len(weights) != len(ctrl):
        raise JobValidationError("A spline in the DXF is malformed. Re-export the part.")
    lo, hi = knots[degree], knots[len(ctrl)]
    steps = CURVE_SEGMENTS
    pts = [de_boor(degree, knots, ctrl, weights, lo + (hi - lo) * i / steps) for i in range(steps)]
    return pts + [ctrl[-1] if weights[-1] else pts[-1]]


def ellipse_points(entity):
    cx, cy = num(entity, 10), num(entity, 20)
    mx, my = num(entity, 11), num(entity, 21)
    ratio = num(entity, 40, 1.0)
    t0, t1 = num(entity, 41, 0.0), num(entity, 42, 2 * math.pi)
    sweep = (t1 - t0) % (2 * math.pi) or 2 * math.pi
    major = math.hypot(mx, my)
    rot = math.atan2(my, mx)
    pts = []
    for i in range(CURVE_SEGMENTS + 1):
        t = t0 + sweep * i / CURVE_SEGMENTS
        x, y = major * math.cos(t), major * ratio * math.sin(t)
        pts.append((cx + x * math.cos(rot) - y * math.sin(rot), cy + x * math.sin(rot) + y * math.cos(rot)))
    return pts


def polyline_points(vertices, closed, scale=1.0):
    pts = []
    for i, (x, y, bulge) in enumerate(vertices):
        if i + 1 < len(vertices) or closed:
            nxt = vertices[(i + 1) % len(vertices)]
            seg = bulge_points((x, y), (nxt[0], nxt[1]), bulge, scale)
            pts.extend(seg if not pts else seg[1:])
    return pts or [(v[0], v[1]) for v in vertices]


def lwpolyline_vertices(entity):
    vertices = []
    for code, value in entity["codes"]:
        if code == 10:
            vertices.append([float(value), 0.0, 0.0])
        elif code == 20 and vertices:
            vertices[-1][1] = float(value)
        elif code == 42 and vertices:
            vertices[-1][2] = float(value)
    return [tuple(v) for v in vertices]


def mirrored(entity, pts, circle):
    """Entities with extrusion (0,0,-1) store X mirrored (DXF object coordinates)."""
    if num(entity, 230, 1.0) >= 0:
        return pts, circle
    return [(-x, y) for x, y in pts], (-circle[0], circle[1], circle[2]) if circle else None


def to_paths(items, scale=1.0):
    """Return (layer, path, circle) tuples; paths are point lists in drawing units."""
    paths, ignored, i = [], {}, 0
    add = lambda entity, layer, pts, circle=None: paths.append((layer, *mirrored(entity, pts, circle)))
    while i < len(items):
        entity = items[i]
        kind, layer = entity["type"], first(entity, 8, "0")
        i += 1
        if kind == "POLYLINE":
            vertices = []
            while i < len(items) and items[i]["type"] == "VERTEX":
                v = items[i]
                vertices.append((num(v, 10), num(v, 20), num(v, 42)))
                i += 1
            if i < len(items) and items[i]["type"] == "SEQEND":
                i += 1
            closed = int(num(entity, 70, 0)) & 1
            add(entity, layer, polyline_points(vertices, closed, scale))
        elif kind == "LINE":
            paths.append((layer, [(num(entity, 10), num(entity, 20)), (num(entity, 11), num(entity, 21))], None))
        elif kind == "CIRCLE":
            cx, cy, r = num(entity, 10), num(entity, 20), num(entity, 40)
            add(entity, layer, arc_points(cx, cy, r, 0, 360, scale)[:-1], (cx, cy, r))
        elif kind == "ARC":
            add(entity, layer, arc_points(num(entity, 10), num(entity, 20), num(entity, 40),
                                          num(entity, 50), num(entity, 51), scale))
        elif kind == "LWPOLYLINE":
            closed = int(num(entity, 70, 0)) & 1
            add(entity, layer, polyline_points(lwpolyline_vertices(entity), closed, scale))
        elif kind == "SPLINE":
            paths.append((layer, spline_points(entity), None))
        elif kind == "ELLIPSE":
            paths.append((layer, ellipse_points(entity), None))
        elif kind in ("SEQEND", "VERTEX"):
            continue
        else:
            reason = kind if kind in IGNORED_TYPES else f"unsupported {kind}"
            ignored[reason] = ignored.get(reason, 0) + 1
    return paths, ignored


# ── Loops ────────────────────────────────────────────────────────────────────

def chain(paths, tol):
    """Join open paths end to end into closed loops."""
    loops, open_paths = [], []
    for pts in paths:
        if len(pts) > 2 and math.dist(pts[0], pts[-1]) <= tol:
            loops.append(pts[:-1])
        else:
            open_paths.append(list(pts))
    seen = set()
    unique = []
    for pts in open_paths:
        key = tuple(sorted([tuple(round(c / tol) for c in pts[0]), tuple(round(c / tol) for c in pts[-1])])) + (len(pts),)
        if key not in seen:
            seen.add(key)
            unique.append(pts)
    while unique:
        current = unique.pop()
        progress = True
        while progress and math.dist(current[0], current[-1]) > tol:
            progress = False
            for j, other in enumerate(unique):
                if math.dist(current[-1], other[0]) <= tol:
                    current += other[1:]
                elif math.dist(current[-1], other[-1]) <= tol:
                    current += other[-2::-1]
                elif math.dist(current[0], other[-1]) <= tol:
                    current = other + current[1:]
                elif math.dist(current[0], other[0]) <= tol:
                    current = other[::-1] + current[1:]
                else:
                    continue
                unique.pop(j)
                progress = True
                break
        if math.dist(current[0], current[-1]) > tol:
            x, y = current[-1]
            raise JobValidationError(
                f"The DXF outline is not closed near ({x:.3f}, {y:.3f}) in. Close the gap in CAD and export again."
            )
        loops.append(current[:-1])
    return loops


def dedupe(loops):
    result, seen = [], set()
    for loop in loops:
        key = (round(loop.size, 5), tuple(round(c, 3) for c in loop.bounds()))
        if key not in seen:
            seen.add(key)
            result.append(loop)
    return result


def build_loops(layer_paths, scale, tol):
    exact, rest = [], []
    for pts, circle in layer_paths:
        scaled = [(x * scale, y * scale) for x, y in pts]
        if circle:
            cx, cy, r = circle
            exact.append(Loop(scaled, "circle", (cx * scale, cy * scale, r * scale)))
        else:
            rest.append(scaled)
    return dedupe(exact + [Loop(p) for p in chain(rest, tol) if len(p) >= 3])


def classify(loops):
    if not loops:
        raise JobValidationError("The DXF has no closed outline to cut.")
    ordered = sorted(loops, key=lambda loop: loop.size, reverse=True)
    outer, holes = ordered[0], []
    for loop in ordered[1:]:
        if not contains(outer, loop.points[0]):
            raise JobValidationError(
                "The DXF contains more than one separate part. Export one part per DXF."
            )
        for hole in holes:
            if contains(hole, loop.points[0]):
                raise JobValidationError(
                    "The DXF has an island inside a cutout. Export that island as its own part."
                )
        holes.append(loop)
    return outer, holes


def parse(text, *, tol=JOIN_TOLERANCE):
    """Parse DXF text into a Profile in inches, or raise JobValidationError."""
    parts = sections(group_pairs(text))
    if "ENTITIES" not in parts:
        raise JobValidationError("The DXF has no ENTITIES section.")
    items = entities(parts["ENTITIES"])
    scale = header_scale(parts.get("HEADER", []))
    if scale is None:
        # No units in the file: a drawing too big to be inches is millimetres.
        scale = 1 / 25.4 if extent(to_paths(items)[0]) > UNITLESS_MM_THRESHOLD else 1.0
    paths, ignored = to_paths(items, scale)
    through, pocket_paths = [], {}
    for layer, pts, circle in paths:
        match = POCKET_LAYER.match(layer)
        if match:
            pocket_paths.setdefault(float(match.group(1)), []).append((pts, circle))
        elif IGNORED_LAYER.search(layer):
            ignored[f"layer {layer}"] = ignored.get(f"layer {layer}", 0) + 1
        else:
            through.append((pts, circle))
    outer, holes = classify(build_loops(through, scale, tol))
    low_x, low_y, high_x, high_y = outer.bounds()
    if max(high_x - low_x, high_y - low_y) > MAX_PART_INCHES:
        raise JobValidationError("The DXF part is over 10 ft across. Check the export units.")
    pockets = {}
    for depth, items in sorted(pocket_paths.items()):
        loops = build_loops(items, scale, tol)
        for loop in loops:
            if not contains(outer, loop.points[0]):
                raise JobValidationError(f"A {depth} in pocket lies outside the part outline.")
        pockets[depth] = loops
    shift = lambda loop: Loop([(x - low_x, y - low_y) for x, y in loop.points], loop.kind,
                              (loop.circle[0] - low_x, loop.circle[1] - low_y, loop.circle[2]) if loop.circle else None)
    return Profile(shift(outer), [shift(h) for h in holes],
                   {d: [shift(p) for p in loops] for d, loops in pockets.items()}, ignored, None)


def check_pockets(profile, thickness):
    for depth in profile.pockets:
        if depth >= thickness - 1e-6:
            raise JobValidationError(
                f"Pocket depth {depth} in is not less than the {thickness} in plate. Put through cuts on the profile layer."
            )
