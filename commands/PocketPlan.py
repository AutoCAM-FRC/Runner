"""Keep whichever plate pocket plan finishes the plate sooner.

The template offers two plans: the smallest end mill clears every pocket, or
the contour's larger end mill roughs and the smallest clears only what it
could not reach. The split cuts faster but adds two bit swaps (large, small,
large again for the contour), so each plan is generated on its own and timed
with Fusion's estimate plus a fixed time per swap.
"""

import adsk.core
import adsk.cam
from ..workflows.templateTools import POCKET_SINGLE, POCKET_ROUGH, POCKET_REST
from .DeleteToolpaths import waitForGeneration, is_empty_drill

TOOL_CHANGE_S = 120
FEED_SCALE_PERCENT = 100
RAPID_FEED_CM_PER_MIN = 2540  # 1000 in/min; rapids barely differ between plans
MIN_SAVING_S = 1


def role(name):
    if name.startswith(POCKET_SINGLE):
        return "single"
    if name.startswith((POCKET_ROUGH, POCKET_REST)):
        return "split"
    return None


def tool_runs(keys):
    """Bit loads for operations run in this order: one per run of one tool."""
    return sum(1 for i, key in enumerate(keys) if i == 0 or key != keys[i - 1])


def plan_seconds(ops):
    """ops: (tool key, estimated seconds) for each operation that cuts, in order."""
    return sum(seconds for _, seconds in ops) + TOOL_CHANGE_S * tool_runs(
        [key for key, _ in ops]
    )


def choose(single_s, split_s):
    return "split" if split_s < single_s - MIN_SAVING_S else "single"


def _tool_key(op):
    parameters = op.tool.parameters
    return (
        parameters.itemByName("tool_type").value.value,
        round(parameters.itemByName("tool_diameter").value.value, 5),
    )


def _activate(operations, plan):
    for op in operations:
        kind = role(op.name)
        if kind is not None:
            op.isSuppressed = kind != plan


def _generate_in_order(cam, setup):
    """Regenerate one operation at a time, in setup order. Generating them all
    at once lets a rest-machining pocket read the earlier operations while they
    are still regenerating, and Fusion then fails to build the rest material
    and silently recuts everything."""
    for op in setup.operations:
        if op.isSuppressed:
            continue
        cam.generateToolpath(op)
        waitForGeneration(setup)


def _estimate(cam, setup):
    _generate_in_order(cam, setup)
    ops = []
    for op in setup.operations:
        if op.isSuppressed or not op.hasToolpath:
            continue
        time = cam.getMachiningTime(op, FEED_SCALE_PERCENT, RAPID_FEED_CM_PER_MIN, 0)
        ops.append((_tool_key(op), time.machiningTime))
    return plan_seconds(ops)


def _suppress_empty_drills(cam, setup):
    """Fusion cannot build rest material while a drill that found no holes is
    active, and every pocket would then recut what the drills already cut."""
    _generate_in_order(cam, setup)
    for op in setup.operations:
        if is_empty_drill(op):
            op.isSuppressed = True


def choose_pocket_plan(cam):
    """Leave only the faster plan active. Returns (chosen plan, seconds by plan)."""
    setup = cam.setups.item(0)
    _suppress_empty_drills(cam, setup)
    operations = list(setup.operations)
    if not any(role(op.name) == "split" for op in operations):
        _activate(operations, "single")
        return "single", {"single": _estimate(cam, setup)}
    _activate(operations, "split")
    times = {"split": _estimate(cam, setup)}
    _activate(operations, "single")
    times["single"] = _estimate(cam, setup)
    chosen = choose(times["single"], times["split"])
    if chosen == "split":
        _activate(operations, "split")
        _estimate(cam, setup)
    adsk.core.Application.get().log(f"Pocket plan {chosen}; estimated seconds {times}")
    return chosen, times
