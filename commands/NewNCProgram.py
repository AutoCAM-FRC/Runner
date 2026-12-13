"""Export every validated operation once; incomplete bundles are never successful."""

import hashlib
import json
import os
import re
import adsk.core
import adsk.cam
from ..config import TOOLS_PATH, FINAL_PATH
from ..lib.job_safety import JobValidationError
from .DeleteToolpaths import real_warning


def export(name, machine):
    cam = adsk.cam.CAM.cast(
        adsk.core.Application.get().activeDocument.products.itemByProductType(
            "CAMProductType"
        )
    )
    post = os.path.join(TOOLS_PATH, f"machine_{int(machine)}.cps")
    if not os.path.isfile(post):
        raise JobValidationError("Machine post processor is missing.")
    directory = os.path.join(FINAL_PATH, str(name))
    os.makedirs(directory, exist_ok=True)
    if os.listdir(directory):
        raise JobValidationError("Export directory must be empty for this job.")
    manifest = []
    for si, setup in enumerate(cam.setups):
        for oi, operation in enumerate(setup.operations):
            if operation.name == "Suppress" or operation.isSuppressed:
                continue
            if (
                operation.isGenerating
                or not operation.isToolpathValid
                or not operation.hasToolpath
                or operation.hasError
                or str(operation.error or "")
                or real_warning(operation)
            ):
                raise JobValidationError(
                    f"Cannot export unverified operation {operation.name!r}."
                )
            label = (
                re.sub(r"[^A-Za-z0-9_-]+", "_", operation.name).strip("_")[:40]
                or "operation"
            )
            stem = f"s{si + 1:02d}_op{oi + 1:03d}_{label}"
            before = set(os.listdir(directory))
            request = adsk.cam.PostProcessInput.create(
                stem, post, directory, adsk.cam.PostOutputUnitOptions.MillimetersOutput
            )
            request.isOpenInEditor = False
            if cam.postProcess(operation, request) is False:
                raise JobValidationError(f"Post processor rejected {operation.name!r}.")
            files = set(os.listdir(directory)) - before
            output = [
                f
                for f in files
                if os.path.splitext(f)[0] == stem
                and os.path.splitext(f)[1].lower()
                not in (".log", ".err", ".json", ".xml", ".html")
                and os.path.getsize(os.path.join(directory, f)) > 0
            ]
            if not output:
                raise JobValidationError(
                    f"No nonempty NC output for {operation.name!r}."
                )
            for filename in output:
                with open(os.path.join(directory, filename), "rb") as stream:
                    digest = hashlib.sha256(stream.read()).hexdigest()
                manifest.append(
                    {
                        "setup": setup.name,
                        "operation": operation.name,
                        "file": filename,
                        "sha256": digest,
                    }
                )
    if not manifest:
        raise JobValidationError("No NC programs were exported.")
    with open(os.path.join(directory, "manifest.json"), "w", encoding="utf8") as stream:
        json.dump(
            {
                "version": 1,
                "review_required": True,
                "verification": "toolpath/export checks only; machine simulation and workholding review required",
                "programs": manifest,
            },
            stream,
            indent=2,
        )
    return manifest
