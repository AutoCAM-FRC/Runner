"""DeleteToolpaths with a stubbed Fusion: which operations may be dropped."""

import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Op:
    def __init__(self, name, strategy, warning="", error="", after_regen=None):
        self.name, self.strategy = name, strategy
        self.warning, self.error = warning, error
        self.after_regen = after_regen
        self.isSuppressed = False
        self.isGenerating = False
        self.isToolpathValid = True
        self.hasToolpath = True

    @property
    def hasError(self):
        return bool(self.error)


class Cam:
    def __init__(self, ops):
        self.setups = [types.SimpleNamespace(operations=ops)]

    def generateAllToolpaths(self, skipValid=True):
        for op in self.setups[0].operations:
            if op.after_regen and not op.isSuppressed:
                op.warning, op.error = op.after_regen
                op.hasToolpath = False


def load(cam):
    adsk = types.ModuleType("adsk")
    adsk.doEvents = lambda: None
    adsk.core = types.SimpleNamespace(Application=types.SimpleNamespace(
        get=lambda: types.SimpleNamespace(activeDocument=types.SimpleNamespace(
            products=types.SimpleNamespace(itemByProductType=lambda _: cam))))) 
    adsk.cam = types.SimpleNamespace(CAM=types.SimpleNamespace(cast=lambda c: c))
    pkg = types.ModuleType("addin"); pkg.__path__ = [str(ROOT)]
    lib = types.ModuleType("addin.lib"); lib.__path__ = [str(ROOT / "lib")]
    commands = types.ModuleType("addin.commands"); commands.__path__ = [str(ROOT / "commands")]
    workflows = types.ModuleType("addin.workflows"); workflows.__path__ = [str(ROOT / "workflows")]
    sys.modules.update({"adsk": adsk, "adsk.core": adsk.core, "adsk.cam": adsk.cam,
                        "addin": pkg, "addin.lib": lib, "addin.commands": commands,
                        "addin.workflows": workflows})
    spec = importlib.util.spec_from_file_location(
        "addin.commands.DeleteToolpaths", ROOT / "commands" / "DeleteToolpaths.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EMPTY = ("", "Toolpath is empty. Try checking the rest machining.")


class DeleteToolpathsTests(unittest.TestCase):
    def ops(self):
        return [
            Op("Drill #F", "drill", warning="No holes to drill.\n"),
            Op("Drill #9", "drill"),
            Op("Pocket 1", "pocket_clearing", after_regen=EMPTY),
            Op("2D Contour2", "contour2d"),
        ]

    def test_pocket_emptied_by_drills_is_dropped_when_no_pocket_is_needed(self):
        ops = self.ops()
        load(Cam(ops)).DeleteToolpaths(has_pockets=False)
        self.assertEqual([o.name for o in ops if o.isSuppressed], ["Drill #F", "Pocket 1"])

    def test_empty_pocket_still_fails_when_a_feature_needs_it(self):
        module = load(Cam(self.ops()))
        with self.assertRaisesRegex(module.JobValidationError, "Pocket 1"):
            module.DeleteToolpaths(has_pockets=True)

    def test_empty_rest_pass_is_dropped_when_the_rough_pass_reached_everything(self):
        ops = [Op("Pocket rough (0.244)", "pocket_clearing"),
               Op("Pocket rest (0.125)", "pocket_clearing", after_regen=EMPTY),
               Op("2D Contour2", "contour2d")]
        ops[1].warning, ops[1].hasToolpath = EMPTY[1], False
        load(Cam(ops)).DeleteToolpaths(has_pockets=True)
        self.assertEqual([o.name for o in ops if o.isSuppressed], ["Pocket rest (0.125)"])

    def test_retract_height_note_is_not_a_failure(self):
        ops = self.ops()
        ops[3].warning = "Lifting retract height to safe height.\n"
        load(Cam(ops)).DeleteToolpaths(has_pockets=False)

    def test_retract_note_does_not_hide_a_real_warning(self):
        ops = self.ops()
        ops[3].warning = "Lifting retract height to safe height.\nGouge detected.\n"
        module = load(Cam(ops))
        with self.assertRaisesRegex(module.JobValidationError, "Gouge"):
            module.DeleteToolpaths(has_pockets=False)

    def test_empty_contour_is_never_dropped(self):
        ops = self.ops()
        ops[3].after_regen = EMPTY
        module = load(Cam(ops))
        with self.assertRaisesRegex(module.JobValidationError, "Contour2"):
            module.DeleteToolpaths(has_pockets=False)

    def test_rough_pass_may_leave_tight_pockets_for_the_rest_pass(self):
        ops = [Op("Pocket rough (0.244)", "pocket_clearing", warning=RAMP),
               Op("Pocket rest (0.125)", "pocket_clearing"),
               Op("2D Contour2", "contour2d")]
        load(Cam(ops)).DeleteToolpaths(has_pockets=True)
        self.assertFalse(any(o.isSuppressed for o in ops))

    def test_a_tight_pocket_the_finishing_cutter_cannot_reach_still_fails(self):
        for name in ("Pocket rest (0.125)", "Pocket 1 (0.125)"):
            ops = [Op(name, "pocket_clearing", warning=RAMP), Op("2D Contour2", "contour2d")]
            module = load(Cam(ops))
            with self.assertRaisesRegex(module.JobValidationError, "too small"):
                module.DeleteToolpaths(has_pockets=True)


RAMP = ("One or more pockets were not machined because they are too small to be "
        "reached with given ramping constraints!\n")

if __name__ == "__main__":
    unittest.main()
