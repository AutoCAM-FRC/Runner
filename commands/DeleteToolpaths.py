"""Bound generation time and reject invalid operations instead of hiding failures."""

import time
import adsk.core
import adsk.cam
from ..lib.job_safety import JobValidationError
from ..workflows.templateTools import POCKET_REST, POCKET_ROUGH


def waitForGeneration(setup, waitforcontour=False, timeout=300):
    deadline = time.monotonic() + timeout
    while any(op.isGenerating for op in setup.operations):
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Toolpath generation exceeded five minutes. Review the job in Fusion."
            )
        adsk.doEvents()
        time.sleep(0.1)


# Notes Fusion attaches to a valid toolpath that need no review.
BENIGN_WARNINGS = ("lifting retract height to safe height.",)


# A rough pass may skip pockets too tight for its cutter: the rest pass after it
# clears them with the smallest cutter, and fails the job itself if it cannot.
LEFT_FOR_REST_PASS = "too small to be reached with given ramping constraints"


def real_warning(op):
    """The operation's warning without the notes that need no review."""
    rough = str(op.name).startswith(POCKET_ROUGH)
    return "\n".join(
        line for line in str(op.warning or "").splitlines()
        if line.strip()
        and line.strip().lower() not in BENIGN_WARNINGS
        and not (rough and LEFT_FOR_REST_PASS in line.lower())
    )


def is_empty_drill(op):
    warning = str(op.warning or "").lower()
    return op.strategy == "drill" and not op.error and "no holes to drill" in warning


def _optional_and_empty(op, has_pockets):
    """Operations that may be dropped: the helper, drills with no matching
    holes, and pockets on plates with nothing left for them (no pockets, and
    every hole matched by a drill). Any other failed operation may be missing
    machining and must never disappear."""
    if op.name == "Suppress":
        return True
    if is_empty_drill(op):
        return True
    warning = str(op.warning or "").lower()
    # Fusion reports an empty pocket as an error or a warning.
    message = warning + str(op.error or "").lower()
    if op.name.startswith(POCKET_REST) and "empty" in message:
        # The rough pass before it already reached everything.
        return True
    return (not has_pockets and op.strategy in ("pocket_new", "pocket_clearing")
            and "empty" in message)


def DeleteToolpaths(*, has_pockets=True):
    cam = adsk.cam.CAM.cast(
        adsk.core.Application.get().activeDocument.products.itemByProductType(
            "CAMProductType"
        )
    )
    suppressed = 0
    for setup in cam.setups:
        waitForGeneration(setup, True)
        for op in list(setup.operations):
            if _optional_and_empty(op, has_pockets):
                op.isSuppressed = True
                suppressed += 1
    if suppressed:
        # Rest-machining operations after a suppressed one are now out of date,
        # so regenerate whatever is no longer valid.
        cam.generateAllToolpaths(skipValid=True)
    count = 0
    for setup in cam.setups:
        waitForGeneration(setup, True)
        for op in list(setup.operations):
            if op.isSuppressed:
                continue
            # A rest-machining pocket only goes empty once the drills before it
            # are final, which can be after the regeneration above.
            if _optional_and_empty(op, has_pockets):
                op.isSuppressed = True
                continue
            warning = real_warning(op)
            error = str(op.error or "")
            if (
                not op.isToolpathValid
                or not op.hasToolpath
                or op.hasError
                or warning
                or error
            ):
                guidance = "Correct the reported geometry/tooling issue in Fusion and regenerate."
                if op.strategy in ("pocket_new", "pocket2d", "pocket_clearing") and (
                    "empty" in (error + warning).lower()
                    or "too small" in (error + warning).lower()
                ):
                    guidance = (
                        "A pocket or hole may be too small for this cutter and its ramp entry. "
                        "Select a smaller end mill or review the ramp settings and feature coverage in Fusion. "
                        "Automatic CAM will not assume an empty operation is complete."
                    )
                state = f"(valid={op.isToolpathValid}, has toolpath={op.hasToolpath})"
                raise JobValidationError(
                    f"Toolpath {op.name!r} needs review: {error or warning or 'invalid toolpath ' + state} {guidance}"
                )
            count += 1
    if not count:
        raise JobValidationError("No valid cutting operations were generated.")
