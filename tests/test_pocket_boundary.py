"""Plate pockets are bounded by each part's outer outline, never the stock box."""

import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONTOURS = "CadContours2dParameterValue"


class Chain:
    def __init__(self):
        self.inputGeometry = []


class Selections:
    def __init__(self):
        self.chains = ["stale"]

    def clear(self):
        self.chains = []

    def createNewChainSelection(self):
        self.chains.append(Chain())
        return self.chains[-1]


class Contours:
    objectType = CONTOURS

    def __init__(self):
        self.applied = None

    def getCurveSelections(self):
        return Selections()

    def applyCurveSelections(self, selections):
        self.applied = selections


class Parameter:
    def __init__(self, name, value=None, expression=""):
        self.name, self.value, self.expression = name, value, expression


class Parameters:
    def __init__(self, items):
        self.items = items
        self.count = len(items)

    def item(self, i):
        return self.items[i]

    def itemByName(self, name):
        return next((p for p in self.items if p.name == name), None)


class Op:
    def __init__(self, name, strategy, boundary=True):
        self.name, self.strategy = name, strategy
        items = [Parameter("boundaryMode", expression="'bounding-box'")]
        if boundary:
            items.append(Parameter("machiningBoundarySel", Contours()))
        self.parameters = Parameters(items)


def load():
    adsk = types.ModuleType("adsk")
    adsk.cam = types.SimpleNamespace(
        CadContours2dParameterValue=types.SimpleNamespace(classType=lambda: CONTOURS))
    adsk.core = types.SimpleNamespace()
    pkg = types.ModuleType("addin"); pkg.__path__ = [str(ROOT)]
    lib = types.ModuleType("addin.lib"); lib.__path__ = [str(ROOT / "lib")]
    commands = types.ModuleType("addin.commands"); commands.__path__ = [str(ROOT / "commands")]
    sys.modules.update({"adsk": adsk, "adsk.core": adsk.core, "adsk.cam": adsk.cam,
                        "addin": pkg, "addin.lib": lib, "addin.commands": commands})
    spec = importlib.util.spec_from_file_location(
        "addin.commands.PocketBoundary", ROOT / "commands" / "PocketBoundary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PocketBoundaryTests(unittest.TestCase):
    def test_pocket_is_bounded_by_one_outline_per_part(self):
        module = load()
        pocket, contour = Op("Pocket 1", "pocket_clearing"), Op("2D Contour2", "contour2d")
        outlines = [["a1", "a2"], ["b1"]]
        module.bound_pockets_by_outlines([pocket, contour], outlines)
        self.assertEqual(pocket.parameters.itemByName("boundaryMode").expression, "'selection'")
        applied = pocket.parameters.itemByName("machiningBoundarySel").value.applied
        self.assertEqual([c.inputGeometry for c in applied.chains], outlines)
        self.assertEqual(contour.parameters.itemByName("boundaryMode").expression, "'bounding-box'")
        self.assertIsNone(contour.parameters.itemByName("machiningBoundarySel").value.applied)

    def test_missing_boundary_selection_fails_with_the_real_parameter_names(self):
        module = load()
        with self.assertRaisesRegex(module.JobValidationError, r"Pocket 1.*boundaryMode"):
            module.bound_pockets_by_outlines([Op("Pocket 1", "pocket_new", boundary=False)], [["a"]])


if __name__ == "__main__":
    unittest.main()
