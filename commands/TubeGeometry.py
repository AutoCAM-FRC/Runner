"""Recognize straight rectangular hollow tube from measured wall planes (cm)."""

import collections

import adsk.core
from .PlateGeometry import _coedge_points, _edge_kind, body_for, face_normal
from ..lib.job_safety import JobValidationError, inside_corners, round_hole_diameter
from ..lib.tube_shape import (
    ANGLED,
    SPLIT,
    is_square_end,
    outline_ends,
    pick_walls,
    reach_at_depth,
    sort_cuts,
    walk_area,
)

TOL = 1e-4


def direction(edge):
    curve = edge.geometry
    value = curve.startPoint.vectorTo(curve.endPoint)
    value.normalize()
    return value


def lines(face):
    return [
        e
        for e in face.edges
        if e.geometry is not None
        and e.geometry.objectType == adsk.core.Line3D.classType()
    ]


# One wall: its outer face, its thickness, and the faces of a shaped end that
# slope up toward a cutter coming from outside it.
Wall = collections.namedtuple("Wall", "face thickness slopes")

SAMPLES = 24


def _samples(face, count=SAMPLES):
    """Points and outward normals across a face, its edges included."""
    evaluator = face.evaluator
    extent = evaluator.parametricRange()
    low, high = extent.minPoint, extent.maxPoint
    params = [
        adsk.core.Point2D.create(
            low.x + (high.x - low.x) * i / count, low.y + (high.y - low.y) * j / count
        )
        for i in range(count + 1)
        for j in range(count + 1)
    ]
    ok, points = evaluator.getPointsAtParameters(params)
    normal_ok, normals = evaluator.getNormalsAtParameters(params)
    if not ok or not normal_ok:
        raise JobValidationError(
            "Cannot read a shaped tube end. Repair the model before CAM."
        )
    return points, normals


def _shape_of(index, face):
    box = face.boundingBox
    return {
        "id": index,
        "normals": [n.asArray() for n in _samples(face, 4)[1]],
        "low": box.minPoint.asArray(),
        "high": box.maxPoint.asArray(),
    }


def _outline(face, outward):
    """A wall face's outer loop, walked with the material on the left: its
    edges, and each one's shape seen from outside (along the tube, across it)."""
    loop = next(l for l in face.loops if l.isOuter)
    along = adsk.core.Vector3D.create(0, 1, 0)
    across = outward.crossProduct(along)

    def flat(point):
        return (point.y, point.x * across.x + point.z * across.z)

    edges, shapes = [], []
    for i in range(loop.coEdges.count):
        coedge = loop.coEdges.item(i)
        start, mid, end = (flat(p) for p in _coedge_points(coedge))
        geometry = coedge.edge.geometry
        shape = {"kind": _edge_kind(geometry), "start": start, "mid": mid, "end": end,
                 "opposed": coedge.isOpposedToEdge}
        if shape["kind"] in ("arc", "circle"):
            shape["center"] = flat(geometry.center)
            shape["radius"] = geometry.radius
            shape["ccw"] = (mid[0] - start[0]) * (end[1] - mid[1]) - (mid[1] - start[1]) * (end[0] - mid[0]) > 0
        edges.append(coedge.edge)
        shapes.append(shape)
    return edges, shapes


def end_cuts(wall, outward, cutter_radius, span):
    """Where a wall is cut off across the tube, as contour chains: [(edges,
    reverse)], each to be cut with the cutter outside the part. The far end
    (from the machine's zero, at high Y) is always trimmed; the near one only
    when it is shaped or stops short of the tube's own end (`span`: its lowest
    and highest Y). Sloped ends are left to slope_trims. An inside corner
    tighter than the cutter is refused: it would be left uncut."""
    edges, shapes = _outline(wall.face, outward)
    middle = sum(span) / 2
    sloped = {face.pointOnFace.y > middle for face in wall.slopes}
    runs = []
    for run in outline_ends(shapes):
        at = shapes[run[0]]["start"][0]
        far, square = at > middle, is_square_end(shapes, run)
        short = not square or abs(at - span[far]) > TOL * 10
        if far in sloped:
            if not square:
                raise JobValidationError(ANGLED)
        elif far or short:
            runs.append((run, short))
    if any(short for _, short in runs):
        tight = [r for r in inside_corners(shapes, True) if r * 2.54 < cutter_radius - 1e-4]
        if tight and min(tight) < 0.001:
            raise JobValidationError(
                "The tube's end has a sharp inside corner, which no end mill can cut. "
                f"Round it to at least {cutter_radius / 2.54:.3f} in radius in the model."
            )
        if tight:
            raise JobValidationError(
                f"The tube's end has an inside corner of {min(tight):.3f} in radius, tighter than the "
                f"{cutter_radius / 2.54:.3f} in radius of the end mill that cuts it. Pick a smaller end mill."
            )
    material_on_left = walk_area(shapes) > 0
    chains = []
    for run, _ in runs:
        # A chain runs the way its first edge was drawn; the cutter stays on its
        # left, so the material must be on its right.
        with_walk = not shapes[run[0]]["opposed"]
        chains.append(([edges[i] for i in run], with_walk == material_on_left))
    return chains


def slope_trims(wall, outward, middle, depth):
    """For a wall whose ends slope: the straight edges at the foot of each
    slope, and how far off them a cut to `depth` must stay to clear the slope.
    Returns [(edge, reverse, clearance cm)], one per sloped end."""
    axis = 0 if abs(outward.x) > 0.5 else 2
    top = wall.face.pointOnFace.asArray()[axis] * (1 if outward.asArray()[axis] > 0 else -1)

    def below(point):
        return top - point.asArray()[axis] * (1 if outward.asArray()[axis] > 0 else -1)

    trims = []
    for side in (-1, 1):
        faces = [f for f in wall.slopes if side * (f.pointOnFace.y - middle) > 0]
        if not faces:
            continue
        samples = [
            (below(p), side * (p.y - middle)) for f in faces for p in _samples(f)[0]
        ]
        # Where the slope leaves the wall's inside face: a line across the wall.
        feet = [
            e
            for f in faces
            for e in f.edges
            if _edge_kind(e.geometry) == "line"
            and abs(direction(e).y) < TOL
            and abs(below(e.pointOnEdge) - wall.thickness) < TOL * 10
        ]
        if not feet:
            raise JobValidationError(SPLIT)
        foot = max(feet, key=lambda e: e.length)
        clearance = reach_at_depth(samples, depth) - side * (foot.pointOnEdge.y - middle)
        inward = adsk.core.Vector3D.create(0, -side, 0)
        on_right = direction(foot).crossProduct(outward).dotProduct(inward) > 0
        trims.append((foot, not on_right, max(0.0, clearance)))
    return trims


def _rim(edge):
    """An edge of an opening for round_hole_diameter. A wall is square to X or
    Z, so one of them is the same all over it and their sum tells centres apart."""
    geometry = edge.geometry
    kind = _edge_kind(geometry)
    if kind not in ("arc", "circle"):
        return (kind, None, None)
    return (kind, (geometry.center.y, geometry.center.x + geometry.center.z), geometry.radius)


def undrilled_openings(face, drill_ranges):
    """The openings in a wall no drill makes: every inner loop but the round
    holes within a drill operation's (smallest, largest) diameter in cm."""
    loops = []
    for loop in face.loops:
        if loop.isOuter:
            continue
        diameter = round_hole_diameter([_rim(e) for e in loop.edges])
        if diameter is not None and any(
            low - 1e-5 <= diameter * 2.54 <= high + 1e-5 for low, high in drill_ranges
        ):
            continue
        loops.append(list(loop.edges))
    return loops


def prepare(occ):
    body = body_for(occ)
    edges = [
        e
        for e in body.edges
        if e.geometry is not None
        and e.geometry.objectType == adsk.core.Line3D.classType()
    ]
    if not edges:
        raise JobValidationError("Tube requires straight longitudinal edges.")
    longitudinal = direction(max(edges, key=lambda e: e.length))
    planes = [
        f
        for f in body.faces
        if f.geometry is not None
        and f.geometry.objectType == adsk.core.Plane.classType()
    ]
    sides = [f for f in planes if abs(f.geometry.normal.dotProduct(longitudinal)) < TOL]
    if not sides:
        raise JobValidationError("Tube has no planar walls parallel to its length.")
    normal = max(sides, key=lambda f: f.area).geometry.normal.copy()
    normal.normalize()
    cross = longitudinal.crossProduct(normal)
    if cross.length < TOL:
        raise JobValidationError(
            "Cannot determine perpendicular tube axes. Use manual CAM."
        )
    cross.normalize()
    # STEP edge directions can contain tiny residual components. Recompute the
    # third axis to keep the transform orthonormal at Fusion's rigid-body tolerance.
    normal = cross.crossProduct(longitudinal)
    normal.normalize()
    rotation = adsk.core.Matrix3D.create()
    rotation.setWithArray(
        [
            cross.x,
            cross.y,
            cross.z,
            0,
            longitudinal.x,
            longitudinal.y,
            longitudinal.z,
            0,
            normal.x,
            normal.y,
            normal.z,
            0,
            0,
            0,
            0,
            1,
        ]
    )
    transform = occ.transform2
    transform.transformBy(rotation)
    occ.transform2 = transform
    body = body_for(occ)
    planes, others, faces = [], [], {}
    for index, face in enumerate(body.faces):
        faces[index] = face
        shape = face.geometry
        if shape is None:
            raise JobValidationError(
                "Model has unreadable faces. Repair or re-export the STEP solid before CAM."
            )
        if shape.objectType == adsk.core.Plane.classType():
            n = face_normal(face)
            components = n.asArray()
            axis = max(range(3), key=lambda i: abs(components[i]))
            if axis != 1 and abs(components[axis]) > 1 - TOL:
                planes.append(
                    {
                        "id": index,
                        "axis": axis,
                        "sign": 1 if components[axis] > 0 else -1,
                        "at": face.pointOnFace.asArray()[axis],
                        "area": face.area,
                    }
                )
            elif abs(components[1]) < 1 - TOL:
                others.append(index)
        elif shape.objectType == adsk.core.Cylinder.classType():
            axis = shape.axis
            if max(abs(axis.x), abs(axis.z)) < 1 - TOL:
                raise JobValidationError(
                    "Rounded tube corners or angled holes need a custom setup."
                )
            others.append(index)
        else:
            raise JobValidationError("Tube contains unsupported curved surfaces.")
    walls, spare = pick_walls(planes)
    outer = {key: faces[plane["id"]] for key, (plane, _) in walls.items()}
    # A shaped end shows in the outline of the walls beside it. Any other odd
    # face is a cut-out, whose corners no one was asked about; round holes and
    # slots are the drills' and the pocket's.
    on_ends = {
        neighbour.tempId
        for face in outer.values()
        for loop in face.loops
        if loop.isOuter
        for edge in loop.edges
        for neighbour in edge.faces
    }
    shaped = []
    for index in spare + others:
        if faces[index].tempId in on_ends:
            shaped.append(_shape_of(index, faces[index]))
        elif faces[index].geometry.objectType == adsk.core.Plane.classType():
            raise JobValidationError(SPLIT if index in spare else ANGLED)
    _, sloped = sort_cuts(shaped, walls)
    result = [
        Wall(outer[key], walls[key][1], [faces[i] for i in sloped[key]])
        for key in ((2, 1), (0, 1), (2, -1), (0, -1))
    ]
    # Every exterior face must offer an actual longitudinal and perpendicular edge.
    for wall in result:
        candidates = lines(wall.face)
        if not any(abs(direction(e).y) > 1 - TOL for e in candidates) or not any(
            abs(direction(e).y) < TOL for e in candidates
        ):
            raise JobValidationError(
                "Tube reference edges are incomplete; use manual CAM."
            )
    return body, result
