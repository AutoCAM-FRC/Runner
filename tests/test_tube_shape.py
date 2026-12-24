"""Shaped tube ends: which wall cuts them, and which are refused."""
import importlib.util
import math
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load():
    for name in ("addin", "addin.lib"):
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / "lib") if "." in name else str(ROOT)]
        sys.modules[name] = package
    for name in ("job_safety", "tube_shape"):
        spec = importlib.util.spec_from_file_location(f"addin.lib.{name}", ROOT / "lib" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module, sys.modules["addin.lib.job_safety"].JobValidationError


# A 2 x 2 x 1/8 in tube, 19.5 in long, centred on Y, in cm.
W, T, L = 5.08, 0.3175, 49.53


def plane(id, axis, sign, at, area=100):
    return {"id": id, "axis": axis, "sign": sign, "at": at, "area": area}


def tube_planes():
    return [
        plane(0, 0, -1, 0), plane(1, 0, 1, T), plane(2, 0, -1, W - T), plane(3, 0, 1, W),
        plane(4, 2, -1, 0), plane(5, 2, 1, T), plane(6, 2, -1, W - T), plane(7, 2, 1, W),
    ]


def line(a, b):
    return {"kind": "line", "start": a, "mid": ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "end": b}


class TubeShapeTests(unittest.TestCase):
    def setUp(self):
        self.shape, self.error = load()

    def test_a_plain_tube_has_four_walls(self):
        walls, spare = self.shape.pick_walls(tube_planes())
        self.assertEqual({k: v[0]["id"] for k, v in walls.items()}, {(0, -1): 0, (0, 1): 3, (2, -1): 4, (2, 1): 7})
        self.assertTrue(all(abs(v[1] - T) < 1e-9 for v in walls.values()))
        self.assertEqual(spare, [])

    def test_a_step_in_the_side_walls_is_not_a_wall(self):
        # VR27P-1105A Part 5: past the taper its side walls stop halfway up.
        steps = [plane(8, 2, 1, W / 2, 1.3), plane(9, 2, 1, W / 2, 1.3)]
        walls, spare = self.shape.pick_walls(tube_planes() + steps)
        self.assertEqual(walls[(2, 1)][0]["id"], 7)
        self.assertEqual(spare, [8, 9])

    def test_a_split_wall_is_refused(self):
        with self.assertRaises(self.error):
            self.shape.pick_walls(tube_planes() + [plane(8, 2, 1, W, 90)])

    def taper(self, normal, low, high):
        walls, _ = self.shape.pick_walls(tube_planes())
        return self.shape.sort_cuts([{"id": 20, "normals": [normal], "low": low, "high": high}], walls)

    def test_a_taper_is_outline_in_the_sides_and_a_slope_on_top(self):
        s, c = math.sin(math.radians(40)), math.cos(math.radians(40))
        standing, sloped = self.taper((0, s, c), (0, 16, 3.3), (W, 18, 4.97))
        self.assertEqual(standing[(0, 1)], [20])
        self.assertEqual(standing[(0, -1)], [20])
        self.assertEqual(sloped[(2, 1)], [20])
        self.assertEqual(sloped[(2, -1)], [])

    def test_a_mitre_undercuts_one_wall_and_is_refused(self):
        s = math.sqrt(0.5)
        with self.assertRaisesRegex(self.error, "undercut"):
            self.taper((0, s, s), (0, 20, 0), (W, 25, W))

    def test_a_compound_angle_is_refused(self):
        with self.assertRaisesRegex(self.error, "custom setup"):
            self.taper((0.5, 0.5, math.sqrt(0.5)), (0, 20, 3), (W, 25, W))

    def test_the_ends_of_an_outline(self):
        # Along the tube, across it: a square low end and a tapered high one.
        pts = [(0, 0), (10, 0), (10, 2), (8, 4), (0, 4)]
        edges = [line(a, b) for a, b in zip(pts, pts[1:] + pts[:1])]
        runs = self.shape.outline_ends(edges)
        self.assertEqual(sorted(runs), [[1, 2], [4]])
        self.assertTrue(self.shape.is_square_end(edges, [4]))
        self.assertFalse(self.shape.is_square_end(edges, [1, 2]))
        self.assertGreater(self.shape.walk_area(edges), 0)

    def test_reach_at_depth_reads_between_samples(self):
        samples = [(0, 10.0), (0.4, 10.4), (1.0, 11.0)]
        self.assertAlmostEqual(self.shape.reach_at_depth(samples, 0.7), 10.7)
        self.assertAlmostEqual(self.shape.reach_at_depth(samples, 5), 11.0)


if __name__ == "__main__":
    unittest.main()
