"""A curved wall swept straight up passes; tapered or rounded faces do not."""
import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load():
    adsk = types.ModuleType("adsk")
    pt = lambda x, y: types.SimpleNamespace(x=x, y=y)
    adsk.core = types.SimpleNamespace(Point2D=types.SimpleNamespace(create=pt))
    adsk.fusion = types.SimpleNamespace()
    sys.modules.update({"adsk": adsk, "adsk.core": adsk.core, "adsk.fusion": adsk.fusion})
    for name in ("addin", "addin.lib", "addin.commands"):
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.partition(".")[2])] if "." in name else [str(ROOT)]
        sys.modules[name] = package
    for name in ("job_safety",):
        spec = importlib.util.spec_from_file_location(f"addin.lib.{name}", ROOT / "lib" / f"{name}.py")
        module = importlib.util.module_from_spec(spec); sys.modules[spec.name] = module; spec.loader.exec_module(module)
    spec = importlib.util.spec_from_file_location("addin.commands.PlateGeometry", ROOT / "commands" / "PlateGeometry.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def face(normal_z):
    """normal_z(u, v) -> the Z part of the unit normal at that parameter."""
    def normals(params):
        return True, [types.SimpleNamespace(z=normal_z(p.x, p.y)) for p in params]
    evaluator = types.SimpleNamespace(
        parametricRange=lambda: types.SimpleNamespace(minPoint=types.SimpleNamespace(x=0, y=0), maxPoint=types.SimpleNamespace(x=1, y=1)),
        getNormalsAtParameters=normals)
    return types.SimpleNamespace(evaluator=evaluator)


class VerticalWallTests(unittest.TestCase):
    def setUp(self):
        self.geometry = load()

    def test_a_spline_wall_swept_straight_up_is_accepted(self):
        self.assertTrue(self.geometry.is_vertical_wall(face(lambda u, v: 0.0)))

    def test_a_tapered_wall_is_rejected(self):
        self.assertFalse(self.geometry.is_vertical_wall(face(lambda u, v: 0.05)))

    def test_a_fillet_that_turns_toward_the_top_is_rejected(self):
        self.assertFalse(self.geometry.is_vertical_wall(face(lambda u, v: v)))


if __name__ == "__main__":
    unittest.main()
