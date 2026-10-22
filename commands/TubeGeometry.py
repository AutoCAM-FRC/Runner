"""Recognize straight rectangular hollow tube from measured wall planes (cm)."""

import adsk.core
from .PlateGeometry import body_for
from ..lib.job_safety import JobValidationError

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
    # A straight tube has four wall planes on each cross-section axis:
    # outer minimum, inner minimum, inner maximum, outer maximum.
    groups = {0: [], 2: []}
    for face in body.faces:
        shape = face.geometry
        if shape is None:
            raise JobValidationError(
                "Model has unreadable faces. Repair or re-export the STEP solid before CAM."
            )
        if shape.objectType == adsk.core.Plane.classType():
            n = shape.normal
            components = [abs(n.x), abs(n.y), abs(n.z)]
            axis = max(range(3), key=components.__getitem__)
            if components[axis] < 1 - TOL:
                raise JobValidationError(
                    "Angled tube walls/end cuts need a custom setup."
                )
            if axis in groups:
                value = face.centroid.asArray()[axis]
                groups[axis].append((value, face))
        elif shape.objectType == adsk.core.Cylinder.classType():
            axis = shape.axis
            if max(abs(axis.x), abs(axis.z)) < 1 - TOL:
                raise JobValidationError(
                    "Rounded tube corners or angled holes need a custom setup."
                )
        else:
            raise JobValidationError("Tube contains unsupported curved surfaces.")
    ordered = {}
    for axis, entries in groups.items():
        entries.sort(key=lambda row: row[0])
        if len(entries) != 4 or any(
            entries[i + 1][0] - entries[i][0] < TOL for i in range(3)
        ):
            raise JobValidationError(
                "Expected four distinct inside/outside wall planes per tube axis. Split walls and complex cutouts need manual CAM."
            )
        low, inner_low, inner_high, high = entries
        widths = [inner_low[0] - low[0], high[0] - inner_high[0]]
        if min(widths) <= TOL or abs(widths[0] - widths[1]) > 0.00508:
            raise JobValidationError(
                "Tube opposing wall thicknesses differ by more than 0.002 in."
            )
        if inner_high[0] - inner_low[0] <= 2 * max(widths):
            raise JobValidationError(
                "Tube cavity is too small for automatic wall breakthrough."
            )
        ordered[(axis, -1)] = (low[1], widths[0])
        ordered[(axis, 1)] = (high[1], widths[1])
    result = [ordered[key] for key in ((2, 1), (0, 1), (2, -1), (0, -1))]
    # Every exterior face must offer an actual longitudinal and perpendicular edge.
    for face, _ in result:
        candidates = lines(face)
        if not any(abs(direction(e).y) > 1 - TOL for e in candidates) or not any(
            abs(direction(e).y) < TOL for e in candidates
        ):
            raise JobValidationError(
                "Tube reference edges are incomplete; use manual CAM."
            )
    return body, result
