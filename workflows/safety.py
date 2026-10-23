import contextlib
import hashlib
import json
import os
import pathlib
import tempfile
import adsk.core
import adsk.fusion
from ..config import BASE_URL, INITIAL_PATH, TOOLS_PATH
import requests
from ..lib.job_safety import JobValidationError, assignments, stock
from ..commands.MultiImport import importFiles
from ..commands.PlateGeometry import orient, validate


def get_json(session, endpoint):
    response = session.get(BASE_URL + endpoint, timeout=30)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise JobValidationError(f"Invalid response for {endpoint}.")
    return result


def download(url, path, *, step=False):
    # Never send the API bearer token to object storage, and never reuse cached bytes.
    response = requests.get(url, timeout=(10, 60))
    response.raise_for_status()
    content = response.content
    if not content or len(content) > 100 * 1024 * 1024:
        raise JobValidationError("Asset is empty or larger than 100 MiB.")
    if step and b"ISO-10303-21" not in content[:4096]:
        raise JobValidationError(
            "Upload is not a STEP solid model. Export a .step/.stp file."
        )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
    return hashlib.sha256(content).hexdigest()


@contextlib.contextmanager
def job_document():
    app = adsk.core.Application.get()
    original = app.activeDocument
    app.userInterface.workspaces.itemById("FusionSolidEnvironment").activate()
    doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    try:
        doc.activate()
        # Imported geometry and placements belong to this disposable job. In
        # parametric documents Fusion can build its CAM model from pre-move
        # occurrence positions even after capturing a position snapshot.
        design = adsk.fusion.Design.cast(
            doc.products.itemByProductType("DesignProductType")
        )
        design.designType = adsk.fusion.DesignTypes.DirectDesignType
        yield doc
    finally:
        # Only documents created by this job are disposable.
        doc.close(False)
        if original:
            original.activate()


def plate_inputs(payload, session):
    rows = assignments(payload)
    plate = get_json(session, f"/api/plates/{int(payload['plate_id'])}")
    current = stock(plate)
    if payload.get("stock") != current:
        raise JobValidationError(
            "Plate settings changed after this job was queued. Arrange again."
        )
    hashes = {}
    for row in rows:
        pid = row["part_id"]
        part = get_json(session, f"/api/parts/{pid}")
        hashes[str(pid)] = download(
            part["file"], os.path.join(INITIAL_PATH, f"{pid}.step"), step=True
        )
    return rows, current, hashes


def import_plate(rows, current):
    importFiles(
        [os.path.join(INITIAL_PATH, f"{r['part_id']}.step") for r in rows],
        [r["quantity"] for r in rows],
    )
    app = adsk.core.Application.get()
    occurrences = list(app.activeProduct.rootComponent.allOccurrences)
    expected = sum(r["quantity"] for r in rows)
    if len(occurrences) != expected:
        raise JobValidationError(
            "STEP import contains an assembly or missing bodies. Export one solid per part."
        )
    geometry = []
    for occ in occurrences:
        orient(occ)
        geometry.append(validate(occ, current["thickness"], current["true_depth"]))
    return occurrences, geometry


def tooling(payload, session, material_name, *, tube=False):
    machine_id = int(payload["machine_id"])
    machine = get_json(session, f"/api/machines/{machine_id}")
    if not machine.get("can_run_box_tubes" if tube else "can_run_plates"):
        raise JobValidationError("Selected machine does not support this job type.")
    os.makedirs(TOOLS_PATH, exist_ok=True)
    download(machine["file"], os.path.join(TOOLS_PATH, f"machine_{machine_id}.cps"))
    ids = payload.get("tool_ids")
    if not isinstance(ids, list) or not ids:
        raise JobValidationError("Select at least one tool library.")
    libraries = []
    for tool_id in sorted(set(ids)):
        info = get_json(session, f"/api/tools/{int(tool_id)}")
        if machine_id not in info.get("machine_ids", []):
            raise JobValidationError(
                "Tool library is not compatible with the selected machine."
            )
        if payload.get("material_id") not in info.get("material_ids", []):
            raise JobValidationError(
                "Tool library is no longer approved for the queued material. Queue this job again after updating WebUI."
            )
        path = os.path.join(TOOLS_PATH, f"{int(tool_id)}.json")
        download(info["file"], path)
        with open(path, encoding="utf8") as stream:
            library = json.load(stream)
        available = {tool.get("guid") for tool in library.get("data", [])}
        requested = {
            item["tool_guid"]
            for item in payload.get("tool_items", [])
            if item.get("tool_id") == tool_id
        }
        if not requested or not requested <= available:
            raise JobValidationError(
                "A selected tool is missing from its library. Choose tools again."
            )
        libraries.append(path)
    guids = {item["tool_guid"] for item in payload.get("tool_items", [])}
    if not guids:
        raise JobValidationError("Choose specific tools before generating CAM.")
    return machine, libraries, guids
