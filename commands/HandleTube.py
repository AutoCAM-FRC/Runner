from ..lib.job_safety import JobValidationError, validate_cam_model_bounds
from .CamGeometry import bounds_signature
import adsk.core, adsk.fusion, adsk.cam, traceback
from enum import Enum
import math
import os
import time


class SetupWCSPoint(Enum):
    TOP_CENTER = "top center"
    TOP_XMIN_YMIN = "top 1"
    TOP_XMAX_YMIN = "top 2"
    TOP_XMIN_YMAX = "top 3"
    TOP_XMAX_YMAX = "top 4"
    TOP_SIDE_YMIN = "top side 1"
    TOP_SIDE_XMAX = "top side 2"
    TOP_SIDE_YMAX = "top side 3"
    TOP_SIDE_XMIN = "top side 4"
    CENTER = "center"
    MIDDLE_XMIN_YMIN = "middle 1"
    MIDDLE_XMAX_YMIN = "middle 2"
    MIDDLE_XMIN_YMAX = "middle 3"
    MIDDLE_XMAX_YMAX = "middle 4"
    MIDDLE_SIDE_YMIN = "middle side 1"
    MIDDLE_SIDE_XMAX = "middle side 2"
    MIDDLE_SIDE_YMAX = "middle side 3"
    MIDDLE_SIDE_XMIN = "middle side 4"
    BOTTOM_CENTER = "bottom center"
    BOTTOM_XMIN_YMIN = "bottom 1"
    BOTTOM_XMAX_YMIN = "bottom 2"
    BOTTOM_XMIN_YMAX = "bottom 3"
    BOTTOM_XMAX_YMAX = "bottom 4"
    BOTTOM_SIDE_YMIN = "bottom side 1"
    BOTTOM_SIDE_XMAX = "bottom side 2"
    BOTTOM_SIDE_YMAX = "bottom side 3"
    BOTTOM_SIDE_XMIN = "bottom side 4"


def edge_dir(edge: adsk.fusion.BRepEdge) -> adsk.core.Vector3D:
    line = adsk.core.Line3D.cast(edge.geometry)
    v = line.startPoint.vectorTo(line.endPoint)  # start -> end
    v.normalize()
    return v


def _linetovector(line: adsk.core.Line3D) -> adsk.core.Vector3D:
    geom = line.geometry
    start = geom.startPoint
    end = geom.endPoint
    vector = end.vectorTo(start)
    vector.normalize()
    return vector


def _angle_between_lines(line1: adsk.core.Line3D, line2: adsk.core.Line3D) -> float:
    v1 = _linetovector(line1)
    v2 = _linetovector(line2)
    angle = v1.angleTo(v2)
    angle = (angle / (2 * math.pi)) * 360
    return angle


def _lengthofline(line: adsk.core.Line3D) -> float:
    geom = line.geometry
    start = geom.startPoint
    end = geom.endPoint
    length = abs(start.distanceTo(end)) * 0.393701
    return length


def _alignEdgeToAxis(
    edge: adsk.fusion.BRepEdge,
    occ: adsk.fusion.Occurrence,
    axis: adsk.core.Vector3D,
):
    """Rotate occurrence so edge direction aligns to given axis (in world)."""
    geom: adsk.core.Line3D = edge.geometry
    start = geom.startPoint
    end = geom.endPoint
    edge_vec = end.vectorTo(start)
    edge_vec.normalize()

    # Already aligned
    if abs(edge_vec.angleTo(axis)) < 1e-3:
        return

    rot_axis = edge_vec.crossProduct(axis)
    if rot_axis.length < 1e-8:
        # Opposite directions require a perpendicular rotation axis.
        reference = adsk.core.Vector3D.create(1, 0, 0)
        if abs(edge_vec.dotProduct(reference)) > 0.9:
            reference = adsk.core.Vector3D.create(0, 0, 1)
        rot_axis = edge_vec.crossProduct(reference)
    rot_axis.normalize()
    angle = edge_vec.angleTo(axis)

    transform = adsk.core.Matrix3D.create()
    center = occ.physicalProperties.centerOfMass
    transform.setToRotation(angle, rot_axis, center)

    occ_t = occ.transform2
    occ_t.transformBy(transform)
    occ.transform2 = occ_t


def _normalize_orientation(value):
    if value is None:
        return "vertical"
    try:
        text = str(value).strip().lower()
    except Exception:
        return "vertical"
    if text == "horizontal":
        return "horizontal"
    return "vertical"


# How far (cm) the trim stays off a slope, besides the finishing pass's lead-in
# of a tenth of the cutter: its rapid moves must come down inside the trimmed slot.
SLOPE_CLEARANCE = 0.0381
SLOPE_STEPDOWN = "0.01 in"

_FEEDS = (
    "tool_spindleSpeed",
    "tool_rampSpindleSpeed",
    "tool_feedCutting",
    "tool_feedEntry",
    "tool_feedExit",
    "tool_feedTransition",
    "tool_feedRamp",
    "tool_feedPlunge",
)


def _drill_ranges(setup):
    """The hole diameters (cm) each of the setup's drills takes."""
    ranges = []
    for operation in setup.operations:
        if operation.strategy != "drill" or operation.name == "Suppress":
            continue
        low, high = (
            operation.parameters.itemByName(name).value.value
            for name in ("holeDiameterMinimum", "holeDiameterMaximum")
        )
        ranges.append((low, high))
    return ranges


def _set_heights(operation, depth):
    """Cut from the stock's top to `depth` cm below it."""
    for name, expression in (
        ("topHeight_mode", "'from stock top'"),
        ("topHeight_offset", "0 cm"),
        ("bottomHeight_mode", "'from stock top'"),
        ("bottomHeight_offset", f"-{depth} cm"),
    ):
        operation.parameters.itemByName(name).expression = expression


def _set_chains(operation, chains):
    """What a contour follows: [(edges, reverse)], each an open chain."""
    value = operation.parameters.itemByName("contours").value
    selections = value.getCurveSelections()
    selections.clear()
    for edges, reverse in chains:
        chain = selections.createNewChainSelection()
        chain.isOpen = True
        chain.isReverted = reverse
        chain.inputGeometry = edges
    value.applyCurveSelections(selections)


def _duplicate(setup, operation):
    """A copy of an operation in the same setup."""
    before = {op.operationId for op in setup.operations}
    if operation.duplicate():
        for copy in setup.operations:
            if copy.operationId not in before:
                return copy
    raise JobValidationError(f"Fusion couldn't copy {operation.name!r} for the tube's sloped end.")


def _finish_slopes(setup, trim, faces, depth):
    """Finish a wall's sloped ends in small steps with the trim's own cutter
    and feeds, touching only those faces. A plain 3D contour: Steep and Shallow
    needs the Manufacturing Extension, which lapses unless someone renews it."""
    entry = setup.operations.createInput("contour3d")
    entry.tool = trim.tool
    entry.displayName = "Sloped ends"
    operation = setup.operations.add(entry)
    parameters = operation.parameters
    for name in _FEEDS:
        source, target = trim.parameters.itemByName(name), parameters.itemByName(name)
        if source and target:
            target.expression = source.expression
    value = parameters.itemByName("checkSurfaceSelectionSets").value
    groups = value.getMachineAvoidGroups()
    for group in groups:
        group.machineMode = adsk.cam.MachiningMode.Avoid_MachiningMode
    slopes = groups.createNewMachineAvoidDirectSelectionGroup()
    slopes.machineMode = adsk.cam.MachiningMode.Machine_MachiningMode
    slopes.inputGeometry = faces
    value.applyMachineAvoidGroups(groups)
    for name, expression in (
        ("maximumStepdown", SLOPE_STEPDOWN),
        ("flatAreaMachining", "false"),
        ("useStockToLeave", "false"),
        # Go down at the cutting feed, never at rapid: on a long slope the
        # first steps come down on waste the trim left.
        ("highFeedrateMode", "'radial'"),
        ("highFeedrate", "tool_feedCutting"),
    ):
        parameters.itemByName(name).expression = expression
    _set_heights(operation, depth)


def handleTube(template_filename: str, orientation: str = None):
    app = adsk.core.Application.get()
    ui = app.userInterface
    doc = app.activeDocument

    if not doc:
        raise JobValidationError("No active document.")
        return

    products = doc.products
    design = adsk.fusion.Design.cast(products.itemByProductType("DesignProductType"))
    camWS = ui.workspaces.itemById("CAMEnvironment")

    root = design.rootComponent
    if root.occurrences.count < 1:
        raise JobValidationError("No occurrences found in the root component.")
        return

    # Using first occurrence (matches your add-in behavior)
    occ = root.occurrences.item(0)
    if occ.bRepBodies.count < 1:
        raise JobValidationError("First occurrence has no bodies.")
        return

    body = adsk.fusion.BRepBody.cast(occ.bRepBodies.item(0))
    if not body:
        raise JobValidationError("Failed to get body from the first occurrence.")
        return

    orientation_mode = _normalize_orientation(orientation)
    use_horizontal = orientation_mode == "horizontal"

    # Resolve template path relative to this script file.
    script_dir = os.path.dirname(__file__)
    template_path = os.path.join(script_dir, template_filename)
    if not os.path.exists(template_path):
        raise JobValidationError(f"CAM template not found:\n{template_path}")
        return

    tubesTemplateFile = adsk.cam.CAMTemplate.createFromFile(template_path)
    tubesTemplate = adsk.cam.CreateFromCAMTemplateInput.create()
    tubesTemplate.camTemplate = tubesTemplateFile

    from .TubeGeometry import prepare, direction, lines, end_cuts, slope_trims, undrilled_openings

    body, walls = prepare(occ)
    from ..workflows.templateTools import validate_template_tool_reach

    # The tube operations deliberately break through the measured wall by 0.125 cm.
    validate_template_tool_reach(
        template_path, (max(wall.thickness for wall in walls) + 0.125) / 2.54
    )
    expected_bounds = [bounds_signature(occ)]
    camWS.activate()
    cam = adsk.cam.CAM.cast(products.itemByProductType("CAMProductType"))
    box = body.boundingBox
    span = (box.minPoint.y, box.maxPoint.y)

    pointBox = [
        SetupWCSPoint.TOP_XMIN_YMIN.value,
        SetupWCSPoint.TOP_XMIN_YMIN.value,
        SetupWCSPoint.TOP_XMIN_YMIN.value,
        SetupWCSPoint.TOP_XMIN_YMIN.value,
    ]
    Xflip = [True, True, False, False]
    Yflip = [False, False, False, False]
    names = ["Top", "Right", "Bottom", "Left"]

    # ---- Build set-ups + apply template ----
    top = True
    for name1, flipX, flipY, boxPoint, wall in zip(
        names, Xflip, Yflip, pointBox, walls
    ):
        face = wall.face
        setupInput = cam.setups.createInput(0)
        setupInput.name = name1
        setup = cam.setups.add(setupInput)

        setup.stockMode = adsk.cam.SetupStockModes.RelativeBoxStock

        candidates = lines(face)
        good_one = max(
            (e for e in candidates if abs(direction(e).y) > 0.9999),
            key=lambda e: e.length,
        )
        extreme_edges = [e for e in candidates if abs(direction(e).y) < 0.0001]

        setup.parameters.itemByName("job_stockOffsetMode").expression = "'all'"
        setup.parameters.itemByName("job_stockOffsetSides").expression = "0 mm"
        setup.parameters.itemByName("job_stockOffsetTop").expression = "0 mm"

        setup.parameters.itemByName("wcs_orientation_mode").value.value = "axesXY"

        axis_x_edge = good_one if use_horizontal else extreme_edges[0]
        axis_y_edge = extreme_edges[0] if use_horizontal else good_one
        setup.parameters.itemByName("wcs_orientation_axisX").value.value = [axis_x_edge]
        setup.parameters.itemByName("wcs_orientation_axisY").value.value = [axis_y_edge]

        setup.parameters.itemByName("job_model").value.value = [occ]
        validate_cam_model_bounds(
            expected_bounds, [bounds_signature(model) for model in setup.models]
        )
        outward = {
            "Top": adsk.core.Vector3D.create(0, 0, 1),
            "Right": adsk.core.Vector3D.create(1, 0, 0),
            "Bottom": adsk.core.Vector3D.create(0, 0, -1),
            "Left": adsk.core.Vector3D.create(-1, 0, 0),
        }[name1]
        along = adsk.core.Vector3D.create(0, 1, 0)
        desired_x = along if use_horizontal else along.crossProduct(outward)
        desired_y = outward.crossProduct(along) if use_horizontal else along
        setup.parameters.itemByName("wcs_orientation_flipX").value.value = (
            direction(axis_x_edge).dotProduct(desired_x) < 0
        )
        setup.parameters.itemByName("wcs_orientation_flipY").value.value = (
            direction(axis_y_edge).dotProduct(desired_y) < 0
        )

        setup.parameters.itemByName("wcs_origin_boxPoint").value.value = boxPoint

        setup.createFromCAMTemplate2(tubesTemplate)

        offset = wall.thickness + 0.125
        openings = undrilled_openings(face, _drill_ranges(setup))
        # post-template operation tweaks (yours)
        for operation in list(setup.operations):
            if operation.strategy == "pocket2d":
                if not openings:
                    operation.isSuppressed = True
                    continue
                pocketSelection: adsk.cam.CadContours2dParameterValue = (
                    operation.parameters.itemByName("pockets").value
                )
                chains: adsk.cam.CurveSelections = pocketSelection.getCurveSelections()
                chains.clear()
                # The drills make the round holes; milling them again only
                # fails on the ones too small for the cutter to ramp into.
                for edges in openings:
                    chain = chains.createNewChainSelection()
                    chain.isOpen = False
                    chain.inputGeometry = edges
                pocketSelection.applyCurveSelections(chains)

            if operation.strategy in ("drill", "pocket2d"):
                _set_heights(operation, offset)

            elif operation.strategy == "contour2d":
                radius = operation.tool.parameters.itemByName("tool_diameter").value.value / 2
                ends = end_cuts(wall, outward, radius, span)
                if wall.slopes:
                    trims = slope_trims(wall, outward, (span[0] + span[1]) / 2, offset)
                    # Only the slopes' own trim stays clear of them.
                    rough = _duplicate(setup, operation) if ends else operation
                    _set_chains(rough, [([edge], reverse) for edge, reverse, _ in trims])
                    _set_heights(rough, offset)
                    # Cut the waste off just clear of the slope, so the
                    # finishing pass has only the wedge left on it to take.
                    clear = max(clearance for _, _, clearance in trims) + SLOPE_CLEARANCE + radius * 0.2
                    for parameter_name, expression in (
                        ("useStockToLeave", "true"),
                        ("stockToLeave", f"{clear} cm"),
                        ("verticalStockToLeave", "0 mm"),
                        # The slope's foot spans the cavity: go on through both side walls.
                        ("tangentialFragmentExtensionDistance", f"{wall.thickness} cm"),
                    ):
                        rough.parameters.itemByName(parameter_name).expression = expression
                    _finish_slopes(setup, rough, wall.slopes, offset)
                if ends:
                    _set_chains(operation, ends)
                _set_heights(operation, offset)

    cam.generateAllToolpaths(skipValid=False)
