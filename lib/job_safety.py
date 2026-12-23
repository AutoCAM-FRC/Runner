"""Deterministic input checks shared by the runner and its offline tests."""

import hashlib
import json
import math


class JobValidationError(ValueError):
    pass


def positive(value, label):
    if isinstance(value, bool):
        raise JobValidationError(f"{label} must be a positive number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise JobValidationError(f"{label} must be a positive number.")
    if not math.isfinite(number) or number <= 0:
        raise JobValidationError(f"{label} must be a positive finite number.")
    return number


def integer(value, label):
    number = positive(value, label)
    if not number.is_integer() or number > 10000:
        raise JobValidationError(f"{label} must be a whole number between 1 and 10000.")
    return int(number)


def assignments(payload):
    rows = payload.get("assignments")
    if not isinstance(rows, list) or not rows:
        raise JobValidationError("Assign at least one part before arranging.")
    result = []
    seen = set()
    for row in rows:
        pid = integer(row.get("part_id"), "Part ID")
        if pid in seen:
            raise JobValidationError("Duplicate part assignments are not supported.")
        seen.add(pid)
        result.append(
            {"part_id": pid, "quantity": integer(row.get("quantity"), "Quantity")}
        )
    if sum(r["quantity"] for r in result) > 1000:
        raise JobValidationError("A single plate is limited to 1000 part instances.")
    return sorted(result, key=lambda r: r["part_id"])


def stock(plate):
    category = plate.get("category") or {}
    result = {k: positive(plate.get(k), k) for k in ("length", "width", "true_depth")}
    result["thickness"] = positive(category.get("thickness"), "Nominal thickness")
    result["material"] = str(category.get("material") or "").strip()
    if not result["material"]:
        raise JobValidationError("The plate must have a material.")
    if result["true_depth"] + 1e-6 < result["thickness"]:
        raise JobValidationError(
            "Actual stock is thinner than the declared part thickness."
        )
    return result


def check_thickness(
    measured_inches, nominal_inches, actual_stock_inches, tolerance=0.002
):
    measured = positive(measured_inches, "Measured model thickness")
    nominal = positive(nominal_inches, "Nominal thickness")
    actual = positive(actual_stock_inches, "Actual stock thickness")
    if abs(measured - nominal) > tolerance:
        raise JobValidationError(
            f"Model thickness is {measured:.4f} in; category is {nominal:.4f} in (tolerance {tolerance:.4f} in)."
        )
    if actual + 1e-6 < measured:
        raise JobValidationError(
            f"Stock ({actual:.4f} in) is thinner than the model ({measured:.4f} in)."
        )
    if actual - measured > tolerance + 1e-6:
        raise JobValidationError(
            f"Stock ({actual:.4f} in) is thicker than the model ({measured:.4f} in) "
            f"by more than {tolerance:.4f} in. Automatic plate CAM has no facing operation. "
            "Use matching stock or face it to thickness with a reviewed manual setup."
        )
    return measured


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def pack_rectangles(rectangles, length, width, spacing=0.26, frame=0.5):
    """Conservative single-sheet nesting; no extension or silhouette assumptions.

    Free-rectangle partitioning preserves a cutter gap. Rotation is limited to 90
    degrees. A rejection can be conservative; an accepted layout never relies on
    parts fitting inside other parts or on overlapping bounding boxes.
    """
    length = positive(length, "Plate length")
    width = positive(width, "Plate width")
    spacing = positive(spacing, "Part spacing")
    frame = positive(frame, "Frame")
    if length <= 2 * frame or width <= 2 * frame:
        raise JobValidationError("Plate dimensions must exceed the two edge margins.")
    free = [(frame, frame, length - 2 * frame + spacing, width - 2 * frame + spacing)]
    placed, excess, oversized = [], [], []
    items = sorted(
        rectangles,
        key=lambda r: (
            -max(r["length"], r["width"]),
            -r["length"] * r["width"],
            r["index"],
        ),
    )
    for item in items:
        a = positive(item["length"], "Part length")
        b = positive(item["width"], "Part width")
        if not any(
            x <= length - 2 * frame + 1e-8 and y <= width - 2 * frame + 1e-8
            for x, y in ((a, b), (b, a))
        ):
            oversized.append(item["index"])
            continue
        candidates = []
        for i, (x, y, w, h) in enumerate(free):
            for rotated, (rw, rh) in enumerate(((a, b), (b, a))):
                if rw + spacing <= w + 1e-8 and rh + spacing <= h + 1e-8:
                    candidates.append(
                        (
                            min(w - rw - spacing, h - rh - spacing),
                            y,
                            x,
                            i,
                            rotated,
                            rw,
                            rh,
                        )
                    )
        if not candidates:
            excess.append(item["index"])
            continue
        _, _, _, i, rotated, rw, rh = min(candidates)
        x, y, w, h = free.pop(i)
        occupied_w, occupied_h = rw + spacing, rh + spacing
        if w > occupied_w + 1e-8:
            free.append((x + occupied_w, y, w - occupied_w, h))
        if h > occupied_h + 1e-8:
            free.append((x, y + occupied_h, occupied_w, h - occupied_h))
        placed.append(
            {
                "index": item["index"],
                "x": x,
                "y": y,
                "rotated": bool(rotated),
                "length": rw,
                "width": rh,
            }
        )
    return {
        "placed": sorted(placed, key=lambda p: p["index"]),
        "excess": excess,
        "oversized": oversized,
        "mode": "conservative-bounding-box",
    }


def _fmt_bounds(bounds):
    if not bounds:
        return "none"
    return "[" + ", ".join(f"{v:.4f}" for v in bounds) + "]"


def validate_cam_model_bounds(expected, actual, tolerance_cm=0.002):
    """Reject a stale CAM model before generating any toolpath (coordinates in cm)."""
    remaining = list(actual)
    for bounds in expected:
        for index, candidate in enumerate(remaining):
            if len(bounds) == len(candidate) == 6 and all(
                math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tolerance_cm
                for a, b in zip(bounds, candidate)
            ):
                remaining.pop(index)
                break
        else:
            nearest = min(
                remaining,
                key=lambda c: max((abs(a - b) for a, b in zip(bounds, c)), default=math.inf),
                default=None,
            )
            raise JobValidationError(
                "Fusion CAM model positions differ from the approved geometry. "
                "Arrange again; if this repeats, restart Fusion and use a manual setup. "
                f"(expected {_fmt_bounds(bounds)}, nearest {_fmt_bounds(nearest)} cm)"
            )
    if remaining or not expected:
        raise JobValidationError(
            "Fusion CAM model contains missing or extra parts. Arrange again."
        )


def part_kind(content):
    """Return "step" or "dxf" for a part upload, or raise for anything else."""
    head = content[:4096]
    if b"ISO-10303-21" in head:
        return "step"
    if head.startswith(b"AutoCAD Binary DXF"):
        raise JobValidationError("Binary DXF is not supported. Export the part as an ASCII DXF.")
    text = head.decode("latin-1").replace("\r", "")
    if text.lstrip().startswith("0\n") and "SECTION" in text:
        return "dxf"
    raise JobValidationError(
        "Part file is neither a STEP solid nor a DXF outline. Upload a .step/.stp or .dxf file."
    )


# A drill operation takes holes within this many inches of its own diameter.
DRILL_MATCH_IN = 0.003
_SAME_CM = 1e-4


def round_hole_diameter(edges):
    """Diameter in inches of a loop made only of circles/arcs sharing one
    centre and radius, else None. Each edge is (kind, (x, y) cm, radius cm)."""
    if not edges or any(kind not in ("circle", "arc") for kind, _, _ in edges):
        return None
    _, (cx, cy), radius = edges[0]
    for _, (x, y), r in edges[1:]:
        if abs(x - cx) > _SAME_CM or abs(y - cy) > _SAME_CM or abs(r - radius) > _SAME_CM:
            return None
    return 2 * radius / 2.54


# Inside corners: where the material wraps around the cutter, a cutter cuts
# no tighter than its own radius. Each loop is walked with the material on its
# left; there an arc that turns right is such a corner (radius = the arc's) and
# so is a sharp right turn between two edges (radius 0). Arcs turning left and
# left turns are outside corners any cutter reaches.
SHARP_TURN_RAD = math.radians(5)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-12 else None


def _reverse(edge):
    flipped = dict(edge, start=edge["end"], end=edge["start"], mid=edge.get("mid"))
    if "ccw" in edge:
        flipped["ccw"] = not edge["ccw"]
    return flipped


def _tangent(edge, at_start):
    """Direction of travel at an edge's start or end, or None if unknown."""
    point = edge["start"] if at_start else edge["end"]
    if edge["kind"] == "line":
        return _unit(_sub(edge["end"], edge["start"]))
    if edge["kind"] in ("arc", "circle"):
        rx, ry = _sub(point, edge["center"])
        return _unit((-ry, rx) if edge["ccw"] else (ry, -rx))
    return None


def _signed_area(edges):
    points = []
    for edge in edges:
        points.append(edge["start"])
        if edge.get("mid") is not None:
            points.append(edge["mid"])
    return 0.5 * sum(_cross(points[i], points[(i + 1) % len(points)]) for i in range(len(points)))


def inside_corner_points(edges, material_inside):
    """The corners in one loop that the material wraps around, with where
    they are: {r: radius in inches (0 for a sharp corner), at: the corner's
    deepest point into the material (x, y cm), toward: unit vector from there
    into the open side}. Arguments as for inside_corners."""
    if not edges:
        return []
    # Walk with the material on the left whichever way the loop was given.
    if (_signed_area(edges) > 0) != material_inside:
        edges = [_reverse(e) for e in reversed(edges)]
    corners = []
    for i, edge in enumerate(edges):
        if edge["kind"] == "arc" and not edge["ccw"]:
            toward = _unit(_sub(edge["center"], edge["mid"]))
            corners.append({"r": round(edge["radius"] / 2.54, 4), "at": edge["mid"], "toward": toward})
        following = edges[(i + 1) % len(edges)]
        out_dir, in_dir = _tangent(edge, False), _tangent(following, True)
        if out_dir is None or in_dir is None or len(edges) == 1:
            continue
        turn = math.atan2(_cross(out_dir, in_dir), out_dir[0] * in_dir[0] + out_dir[1] * in_dir[1])
        if turn < -SHARP_TURN_RAD:
            # The open side is on the right of both edges.
            right = (out_dir[1] + in_dir[1], -out_dir[0] - in_dir[0])
            corners.append({"r": 0.0, "at": edge["end"], "toward": _unit(right)})
    return corners


def inside_corners(edges, material_inside):
    """Radii in inches of the corners in one loop that the material wraps
    around: an arc's radius, or 0 for a sharp corner. `edges` are in loop order,
    each {kind: line|arc|circle|other, start, end, mid (x, y) cm} and for arcs
    {center (x, y) cm, radius cm, ccw as walked}. material_inside: True for a
    part's outline (material within), False for a hole or pocket opening."""
    return [c["r"] for c in inside_corner_points(edges, material_inside)]


# Machining choices the website saved for a part (payload.machining), as the
# CAM job applies them to its own copy of the part before CAM.
CHOICE_MATCH_IN = 0.0006  # sizes come rounded to 4 places
NOTCH_SLACK_IN = 0.001  # a dogbone or relief a hair over its cutter, so it is cut clean


def notch_circle(corner, radius_in):
    """The circle to cut at a corner so a cutter of radius_in reaches its
    deepest point: through that point, centred toward the open side.
    Returns (centre (x, y) cm, radius cm)."""
    r = radius_in * 2.54
    centre = (corner["at"][0] + corner["toward"][0] * r, corner["at"][1] + corner["toward"][1] * r)
    return centre, r + NOTCH_SLACK_IN * 2.54


def machining_plan(entries, drill_size):
    """What to change on one part, from the website's choices for it:
    {"holes": [(size in, "drill"|"skip", drill in or None)],
     "corners": [(where, size in, "keep"|"dogbone"|"relief", cutter radius in)]}.
    drill_size(tool) gives a chosen drill's diameter in inches from the job's
    tool libraries (None if it isn't in them). Anything else is refused, so a
    choice is never quietly dropped."""
    plan = {"holes": [], "corners": []}
    if entries is None:
        return plan
    if not isinstance(entries, list):
        raise JobValidationError("Machining choices are malformed. Queue this sheet again.")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("choice"), dict):
            raise JobValidationError("Machining choices are malformed. Queue this sheet again.")
        kind, choice = entry.get("kind"), entry["choice"]
        action = choice.get("do")
        size = entry.get("size")
        if not isinstance(size, (int, float)) or size < 0 or size > 100:
            raise JobValidationError("A machining choice has no usable size. Queue this sheet again.")
        diameter = None
        if action in ("drill", "relief"):
            diameter = drill_size(choice.get("tool") or {})
            if not diameter or diameter <= 0:
                raise JobValidationError(
                    "A drill chosen for a hole or corner isn't in this sheet's tool libraries. Choose again."
                )
        if kind == "hole" and action in ("drill", "skip"):
            plan["holes"].append((float(size), action, diameter))
        elif kind == "corner" and action in ("keep", "dogbone", "relief") and entry.get("where") in ("inside", "outline"):
            if action == "keep":
                continue
            if action == "dogbone":
                cutter = entry.get("cutter")
                if not isinstance(cutter, (int, float)) or cutter <= 0:
                    raise JobValidationError("A dogbone choice has no cutter size. Queue this sheet again.")
                radius = cutter / 2
            else:
                radius = diameter / 2
            plan["corners"].append((entry["where"], float(size), action, radius))
        else:
            raise JobValidationError(
                "This Runner can't apply one of the machining choices. Update the Runner."
            )
    return plan


def plan_matches(planned, measured):
    """Whether a planned size refers to a measured one (inches)."""
    return abs(planned - measured) <= CHOICE_MATCH_IN


def part_features(part_ids, geometry):
    """What each part has that a tool must fit, for the website to check
    against the sheet's tools: round hole diameters and inside corner radii
    (inches), keyed by part id. Copies of a part are alike; the first counts."""
    features = {}
    for part_id, measured in zip(part_ids, geometry):
        key = str(part_id)
        if key in features:
            continue
        found = measured.get("pocket_features") or {}
        features[key] = {
            "holes": sorted(round(d, 4) for d in found.get("holes", ())),
            "corners": sorted(
                (dict(c) for c in found.get("corners", ())),
                key=lambda c: (c["where"], c["r"]),
            ),
        }
    return features


def needs_pocket(features, drill_diameters):
    """Whether the pocket must cut something on this part. Drills run first and
    the pocket only rest-machines, so a part whose holes all match a selected
    drill leaves the pocket empty, and that is complete. Recesses, non-round
    cutouts and holes no drill takes must come out of the pocket."""
    if features.get("recessed") or features.get("cutouts"):
        return True
    return any(
        not any(abs(hole - drill) <= DRILL_MATCH_IN + 1e-6 for drill in drill_diameters)
        for hole in features.get("holes", ())
    )


# True-shape layouts. The website nests the parts' real outlines and sends
# where each part goes; the runner places them and checks the real outlines
# before anything is cut. Without a layout the bounding-box packer above runs.

TRUE_SHAPE_MODE = "true-shape"
MAX_LAYOUT_SPACING_IN = 2.0


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JobValidationError(f"{label} must be a number.")
    number = float(value)
    if not math.isfinite(number):
        raise JobValidationError(f"{label} must be a finite number.")
    return number


def layout_request(layout, count, length, width):
    """Check a layout the website proposed for `count` part instances.

    The layout is {"frame", "spacing", "placements": [{"index", "x", "y",
    "angle"}]} in inches and degrees. Instance `index` follows the job's
    assignments sorted by part ID, each repeated by its quantity: the order
    the parts are imported in. A placement takes the part as imported, with
    its lower-left bounding corner moved to the origin, turns it
    counter-clockwise by `angle` about the origin, then moves it by (x, y)
    from the sheet's lower-left corner. So (x, y) is where that corner (the
    pivot) ends up; after a turn it is no longer the lower-left corner.
    """
    if not isinstance(layout, dict):
        raise JobValidationError("The proposed layout is not readable. Nest the plate again.")
    spacing = positive(layout.get("spacing"), "Part spacing")
    frame = positive(layout.get("frame"), "Edge distance")
    if spacing > MAX_LAYOUT_SPACING_IN:
        raise JobValidationError(f"Part spacing must be at most {MAX_LAYOUT_SPACING_IN:g} in.")
    if length <= 2 * frame or width <= 2 * frame:
        raise JobValidationError("Plate dimensions must exceed the two edge margins.")
    rows = layout.get("placements")
    if not isinstance(rows, list) or len(rows) != count:
        raise JobValidationError(
            "The proposed layout does not place every part exactly once. Nest the plate again."
        )
    seen, placements = set(), []
    for row in rows:
        if not isinstance(row, dict):
            raise JobValidationError("The proposed layout is not readable. Nest the plate again.")
        index = row.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count or index in seen:
            raise JobValidationError(
                "The proposed layout does not place every part exactly once. Nest the plate again."
            )
        seen.add(index)
        placements.append(
            {
                "index": index,
                "x": _finite(row.get("x"), "Placement x"),
                "y": _finite(row.get("y"), "Placement y"),
                "angle": _finite(row.get("angle", 0), "Placement angle") % 360.0,
            }
        )
    return {
        "frame": frame,
        "spacing": spacing,
        "placements": sorted(placements, key=lambda p: p["index"]),
    }


def placement_affine(angle_degrees, x, y, low_x, low_y):
    """The 2D map of one placement: (c, s, tx, ty) with
    p' = (c*px - s*py + tx, s*px + c*py + ty). It moves the part's lower-left
    bounding corner `low` to the origin, turns it by `angle_degrees` about the
    origin, then moves it by (x, y)."""
    a = math.radians(angle_degrees)
    c, s = math.cos(a), math.sin(a)
    tx = x - (c * low_x - s * low_y)
    ty = y - (s * low_x + c * low_y)
    return c, s, tx, ty


def apply_affine(affine, points):
    c, s, tx, ty = affine
    return [(c * px - s * py + tx, s * px + c * py + ty) for px, py in points]


def _ring_bounds(ring):
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _segments(ring):
    return [(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, p):
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def _segments_cross(p, q, a, b):
    d1, d2 = _orient(a, b, p), _orient(a, b, q)
    d3, d4 = _orient(p, q, a), _orient(p, q, b)
    if ((d1 > 0) != (d2 > 0)) and d1 != 0 and d2 != 0 and ((d3 > 0) != (d4 > 0)) and d3 != 0 and d4 != 0:
        return True
    return (
        (d1 == 0 and _on_segment(a, b, p))
        or (d2 == 0 and _on_segment(a, b, q))
        or (d3 == 0 and _on_segment(p, q, a))
        or (d4 == 0 and _on_segment(p, q, b))
    )


def _point_segment_d2(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    ex, ey = a[0] + t * dx - p[0], a[1] + t * dy - p[1]
    return ex * ex + ey * ey


def segment_distance(p, q, a, b):
    """Shortest distance between segments pq and ab."""
    if _segments_cross(p, q, a, b):
        return 0.0
    return math.sqrt(min(
        _point_segment_d2(p, a, b), _point_segment_d2(q, a, b),
        _point_segment_d2(a, p, q), _point_segment_d2(b, p, q),
    ))


def point_in_ring(point, ring):
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in _segments(ring):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _near(segments, box, reach):
    x0, y0, x1, y1 = box
    return [
        (p, q) for p, q in segments
        if max(p[0], q[0]) >= x0 - reach and min(p[0], q[0]) <= x1 + reach
        and max(p[1], q[1]) >= y0 - reach and min(p[1], q[1]) <= y1 + reach
    ]


def ring_deviation(points, ring):
    """How far the farthest of `points` is from the closed outline `ring`."""
    segments = _segments(ring)
    return max(
        math.sqrt(min(_point_segment_d2(p, a, b) for a, b in segments)) for p in points
    )


def _sample(points, count):
    if len(points) <= count:
        return list(points)
    return [points[round(k * (len(points) - 1) / (count - 1))] for k in range(count)]


def same_outline(a, b, tolerance, samples=64):
    """Whether two traced outlines of one edge match within tolerance, checked
    on up to `samples` points of each (a misplaced part is off by far more)."""
    return (
        ring_deviation(_sample(a, samples), b) <= tolerance
        and ring_deviation(_sample(b, samples), a) <= tolerance
    )


def true_shape_conflicts(rings, spacing, tolerance=0.0):
    """Pairs of parts that are too close or nested, from their outer outlines.

    rings: one closed outline per part, in sheet inches, traced with chords
    that stay within `tolerance` of the true edge. A curve can bulge up to
    `tolerance` past its chords, so each pair needs a traced gap of at least
    spacing + 2 * tolerance. A part inside another part's outline (in one of
    its holes) is refused too: that hole is cleared by a pocket bounded by the
    outer outline, which would cut the nested part.

    Returns [(i, j, "gap" | "inside")] with i < j.
    """
    need = spacing + 2 * tolerance - 1e-9
    boxes = [_ring_bounds(r) for r in rings]
    segments = [_segments(r) for r in rings]
    conflicts = []
    for i in range(len(rings)):
        ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(rings)):
            bx0, by0, bx1, by1 = boxes[j]
            if bx0 > ax1 + need or ax0 > bx1 + need or by0 > ay1 + need or ay0 > by1 + need:
                continue
            near_a = _near(segments[i], boxes[j], need)
            near_b = _near(segments[j], boxes[i], need)
            if any(segment_distance(p, q, a, b) < need for p, q in near_a for a, b in near_b):
                conflicts.append((i, j, "gap"))
            elif point_in_ring(rings[i][0], rings[j]) or point_in_ring(rings[j][0], rings[i]):
                conflicts.append((i, j, "inside"))
    return conflicts
