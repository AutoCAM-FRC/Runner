"""Explicitly supported geometry: one solid, flat base, vertical walls/top pockets."""

import math
import adsk.core
import adsk.fusion
from ..lib.job_safety import (
    JobValidationError,
    check_thickness,
    inside_corner_points,
    inside_corners,
    notch_circle,
    plan_matches,
    round_hole_diameter,
    true_shape_conflicts,
)


def body_for(occurrence):
    if occurrence.bRepBodies.count != 1 or occurrence.childOccurrences.count:
        raise JobValidationError(
            "Each plate part must contain exactly one solid body, without nested assemblies. Export bodies separately."
        )
    body = occurrence.bRepBodies.item(0)
    if not body.isSolid or body.volume <= 1e-8:
        raise JobValidationError(
            "Plate parts must be closed solid bodies, not surfaces or meshes."
        )
    return body


def bounds(body):
    box = body.boundingBox
    return box.minPoint, box.maxPoint


def face_normal(face):
    ok, normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
    if not ok:
        raise JobValidationError(
            "Cannot determine a face normal. Repair the model before CAM."
        )
    normal.normalize()
    return normal


def orient(occurrence):
    body = body_for(occurrence)
    candidates = [
        f
        for f in body.faces
        if f.geometry is not None
        and f.geometry.objectType == adsk.core.Plane.classType()
    ]
    if not candidates:
        raise JobValidationError(
            "No planar base found. Spheres and freeform parts are not supported by plate CAM."
        )
    # A pocketed plate normally has its largest planar face on the flat bottom.
    face = max(candidates, key=lambda f: (round(f.area, 6), -face_normal(f).z))
    normal = face_normal(face)
    target = adsk.core.Vector3D.create(0, 0, -1)
    angle = normal.angleTo(target)
    if angle > 1e-8:
        axis = normal.crossProduct(target)
        if axis.length < 1e-8:
            axis = adsk.core.Vector3D.create(1, 0, 0)
        axis.normalize()
        rotation = adsk.core.Matrix3D.create()
        rotation.setToRotation(angle, axis, body.physicalProperties.centerOfMass)
        transform = occurrence.transform2
        transform.transformBy(rotation)
        occurrence.transform2 = transform
    low, _ = bounds(body_for(occurrence))
    transform = occurrence.transform2
    delta = transform.translation
    delta.z -= low.z
    transform.translation = delta
    occurrence.transform2 = transform



WALL_SAMPLES = 6  # per parameter direction
WALL_NORMAL_Z = 1e-4  # a vertical wall's normal has no Z component


def is_vertical_wall(face):
    """A curved side wall swept straight up from a 2D outline (a DXF spline or
    an irregular profile): every normal on it is horizontal, so a 2.5D contour
    or pocket cuts it exactly. Tapers, fillets and freeform faces fail."""
    evaluator = face.evaluator
    extent = evaluator.parametricRange()
    low, high = extent.minPoint, extent.maxPoint
    params = []
    for i in range(WALL_SAMPLES):
        for j in range(WALL_SAMPLES):
            u = low.x + (high.x - low.x) * (i + 0.5) / WALL_SAMPLES
            v = low.y + (high.y - low.y) * (j + 0.5) / WALL_SAMPLES
            params.append(adsk.core.Point2D.create(u, v))
    ok, normals = evaluator.getNormalsAtParameters(params)
    return bool(ok) and all(abs(n.z) < WALL_NORMAL_Z for n in normals)

def outer_outline_edges(occurrence):
    """Edges of the part's outer outline, from the outer loop of its flat base."""
    loop = outer_outline_loop(occurrence)
    return [loop.edges.item(i) for i in range(loop.edges.count)]


def outer_outline_loop(occurrence):
    """The outer loop of the part's flat base."""
    body = body_for(occurrence)
    low, _ = bounds(body)
    tol = 0.0005 * 2.54
    base = None
    for face in body.faces:
        if face.geometry.objectType != adsk.core.Plane.classType():
            continue
        if face_normal(face).z > -0.99999 or abs(face.pointOnFace.z - low.z) > tol:
            continue
        if base is None or face.area > base.area:
            base = face
    if base is None:
        raise JobValidationError("The model needs a flat bottom for a single plate setup.")
    for loop in base.loops:
        if loop.isOuter:
            return loop
    raise JobValidationError("Cannot find the outer outline of a plate part.")


def _edge_shape(edge):
    geometry = edge.geometry
    kind = {
        adsk.core.Circle3D.classType(): "circle",
        adsk.core.Arc3D.classType(): "arc",
    }.get(geometry.objectType)
    if kind is None:
        return ("other", None, None)
    return (kind, (geometry.center.x, geometry.center.y), geometry.radius)


def _edge_kind(geometry):
    return {
        adsk.core.Line3D.classType(): "line",
        adsk.core.Arc3D.classType(): "arc",
        adsk.core.Circle3D.classType(): "circle",
    }.get(geometry.objectType, "other")


def _coedge_points(coedge):
    """Start, middle and end of one edge of a loop, as the loop walks it."""
    evaluator = coedge.edge.evaluator
    _, low, high = evaluator.getParameterExtents()
    points = [evaluator.getPointAtParameter(t)[1] for t in (low, (low + high) / 2, high)]
    return points[::-1] if coedge.isOpposedToEdge else points


def _coedge_shape(coedge):
    """One edge of a loop as walked by the loop, for inside_corners: its kind,
    end points and midpoint (x, y cm), and for arcs centre, radius and turn."""
    edge = coedge.edge
    start, mid, end = ((p.x, p.y) for p in _coedge_points(coedge))
    shape = {"kind": _edge_kind(edge.geometry), "start": start, "end": end, "mid": mid}
    if shape["kind"] in ("arc", "circle"):
        geometry = edge.geometry
        shape["center"] = (geometry.center.x, geometry.center.y)
        shape["radius"] = geometry.radius
        if shape["kind"] == "arc":
            # Three points along an arc, in the order walked, turn its way.
            shape["ccw"] = (mid[0] - start[0]) * (end[1] - mid[1]) - (mid[1] - start[1]) * (end[0] - mid[0]) > 0
        else:
            shape["ccw"] = True
    return shape


def _loop_corners(loop, material_inside, where, features):
    # Only a report for the website: a loop it can't read is left out rather
    # than failing the layout check.
    try:
        edges = [_coedge_shape(loop.coEdges.item(i)) for i in range(loop.coEdges.count)]
        radii = inside_corners(edges, material_inside)
    except Exception as error:
        adsk.core.Application.get().log(f"Inside corners not read: {error}")
        features["corners_unread"] = True
        return
    for radius in radii:
        features["corners"].append({"r": radius, "where": where})


def _top_face_openings(face, features, top):
    """Sort the inner loops of a top face into round holes and other cutouts.
    On the part's top face, also note the inside corners of its outline and
    of every opening, which a cutter cuts no tighter than its radius."""
    for loop in face.loops:
        if loop.isOuter:
            if top:
                _loop_corners(loop, True, "outline", features)
            continue
        diameter = round_hole_diameter([_edge_shape(e) for e in loop.edges])
        if diameter is None:
            features["cutouts"] += 1
            if top:
                _loop_corners(loop, False, "inside", features)
        else:
            features["holes"].append(diameter)


def _wall_bottom(loop, face):
    """How deep an opening goes: the lowest point of the walls around a loop."""
    low = None
    for edge in loop.edges:
        for wall in edge.faces:
            if wall != face:
                z = wall.boundingBox.minPoint.z
                low = z if low is None else min(low, z)
    return low


def opening_sites(occurrence):
    """Where the part's round holes and inside corners are, read as validate
    reads them for the website: {"holes": [{d (in), centre (x, y), top, bottom}],
    "corners": [{r (in), where, at, toward, top, bottom}]}, in cm, assembly space."""
    body = body_for(occurrence)
    low, high = bounds(body)
    tol = 0.0005 * 2.54
    sites = {"holes": [], "corners": []}

    def corners(loop, material_inside, where, top, bottom):
        edges = [_coedge_shape(loop.coEdges.item(i)) for i in range(loop.coEdges.count)]
        for corner in inside_corner_points(edges, material_inside):
            sites["corners"].append(dict(corner, where=where, top=top, bottom=bottom))

    for face in body.faces:
        if face.geometry is None or face.geometry.objectType != adsk.core.Plane.classType():
            continue
        n = face_normal(face)
        if n.z < 0.99999:
            continue
        z = face.pointOnFace.z
        top = z >= high.z - tol
        for loop in face.loops:
            if loop.isOuter:
                if top:
                    corners(loop, True, "outline", z, low.z)
                continue
            shapes = [_edge_shape(e) for e in loop.edges]
            diameter = round_hole_diameter(shapes)
            bottom = _wall_bottom(loop, face)
            if bottom is None:
                continue
            if diameter is None:
                if top:
                    corners(loop, False, "inside", z, bottom)
            else:
                sites["holes"].append({"d": diameter, "centre": shapes[0][1], "top": z, "bottom": bottom})
    return sites, low.z


def apply_machining(occurrence, plan, label="Part"):
    """Change this copy of a part as its machining choices say, before CAM:
    a hole drilled with another drill is remade at that drill's size, so the
    drill takes it; a skipped hole is filled (drilled by hand later); a dogbone
    or relief hole is cut through each chosen corner. Returns the relief
    holes cut, [{centre (x, y) cm, radius cm, drill in}], or None if it
    changed nothing."""
    if not plan["holes"] and not plan["corners"]:
        return None
    proxy = body_for(occurrence)
    native = proxy.nativeObject or proxy
    sites, base = opening_sites(occurrence)
    to_part = occurrence.transform2.copy()
    to_part.invert()
    manager = adsk.fusion.TemporaryBRepManager.get()
    body = manager.copy(native)
    over = 0.001 * 2.54  # past a face that opens to air, so nothing is left there

    def cylinder(centre, radius, bottom, top):
        a = adsk.core.Point3D.create(centre[0], centre[1], bottom)
        b = adsk.core.Point3D.create(centre[0], centre[1], top)
        a.transformBy(to_part)
        b.transformBy(to_part)
        return manager.createCylinderOrCone(a, radius, b, radius)

    def combine(tool, kind):
        if not manager.booleanOperation(body, tool, kind):
            raise JobValidationError(f"{label}: couldn't apply a machining choice to the model.")

    union = adsk.fusion.BooleanTypes.UnionBooleanType
    cut = adsk.fusion.BooleanTypes.DifferenceBooleanType
    for size, action, drill in plan["holes"]:
        holes = [h for h in sites["holes"] if plan_matches(size, h["d"])]
        if not holes:
            raise JobValidationError(
                f"{label}: no {size:.3f} in hole was found to apply its choice to. Send the sheet again."
            )
        for hole in holes:
            through = hole["bottom"] <= base + 1e-4
            # Fill the hole a hair wider than it was, then drill it again.
            combine(cylinder(hole["centre"], hole["d"] * 2.54 / 2 + over / 4, hole["bottom"], hole["top"]), union)
            if action == "drill":
                combine(
                    cylinder(hole["centre"], drill * 2.54 / 2, hole["bottom"] - (over if through else 0), hole["top"] + over),
                    cut,
                )
    reliefs = []
    for where, size, action, radius in plan["corners"]:
        found = [c for c in sites["corners"] if c["where"] == where and plan_matches(size, c["r"]) and c["toward"]]
        if not found:
            adsk.core.Application.get().log(f"{label}: no {where} corner of {size} in found for its {action}.")
        for corner in found:
            centre, r = notch_circle(corner, radius)
            through = corner["bottom"] <= base + 1e-4
            combine(cylinder(centre, r, corner["bottom"] - (over if through else 0), corner["top"] + over), cut)
            if action == "relief":
                reliefs.append({"centre": centre, "radius": r, "drill": radius * 2})
    component = occurrence.component
    name = native.name
    added = component.bRepBodies.add(body)
    native.deleteMe()
    added.name = name
    return reliefs


def validate(occurrence, nominal, actual):
    body = body_for(occurrence)
    low, high = bounds(body)
    measured = check_thickness((high.z - low.z) / 2.54, nominal, actual)
    tol = 0.0005 * 2.54
    base_area = 0
    has_pockets = False
    features = {"recessed": False, "cutouts": 0, "holes": [], "corners": []}
    for face in body.faces:
        geometry = face.geometry
        if geometry is None:
            raise JobValidationError(
                "Model has unreadable faces. Repair or re-export the STEP solid before CAM."
            )
        if geometry.objectType == adsk.core.Plane.classType():
            n = face_normal(face)
            if abs(n.z) > 0.99999:
                top = n.z > 0 and face.pointOnFace.z >= high.z - tol
                if face.loops.count > 1:
                    has_pockets = True
                    if n.z > 0:
                        _top_face_openings(face, features, top)
                elif top:
                    _loop_corners(face.loops.item(0), True, "outline", features)
                if n.z > 0 and face.pointOnFace.z < high.z - tol:
                    has_pockets = True
                    features["recessed"] = True
                if n.z < 0:
                    if abs(face.pointOnFace.z - low.z) > tol:
                        raise JobValidationError(
                            "Backside pockets or undercuts require another setup and are not supported."
                        )
                    base_area += face.area
            elif abs(n.z) > 1e-5:
                raise JobValidationError(
                    "Sloped faces/chamfers require manual CAM review; automatic plate CAM supports vertical walls and flat pockets."
                )
        elif geometry.objectType == adsk.core.Cylinder.classType():
            axis = geometry.axis.copy()
            axis.normalize()
            if abs(axis.z) < 0.99999:
                raise JobValidationError(
                    "Side holes and horizontal cylinders are not supported in a single plate setup."
                )
        elif not is_vertical_wall(face):
            raise JobValidationError(
                "Freeform, tapered or filleted surfaces require manual CAM review."
            )
    if base_area <= 1e-8:
        raise JobValidationError(
            "The model needs a flat bottom for a single plate setup."
        )
    return {
        "has_pockets": has_pockets,
        "pocket_features": features,
        "thickness": measured,
        "body_count": 1,
        "supported_geometry": "single-sided-2.5d",
        "length": (high.x - low.x) / 2.54,
        "width": (high.y - low.y) / 2.54,
    }


def validate_layout(occurrences, length, width, spacing):
    boxes = []
    frame = 0.5 * 2.54
    for occ in occurrences:
        low, high = bounds(body_for(occ))
        if (
            low.x < 40 + frame - 1e-6
            or low.y < frame - 1e-6
            or high.x > 40 + (length - 0.5) * 2.54 + 1e-6
            or high.y > (width - 0.5) * 2.54 + 1e-6
        ):
            raise JobValidationError(
                "A part lies outside the approved plate margins. Arrange again."
            )
        for a, b in boxes:
            gap = spacing * 2.54 - 1e-6
            if not (
                high.x + gap <= a.x
                or b.x + gap <= low.x
                or high.y + gap <= a.y
                or b.y + gap <= low.y
            ):
                raise JobValidationError(
                    "Part clearance is smaller than the approved cutter gap. Arrange again."
                )
        boxes.append((low.copy(), high.copy()))


# Chords used to trace outlines for the true-shape check stay this close to
# the real edge (cm, about 0.0002 in); the check allows for it.
OUTLINE_STROKE_CM = 0.0005


def outline_ring(occurrence, tolerance_cm=OUTLINE_STROKE_CM):
    """The part's outer outline as one closed ring of (x, y) points in inches,
    in model coordinates, traced with chords within tolerance_cm of the edge."""
    loop = outer_outline_loop(occurrence)
    points = []
    same = lambda a, b: abs(a[0] - b[0]) < 1e-7 and abs(a[1] - b[1]) < 1e-7
    for i in range(loop.coEdges.count):
        co_edge = loop.coEdges.item(i)
        evaluator = co_edge.edge.evaluator
        ok, start, end = evaluator.getParameterExtents()
        if ok:
            ok, strokes = evaluator.getStrokes(start, end, tolerance_cm)
        if not ok or not strokes:
            raise JobValidationError("Cannot trace the outline of a plate part.")
        run = [(p.x / 2.54, p.y / 2.54) for p in strokes]
        if co_edge.isOpposedToEdge:
            run.reverse()
        if points and same(points[-1], run[0]):
            run = run[1:]
        points.extend(run)
    if len(points) > 1 and same(points[0], points[-1]):
        points.pop()
    if len(points) < 3:
        raise JobValidationError("Cannot trace the outline of a plate part.")
    return points


def check_frame(occurrences, length, width, frame):
    """Every part's bounding box inside the plate, `frame` in from each edge."""
    margin = frame * 2.54
    for occ in occurrences:
        low, high = bounds(body_for(occ))
        if (
            low.x < 40 + margin - 1e-6
            or low.y < margin - 1e-6
            or high.x > 40 + (length - frame) * 2.54 + 1e-6
            or high.y > (width - frame) * 2.54 + 1e-6
        ):
            raise JobValidationError(
                "A part lies outside the approved plate margins. Arrange again."
            )


def validate_true_shape_layout(occurrences, length, width, spacing, frame, names=None):
    """Check a layout by the parts' real outlines rather than their boxes."""
    check_frame(occurrences, length, width, frame)
    rings = [outline_ring(occ) for occ in occurrences]
    conflicts = true_shape_conflicts(rings, spacing, OUTLINE_STROKE_CM / 2.54)
    if conflicts:
        label = lambda k: (names[k] if names and k < len(names) else f"Part {k + 1}")
        i, j, kind = conflicts[0]
        what = (
            f"closer than the {spacing:g} in part spacing"
            if kind == "gap"
            else "nested inside one another"
        )
        more = f" ({len(conflicts) - 1} more pair(s) too)" if len(conflicts) > 1 else ""
        raise JobValidationError(
            f"{label(i)} and {label(j)} are {what}{more}. Nest the plate again."
        )
