"""Bound generation time and reject invalid operations instead of hiding failures."""

import time
import adsk.core
import adsk.cam
from ..lib.job_safety import JobValidationError


def waitForGeneration(setup, waitforcontour=False, timeout=300):
    deadline = time.monotonic() + timeout
    while any(op.isGenerating for op in setup.operations):
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Toolpath generation exceeded five minutes. Review the job in Fusion."
            )
        adsk.doEvents()
        time.sleep(0.1)


def DeleteToolpaths(*, has_pockets=True):
    cam = adsk.cam.CAM.cast(
        adsk.core.Application.get().activeDocument.products.itemByProductType(
            "CAMProductType"
        )
    )
    count = 0
    for setup in cam.setups:
        waitForGeneration(setup, True)
        for op in list(setup.operations):
            if op.name == "Suppress":
                op.isSuppressed = True
                continue
            warning = str(op.warning or "")
            error = str(op.error or "")
            # A template drill operation with no holes is optional. Other failed
            # operations may represent missing machining and must never disappear.
            if (
                op.strategy == "drill"
                and not error
                and "no holes to drill" in warning.lower()
            ):
                op.isSuppressed = True
                continue
            if (
                not has_pockets
                and op.strategy in ("pocket_new", "pocket_clearing")
                and "empty" in warning.lower()
            ):
                op.isSuppressed = True
                continue
            if (
                not op.isToolpathValid
                or not op.hasToolpath
                or op.hasError
                or warning
                or error
            ):
                raise JobValidationError(
                    f"Toolpath {op.name!r} needs review: {error or warning or 'invalid toolpath'}"
                )
            count += 1
    if not count:
        raise JobValidationError("No valid cutting operations were generated.")
