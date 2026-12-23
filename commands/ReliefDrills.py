"""Relief holes chosen for corners on the website (payload.machining).

The CAM job cuts each relief into the part as a circle through the corner;
merged with the outline or opening it is only part of a hole, which the
template's drills, picking holes by diameter, pass over. So each relief drill
gets its own drilling operation on those faces, set up like that drill's
template operation. A relief that still isn't drilled fails the job: a corner
must never be left as drawn when relief was asked for.
"""

import adsk.core
import adsk.cam
import adsk.fusion
from ..lib.job_safety import JobValidationError
from .DeleteToolpaths import waitForGeneration, is_empty_drill

# How a drilling operation picks its holes, and the selection it reads them
# from; everything else is copied from the drill's template operation.
SELECTION = ("holeMode", "holeFaces", "holePoints", "holeDiameterMinimum", "holeDiameterMaximum",
             "selectSameDiameter", "selectSameDepth", "selectSameTopZ")
SAME_CM = 1e-3


def _relief_faces(occurrence, centre, radius):
    body = occurrence.bRepBodies.item(0)
    found = []
    for face in body.faces:
        geometry = face.geometry
        if geometry is None or geometry.objectType != adsk.core.Cylinder.classType():
            continue
        if abs(geometry.radius - radius) > SAME_CM:
            continue
        origin = geometry.origin
        if abs(origin.x - centre[0]) <= SAME_CM and abs(origin.y - centre[1]) <= SAME_CM:
            found.append(face)
    return found


def _drill_diameter_cm(op):
    try:
        return op.tool.parameters.itemByName("tool_diameter").value.value
    except Exception:
        return None


def add_relief_drills(cam, reliefs, log=None):
    """reliefs: [{occurrence, centre (x, y) cm, radius cm, drill (in), label}]."""
    if not reliefs:
        return []
    log = log or (lambda message: adsk.core.Application.get().log(message))
    setup = cam.setups.item(0)
    templates = [op for op in setup.operations if op.strategy == "drill"]
    added = []
    by_drill = {}
    for relief in reliefs:
        by_drill.setdefault(round(relief["drill"], 4), []).append(relief)
    for drill, group in by_drill.items():
        template = next(
            (op for op in templates if abs((_drill_diameter_cm(op) or 0) - drill * 2.54) <= 1e-4), None
        )
        if template is None:
            raise JobValidationError(f"No {drill:.3f} in drill operation to drill relief holes with.")
        faces = adsk.core.ObjectCollection.create()
        for relief in group:
            hit = _relief_faces(relief["occurrence"], relief["centre"], relief["radius"])
            if not hit:
                raise JobValidationError(f"{relief['label']}: the relief hole for a corner wasn't found in the model.")
            for face in hit:
                faces.add(face)
        operation_input = setup.operations.createInput("drill")
        operation_input.tool = template.tool
        operation_input.displayName = f"Relief {template.name}"
        for parameter in template.parameters:
            if parameter.name in SELECTION:
                continue
            target = operation_input.parameters.itemByName(parameter.name)
            if target is None or target.expression == parameter.expression:
                continue
            try:
                target.expression = parameter.expression
            except Exception:
                pass  # read-only or derived; Fusion keeps its own
        operation_input.parameters.itemByName("holeMode").expression = "'selection-faces'"
        selection = operation_input.parameters.itemByName("holeFaces").value
        selection.value = [faces.item(i) for i in range(faces.count)]
        op = setup.operations.add(operation_input)
        cam.generateToolpath(op)
        waitForGeneration(setup)
        if op.error or not op.hasToolpath or is_empty_drill(op):
            raise JobValidationError(
                f"Relief holes with the {drill:.3f} in drill couldn't be drilled "
                f"({op.error or op.warning or 'no toolpath'}). Choose dogbone or keep the radius instead."
            )
        log(f"Relief drilling: {faces.count} faces with the {drill:.3f} in drill.")
        added.append(op)
    return added
