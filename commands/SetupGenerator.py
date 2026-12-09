import traceback
import adsk.core
import adsk.fusion
import adsk.cam
import os
from typing import Optional
from .PlateGeometry import validate, outer_outline_edges
from .PocketBoundary import bound_pockets_by_outlines
from ..lib.job_safety import JobValidationError, positive, validate_cam_model_bounds
from .CamGeometry import bounds_signature


def SetupGenerator(
    machine,
    truedepth,
    material,
    depth,
    *,
    stock_length,
    stock_width,
    template_path: Optional[str] = None,
):
    app = adsk.core.Application.get()
    ui = app.userInterface
    camWS: adsk.core.Workspace = ui.workspaces.itemById("FusionSolidEnvironment")
    camWS: adsk.core.Workspace = ui.workspaces.itemById("CAMEnvironment")
    comp: adsk.fusion.Component = app.activeProduct.rootComponent
    depth = positive(depth, "Nominal thickness")
    truedepth = positive(truedepth, "Actual stock thickness")
    occurances = []
    for occ in comp.allOccurrences:
        validate(occ, depth, truedepth)
        occurances.append(occ)
    if not occurances:
        raise JobValidationError("No valid plate bodies were imported.")
    app.log(str(len(occurances)) + " parts to setup")
    # Model the entered sheet exactly. Relative-box stock silently shrinks to
    # occupied parts and moves the stock-based work origin on sparse layouts.
    length = positive(stock_length, "Stock length") * 2.54
    width = positive(stock_width, "Stock width") * 2.54
    height = truedepth * 2.54
    box = adsk.core.OrientedBoundingBox3D.create(
        adsk.core.Point3D.create(40 + length / 2, width / 2, height / 2),
        adsk.core.Vector3D.create(1, 0, 0),
        adsk.core.Vector3D.create(0, 1, 0),
        length,
        width,
        height,
    )
    solid = adsk.fusion.TemporaryBRepManager.get().createBox(box)
    design = adsk.fusion.Design.cast(
        app.activeDocument.products.itemByProductType("DesignProductType")
    )
    if design.designType == adsk.fusion.DesignTypes.ParametricDesignType:
        feature = comp.features.baseFeatures.add()
        feature.startEdit()
        try:
            stock_body = comp.bRepBodies.add(solid, feature)
        finally:
            feature.finishEdit()
    else:
        stock_body = comp.bRepBodies.add(solid)
    stock_body.name = "AutoCAM stock - verify actual sheet dimensions"
    stock_body.isLightBulbOn = False
    expected_bounds = [bounds_signature(occ) for occ in occurances]
    camWS.activate()
    cam = adsk.cam.CAM.cast(
        app.activeDocument.products.itemByProductType("CAMProductType")
    )
    setupInput = cam.setups.createInput(0)
    setupInput.name = "Setup"
    setupInput.models = occurances
    setupInput.stockSolids = [stock_body]
    setup = cam.setups.add(setupInput)
    setup.parameters.itemByName("job_model").value.value = occurances
    validate_cam_model_bounds(
        expected_bounds, [bounds_signature(model) for model in setup.models]
    )
    setup.parameters.itemByName("wcs_orientation_mode").expression = "'axesXY'"
    setup.parameters.itemByName("wcs_orientation_axisX").value.value = [
        comp.yConstructionAxis
    ]
    setup.parameters.itemByName("wcs_orientation_axisY").value.value = [
        comp.xConstructionAxis
    ]
    setup.parameters.itemByName("wcs_orientation_flipX").value.value = True
    setup.parameters.itemByName("wcs_origin_boxPoint").expression = "'top 1'"
    baseDir = os.path.dirname(os.path.realpath(__file__))
    # machine is Swift and IQ, material is Aluminum and Polycarb
    if template_path:
        absolutePath = template_path
    else:
        candidates = []
        if machine == "Swift" and material == "AL 6061":
            candidates.append(
                os.path.join(baseDir, "../templates/AluminumSwift.f3dhsm-template")
            )
        elif machine == "Swift" and material == "Polycarb":
            candidates.append(
                os.path.join(baseDir, "../templates/PolycarbSwift.f3dhsm-template")
            )
        elif machine == "IQ" and material == "Polycarb":
            candidates.append(
                os.path.join(baseDir, "../templates/PolycarbIQ.f3dhsm-template")
            )
        elif machine == "IQ" and material == "AL 6061":
            candidates.append(
                os.path.join(baseDir, "../templates/AluminumIQ.f3dhsm-template")
            )

        # Fallback to the generic plate template included with this add-in.
        candidates.append(os.path.join(baseDir, "../templates/Plates.f3dhsm-template"))
        absolutePath = None
        for candidate in candidates:
            if os.path.exists(candidate):
                absolutePath = candidate
                break
        if absolutePath is None:
            raise FileNotFoundError("No CAM template file found.")
    TemplateFile = adsk.cam.CAMTemplate.createFromFile(absolutePath)
    template = adsk.cam.CreateFromCAMTemplateInput.create()
    template.camTemplate = TemplateFile
    setup.createFromCAMTemplate2(template)
    bound_pockets_by_outlines(
        list(setup.operations), [outer_outline_edges(occ) for occ in occurances]
    )
    cam.generateAllToolpaths(skipValid=False)
