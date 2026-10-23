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

    from .TubeGeometry import prepare, direction, lines

    body, walls = prepare(occ)
    from ..workflows.templateTools import validate_template_tool_reach

    # The tube operations deliberately break through the measured wall by 0.125 cm.
    validate_template_tool_reach(
        template_path, (max(thickness for _, thickness in walls) + 0.125) / 2.54
    )
    expected_bounds = [bounds_signature(occ)]
    camWS.activate()
    cam = adsk.cam.CAM.cast(products.itemByProductType("CAMProductType"))
    ordered_faces = [face for face, thickness in walls]
    wall_depths = {face.entityToken: thickness for face, thickness in walls}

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
    for name1, flipX, flipY, boxPoint, face in zip(
        names, Xflip, Yflip, pointBox, ordered_faces
    ):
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

        # post-template operation tweaks (yours)
        for operation in setup.operations:
            offset = wall_depths[face.entityToken] + 0.125

            if operation.strategy == "pocket2d":
                pocketSelection: adsk.cam.CadContours2dParameterValue = (
                    operation.parameters.itemByName("pockets").value
                )
                chains: adsk.cam.CurveSelections = pocketSelection.getCurveSelections()
                chains.clear()
                chain = chains.createNewFaceContourSelection()
                chain.inputGeometry = [face]
                pocketSelection.applyCurveSelections(chains)

            if operation.strategy in ("drill", "pocket2d"):
                operation.parameters.itemByName(
                    "topHeight_mode"
                ).value.value = "from stock top"
                operation.parameters.itemByName("topHeight_offset").expression = "0 cm"
                operation.parameters.itemByName(
                    "bottomHeight_mode"
                ).value.value = "from stock top"
                operation.parameters.itemByName(
                    "bottomHeight_offset"
                ).expression = f"-{offset} cm"

            elif operation.strategy == "contour2d":
                max_distance = 0
                edgeMax = None
                for edge in extreme_edges:
                    curve: adsk.core.Line3D = edge.geometry
                    if curve.objectType != adsk.core.Line3D.classType():
                        continue
                    p_end = curve.evaluator.getParameterAtPoint(curve.endPoint)[1]
                    p_start = curve.evaluator.getParameterAtPoint(curve.startPoint)[1]
                    p = p_end if p_end > p_start else p_start
                    if p > max_distance:
                        max_distance = p
                        edgeMax = edge

                if edgeMax:
                    parameter: adsk.cam.CadContours2dParameterValue = (
                        operation.parameters.itemByName("contours").value
                    )
                    selection: adsk.cam.CurveSelections = parameter.getCurveSelections()
                    selection.clear()
                    chain = selection.createNewChainSelection()
                    chain.isOpen = True
                    chain.isReverted = True if name1 in ("Top", "Right") else False
                    chain.inputGeometry = [edgeMax]
                    parameter.applyCurveSelections(selection)

                operation.parameters.itemByName(
                    "topHeight_mode"
                ).value.value = "from stock top"
                operation.parameters.itemByName("topHeight_offset").expression = "0 cm"
                operation.parameters.itemByName(
                    "bottomHeight_mode"
                ).value.value = "from stock top"
                operation.parameters.itemByName(
                    "bottomHeight_offset"
                ).expression = f"-{offset} cm"

    cam.generateAllToolpaths(skipValid=False)
