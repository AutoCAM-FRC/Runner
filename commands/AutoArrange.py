"""Deterministic, conservative packing available without a Fusion extension."""

import math
from types import SimpleNamespace
import adsk.core
from .PlateGeometry import body_for, bounds
from ..lib.job_safety import pack_rectangles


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
