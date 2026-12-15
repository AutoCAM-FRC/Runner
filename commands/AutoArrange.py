"""Deterministic, conservative packing available without a Fusion extension."""

import math
from types import SimpleNamespace
import adsk.core
from .PlateGeometry import body_for, bounds, outline_ring, validate_true_shape_layout
from ..lib.job_safety import (
    JobValidationError,
    TRUE_SHAPE_MODE,
    apply_affine,
    layout_request,
    pack_rectangles,
    placement_affine,
    same_outline,
)


def AutoArrange(length, width, *, spacing=0.26):
    app = adsk.core.Application.get()
    occurrences = list(app.activeProduct.rootComponent.allOccurrences)
    rectangles = []
    for i, occ in enumerate(occurrences):
        low, high = bounds(body_for(occ))
        rectangles.append(
            {
                "index": i,
                "length": (high.x - low.x) / 2.54,
                "width": (high.y - low.y) / 2.54,
            }
        )
    result = pack_rectangles(rectangles, length, width, spacing)
    for placement in result["placed"]:
        occ = occurrences[placement["index"]]
        if placement["rotated"]:
            rotation = adsk.core.Matrix3D.create()
            rotation.setToRotation(
                math.pi / 2,
                adsk.core.Vector3D.create(0, 0, 1),
                adsk.core.Point3D.create(0, 0, 0),
            )
            transform = occ.transform2
            transform.transformBy(rotation)
            occ.transform2 = transform
        low, _ = bounds(body_for(occ))
        transform = occ.transform2
        delta = transform.translation
        delta.x += 40 + placement["x"] * 2.54 - low.x
        delta.y += placement["y"] * 2.54 - low.y
        delta.z -= low.z
        transform.translation = delta
        occ.transform2 = transform
    result["placements"] = [
        {
            "index": p["index"],
            "transform": list(occurrences[p["index"]].transform2.asArray()),
        }
        for p in result["placed"]
    ]
    # Retain the previous envelope interface for callers that display the result.
    wrappers = [
        SimpleNamespace(occurrence=occurrences[p["index"]]) for p in result["placed"]
    ]
    envelope = SimpleNamespace(name="Envelope1", occurrences=wrappers)
    return SimpleNamespace(resultEnvelopes=[envelope], **result)


# How far a placed outline may land from where the layout put it (inches).
# Both traces stay within OUTLINE_STROKE_CM of the edge, so this allows for two
# of those plus rounding.
PLACEMENT_TOLERANCE_IN = 0.0006


def ApplyLayout(length, width, layout, names=None):
    """Place the imported parts where the website's true-shape nest put them,
    then check their real outlines. See job_safety.layout_request."""
    app = adsk.core.Application.get()
    occurrences = list(app.activeProduct.rootComponent.allOccurrences)
    request = layout_request(layout, len(occurrences), length, width)
    z_axis = adsk.core.Vector3D.create(0, 0, 1)
    origin = adsk.core.Point3D.create(0, 0, 0)
    for placement in request["placements"]:
        occ = occurrences[placement["index"]]
        low, _ = bounds(body_for(occ))
        before = outline_ring(occ)
        expected = apply_affine(
            placement_affine(
                placement["angle"],
                placement["x"] + 40 / 2.54,
                placement["y"],
                low.x / 2.54,
                low.y / 2.54,
            ),
            before,
        )
        shift = adsk.core.Matrix3D.create()
        shift.translation = adsk.core.Vector3D.create(-low.x, -low.y, -low.z)
        turn = adsk.core.Matrix3D.create()
        turn.setToRotation(math.radians(placement["angle"]), z_axis, origin)
        move = adsk.core.Matrix3D.create()
        move.translation = adsk.core.Vector3D.create(
            40 + placement["x"] * 2.54, placement["y"] * 2.54, 0
        )
        transform = occ.transform2
        transform.transformBy(shift)
        transform.transformBy(turn)
        transform.transformBy(move)
        occ.transform2 = transform
        # Trace the placed outline and compare it with where the layout put it,
        # so a transform mistake stops the job instead of reaching CAM.
        after = outline_ring(occ)
        new_low, _ = bounds(body_for(occ))
        if abs(new_low.z) > 1e-6 or not same_outline(
            after, expected, PLACEMENT_TOLERANCE_IN
        ):
            raise JobValidationError(
                "A part did not land where the layout placed it. Nest the plate again."
            )
    validate_true_shape_layout(
        occurrences, length, width, request["spacing"], request["frame"], names
    )
    placements = [
        {"index": i, "transform": list(occ.transform2.asArray())}
        for i, occ in enumerate(occurrences)
    ]
    wrappers = [SimpleNamespace(occurrence=occ) for occ in occurrences]
    envelope = SimpleNamespace(name="Envelope1", occurrences=wrappers)
    return SimpleNamespace(
        mode=TRUE_SHAPE_MODE,
        placements=placements,
        excess=[],
        oversized=[],
        spacing=request["spacing"],
        frame=request["frame"],
        proposed=request["placements"],
        resultEnvelopes=[envelope],
    )
