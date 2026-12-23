import json
import os
import shutil
import adsk.core
import adsk.cam
import adsk.fusion
from ..config import FINAL_PATH, TOOLS_PATH
from ..commands.SetupGenerator import SetupGenerator
from ..commands.DeleteToolpaths import DeleteToolpaths
from ..commands.PocketPlan import choose_pocket_plan
from ..commands.ReliefDrills import add_relief_drills
from ..lib.phase_timer import PhaseTimer
from ..commands.NewNCProgram import export
from ..commands.SaveToDrop import save_to_drop
from ..commands.PlateGeometry import (
    apply_machining,
    validate,
    body_for,
    bounds,
    validate_layout,
    validate_true_shape_layout,
)
from ..lib.job_safety import (
    machining_plan,
    JobValidationError,
    TRUE_SHAPE_MODE,
    fingerprint,
    needs_pocket,
    positive,
)
from .safety import job_document, plate_inputs, import_plate, tooling
from .templateTools import (
    patch_cam_template_with_tool_libraries,
    _tool_diameter,
    _is_endmill_tool,
    _is_drill_tool,
    validate_template_tool_reach,
)
from .job_status import ensure_completion_response, send_job_error


def apply_choices(payload, rows, occurrences, geometry, libraries, guids, current, labels):
    """The website's answers for holes and corners the tools can't cut as
    drawn (payload.machining, by part id), applied to each copy of the part
    before CAM. Without any, nothing changes. Returns the relief holes cut,
    for drilling once the setup exists, or None if nothing changed."""
    choices = payload.get("machining") or {}
    if not choices:
        return None
    if not isinstance(choices, dict):
        raise JobValidationError("Machining choices are malformed. Queue this sheet again.")
    drills = {}
    for path in libraries:
        with open(path, encoding="utf8") as stream:
            for tool in json.load(stream).get("data", []):
                if tool.get("guid") in guids and _is_drill_tool(tool):
                    drills[tool["guid"]] = _tool_diameter(tool)
    def drill_size(tool):
        return drills.get(tool.get("tool_guid")) if isinstance(tool, dict) else None
    part_ids = [r["part_id"] for r in rows for _ in range(r["quantity"])]
    reliefs = None
    for index, part_id in enumerate(part_ids):
        plan = machining_plan(choices.get(str(part_id)), drill_size)
        label = labels.get(part_id, f"Part {part_id}")
        cut = apply_machining(occurrences[index], plan, label)
        if cut is not None:
            geometry[index] = validate(occurrences[index], current["thickness"], current["true_depth"])
            reliefs = (reliefs or []) + [dict(r, occurrence=occurrences[index], label=label) for r in cut]
    return reliefs


def start(data, session):
    try:
        payload = data["payload"]
        rows, current, hashes, labels = plate_inputs(payload, session)
        inputs = {"assignments": rows, "stock": current, "files": hashes}
        layout = payload.get("arrangement") or {}
        if (
            layout.get("version") != 1
            or layout.get("fingerprint") != fingerprint(inputs)
            or layout.get("inputs") != inputs
        ):
            raise JobValidationError(
                "The approved arrangement is missing or its inputs changed. Arrange this plate again."
            )
        with job_document(f"Plate{int(payload['plate_id'])}Job{int(data['id'])}"):
            timer = PhaseTimer(f"plate {int(payload['plate_id'])} job {int(data['id'])}")
            occurrences, geometry = import_plate(rows, current, labels)
            timer.mark("import parts")
            placements = layout.get("placements", [])
            if sorted(p["index"] for p in placements) != list(range(len(occurrences))):
                raise JobValidationError(
                    "Approved layout does not contain every part exactly once."
                )
            for p in placements:
                transform = adsk.core.Matrix3D.create()
                if not transform.setWithArray(p["transform"]):
                    raise JobValidationError("Invalid approved placement.")
                occurrences[p["index"]].transform2 = transform
                validate(
                    occurrences[p["index"]], current["thickness"], current["true_depth"]
                )
            if layout.get("mode") == TRUE_SHAPE_MODE:
                part_ids = [r["part_id"] for r in rows for _ in range(r["quantity"])]
                validate_true_shape_layout(
                    occurrences,
                    current["length"],
                    current["width"],
                    positive(layout["spacing"], "Part spacing"),
                    positive(layout.get("frame"), "Edge distance"),
                    [labels.get(pid, f"Part {pid}") for pid in part_ids],
                )
            else:
                validate_layout(
                    occurrences, current["length"], current["width"], layout["spacing"]
                )
            machine, libraries, guids = tooling(payload, session, current["material"])
            reliefs = apply_choices(payload, rows, occurrences, geometry, libraries, guids, current, labels)
            if reliefs is not None:
                timer.mark("apply machining choices")
            template = os.path.join(
                os.path.dirname(__file__), "../templates/Plates.f3dhsm-template"
            )
            patched = os.path.join(
                TOOLS_PATH, f"plate_job_{int(data['id'])}.f3dhsm-template"
            )
            info = patch_cam_template_with_tool_libraries(
                template,
                patched,
                libraries,
                material_name=current["material"],
                filter_guids=guids,
                pocket_plans=True,
            )
            if info["missing"]:
                raise JobValidationError(
                    "Required template tools are missing from the selected libraries."
                )
            validate_template_tool_reach(patched, current["true_depth"])
            timer.mark("validate and patch template")
            # Do not allow a selected cutter to violate the approved layout gap.
            drill_diameters = []
            for path in libraries:
                with open(path, encoding="utf8") as stream:
                    library = json.load(stream)
                for tool in library.get("data", []):
                    if tool.get("guid") in guids and _is_drill_tool(tool):
                        drill_diameters.append(_tool_diameter(tool))
                    if tool.get("guid") in guids and _is_endmill_tool(tool):
                        diameter = _tool_diameter(tool)
                        if diameter <= 0 or diameter + 0.01 > layout["spacing"] + 1e-8:
                            raise JobValidationError(
                                "Selected cutter exceeds the approved layout clearance. Use a smaller cutter or arrange with greater spacing."
                            )
            SetupGenerator(
                machine["name"],
                current["true_depth"],
                current["material"],
                current["thickness"],
                stock_length=current["length"],
                stock_width=current["width"],
                template_path=patched,
            )
            timer.mark("create setup")
            cam = adsk.cam.CAM.cast(
                adsk.core.Application.get().activeDocument.products.itemByProductType(
                    "CAMProductType"
                )
            )
            plan, plan_seconds = choose_pocket_plan(cam)
            timer.mark("generate and choose pocket plan")
            if reliefs:
                add_relief_drills(cam, reliefs)
                timer.mark("relief drilling")
            # With every hole drilled, an empty rest-machining pocket is complete.
            DeleteToolpaths(
                has_pockets=any(
                    needs_pocket(g["pocket_features"], drill_diameters) for g in geometry
                )
            )
            timer.mark("check toolpaths")
            name = f"plate_{int(payload['plate_id'])}_job_{int(data['id'])}"
            directory = os.path.join(FINAL_PATH, name)
            if os.path.exists(directory):
                shutil.rmtree(directory)
            manifest = export(name, payload["machine_id"])
            timer.mark("post-process NC")
            design = adsk.fusion.Design.cast(
                adsk.core.Application.get().activeDocument.products.itemByProductType(
                    "DesignProductType"
                )
            )
            options = design.exportManager.createFusionArchiveExportOptions(
                os.path.join(directory, "review.f3d")
            )
            if not design.exportManager.execute(options):
                raise JobValidationError("Could not export the Fusion review document.")
            save_to_drop(f"Plate{int(payload['plate_id'])}Job{int(data['id'])}")
            timer.mark("review file and drop folder")
            bundle = shutil.make_archive(directory, "zip", directory)
            with open(bundle, "rb") as stream:
                response = session.post(
                    session.base_url + "/api/jobs/complete",
                    files={
                        "data": (
                            None,
                            json.dumps(
                                {
                                    "review_required": True,
                                    "program_count": len(manifest),
                                    "total_machining_time": round(plan_seconds[plan]),
                                }
                            ),
                            "application/json",
                        ),
                        "file": (name + ".zip", stream, "application/zip"),
                    },
                    timeout=60,
                )
            ensure_completion_response(session, response, "Plate CAM completion")
            timer.finish()
            shutil.rmtree(directory)
            os.remove(bundle)
    except Exception as error:
        adsk.core.Application.get().log(str(error))
        send_job_error(session, error)
