"""Build plate parts from 2D DXF outlines.

Each instance becomes its own component holding one extruded solid, the same
shape a STEP import produces, so orientation, validation, arranging and CAM
treat DXF and STEP parts alike.
"""

import adsk.core
import adsk.fusion
from ..lib.dxf_profile import check_pockets, parse
from ..lib.job_safety import JobValidationError
from ..lib.sketch_runs import runs

CM_PER_INCH = 2.54
MATCH_TOLERANCE_CM = 0.01


def point(x, y):
    return adsk.core.Point3D.create(x * CM_PER_INCH, y * CM_PER_INCH, 0)


def _fit_spline(sketch, pts):
    fit = adsk.core.ObjectCollection.create()
    for x, y in pts:
        fit.add(point(x, y))
    return sketch.sketchCurves.sketchFittedSplines.add(fit)


def draw_loop(sketch, loop):
    """Draw a closed loop with straight edges as lines and each smooth run of
    facets as one fitted spline through the same points (see sketch_runs)."""
    if loop.circle:
        cx, cy, r = loop.circle
        sketch.sketchCurves.sketchCircles.addByCenterRadius(point(cx, cy), r * CM_PER_INCH)
        return
    pieces = runs(loop.points)
    if pieces[0][0] == "closed":
        _fit_spline(sketch, pieces[0][1]).isClosed = True
        return
    lines = sketch.sketchCurves.sketchLines
    first_start = previous_end = None
    for kind, pts in pieces:
        if kind == "line":
            start = previous_end if previous_end is not None else point(*pts[0])
            curve = lines.addByTwoPoints(start, point(*pts[1]))
        else:
            curve = _fit_spline(sketch, pts)
            if previous_end is not None:
                previous_end.merge(curve.startSketchPoint)
        if first_start is None:
            first_start = curve.startSketchPoint
        previous_end = curve.endSketchPoint
    first_start.merge(previous_end)


def draw(sketch, loops):
    sketch.isComputeDeferred = True
    try:
        for loop in loops:
            draw_loop(sketch, loop)
    finally:
        sketch.isComputeDeferred = False


def outer_region(sketch, outer):
    """The sketch region bounded by the outline (holes excluded), not a hole's inside."""
    low_x, low_y, high_x, high_y = (v * CM_PER_INCH for v in outer.bounds())
    for profile in sketch.profiles:
        box = profile.boundingBox
        if (abs(box.minPoint.x - low_x) < MATCH_TOLERANCE_CM and abs(box.minPoint.y - low_y) < MATCH_TOLERANCE_CM
                and abs(box.maxPoint.x - high_x) < MATCH_TOLERANCE_CM and abs(box.maxPoint.y - high_y) < MATCH_TOLERANCE_CM):
            return profile
    raise JobValidationError("Fusion could not build a closed region from the DXF outline.")


def cut_pockets(component, profile, thickness):
    if not profile.pockets:
        return
    planes = component.constructionPlanes
    plane_input = planes.createInput()
    plane_input.setByOffset(component.xYConstructionPlane, adsk.core.ValueInput.createByReal(thickness * CM_PER_INCH))
    top = planes.add(plane_input)
    extrudes = component.features.extrudeFeatures
    for depth, loops in sorted(profile.pockets.items()):
        sketch = component.sketches.add(top)
        draw(sketch, loops)
        regions = adsk.core.ObjectCollection.create()
        for region in sketch.profiles:
            regions.add(region)
        if regions.count == 0:
            raise JobValidationError(f"Fusion could not build the {depth} in pocket regions from the DXF.")
        cut = extrudes.createInput(regions, adsk.fusion.FeatureOperations.CutFeatureOperation)
        cut.setDistanceExtent(False, adsk.core.ValueInput.createByReal(-depth * CM_PER_INCH))
        extrudes.add(cut)


def build_part(root, name, profile, thickness):
    occurrence = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    component = occurrence.component
    component.name = name
    sketch = component.sketches.add(component.xYConstructionPlane)
    draw(sketch, [profile.outer] + profile.holes)
    region = outer_region(sketch, profile.outer)
    extrudes = component.features.extrudeFeatures
    extrudes.addSimple(region, adsk.core.ValueInput.createByReal(thickness * CM_PER_INCH),
                       adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    cut_pockets(component, profile, thickness)
    return occurrence


def import_dxf(path, quantity, thickness, name):
    """Add `quantity` solids extruded from the DXF at `path` to the active design."""
    with open(path, encoding="utf-8", errors="replace") as stream:
        profile = parse(stream.read())
    check_pockets(profile, thickness)
    root = adsk.core.Application.get().activeProduct.rootComponent
    return [build_part(root, name, profile, thickness) for _ in range(int(quantity))]
