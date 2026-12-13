"""Bound plate pockets by the parts' outer outlines.

A plate holds several separate parts. With a bounding-box boundary, pocket
clearing treats the open stock between them as pocket area and cuts it out;
the contour already cuts each part free. A silhouette boundary keeps the gaps
out but also shuts the pocket out of through-cutouts inside a part. One chain
per part's outer outline covers exactly the area inside each part.
"""

import adsk.cam
from ..lib.job_safety import JobValidationError

POCKET_STRATEGIES = ("pocket_new", "pocket_clearing")
BOUNDARY_SELECTION = "machiningBoundarySel"


def _boundary_value(op):
    parameter = op.parameters.itemByName(BOUNDARY_SELECTION)
    value = parameter.value if parameter else None
    if value is None or value.objectType != adsk.cam.CadContours2dParameterValue.classType():
        names = [
            op.parameters.item(i).name
            for i in range(op.parameters.count)
            if "oundary" in op.parameters.item(i).name
        ]
        raise JobValidationError(
            f"Cannot bound {op.name!r} by the part outlines; its boundary parameters are {names}."
        )
    return value


def bound_pockets_by_outlines(operations, outlines):
    """outlines: one list of outer-outline edges per part."""
    for op in operations:
        if op.strategy not in POCKET_STRATEGIES:
            continue
        value = _boundary_value(op)
        op.parameters.itemByName("boundaryMode").expression = "'selection'"
        selections = value.getCurveSelections()
        selections.clear()
        for edges in outlines:
            selections.createNewChainSelection().inputGeometry = edges
        value.applyCurveSelections(selections)
