import json
import os
import shutil
import adsk.core
import adsk.fusion
from ..config import INITIAL_PATH, TOOLS_PATH, FINAL_PATH
from ..commands.MultiImport import importFiles
from ..commands.PlateGeometry import body_for
from ..commands.HandleTube import handleTube
from ..commands.DeleteToolpaths import DeleteToolpaths
from ..commands.NewNCProgram import export
from ..commands.SaveToDrop import save_to_drop
from ..lib.job_safety import JobValidationError
from .safety import get_json, download, job_document, tooling
from .templateTools import patch_cam_template_with_tool_libraries
from .job_status import ensure_completion_response, send_job_error


def start(data, session):
    try:
        payload = data["payload"]
        tube = get_json(session, f"/api/boxTubes/{int(payload['box_tube_id'])}")
        material = payload.get("material")
        if not material:
            raise JobValidationError("Choose a tube material before CAM.")
        path = os.path.join(INITIAL_PATH, f"tube_{int(payload['box_tube_id'])}.step")
        download(tube["file"], path, step=True)
        with job_document(f"Tube{int(payload['box_tube_id'])}Job{int(data['id'])}"):
            importFiles([path], [1])
            occurrences = list(
                adsk.core.Application.get().activeProduct.rootComponent.allOccurrences
            )
            if len(occurrences) != 1:
                raise JobValidationError(
                    "Tube CAM requires one solid body without an assembly."
                )
            body = body_for(occurrences[0])
            planar = sum(
                f.geometry is not None
                and f.geometry.objectType == adsk.core.Plane.classType()
                for f in body.faces
            )
            if planar < 8:
                raise JobValidationError(
                    "Tube CAM requires a hollow rectangular tube with planar inside and outside walls."
                )
            machine, libraries, guids = tooling(payload, session, material, tube=True)
            template = os.path.join(
                os.path.dirname(__file__), "../templates/boxtubes.f3dhsm-template"
            )
            patched = os.path.join(
                TOOLS_PATH, f"tube_job_{int(data['id'])}.f3dhsm-template"
            )
            patch_cam_template_with_tool_libraries(
                template, patched, libraries, material_name=material, filter_guids=guids
            )
            handleTube(patched, payload.get("orientation", "vertical"))
            DeleteToolpaths()
            name = f"tube_{int(payload['box_tube_id'])}_job_{int(data['id'])}"
            directory = os.path.join(FINAL_PATH, name)
            if os.path.exists(directory):
                shutil.rmtree(directory)
            manifest = export(name, payload["machine_id"])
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
            save_to_drop(f"Tube{int(payload['box_tube_id'])}Job{int(data['id'])}")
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
                                }
                            ),
                            "application/json",
                        ),
                        "file": (name + ".zip", stream, "application/zip"),
                    },
                    timeout=60,
                )
            ensure_completion_response(session, response, "Tube CAM completion")
            shutil.rmtree(directory)
            os.remove(bundle)
    except Exception as error:
        adsk.core.Application.get().log(str(error))
        send_job_error(session, error)
