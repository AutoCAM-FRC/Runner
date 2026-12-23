import importlib.util
import math
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("job_safety", ROOT / "lib/job_safety.py")
js = importlib.util.module_from_spec(spec)
spec.loader.exec_module(js)

IN = 2.54


def line(a, b):
    a, b = (a[0] * IN, a[1] * IN), (b[0] * IN, b[1] * IN)
    return {"kind": "line", "start": a, "end": b, "mid": None}


def arc(center, r, a0, a1, ccw=True):
    """An arc from angle a0 to a1 (degrees) about center, in inches."""
    c = (center[0] * IN, center[1] * IN)
    at = lambda deg: (c[0] + r * IN * math.cos(math.radians(deg)), c[1] + r * IN * math.sin(math.radians(deg)))
    return {"kind": "arc", "start": at(a0), "end": at(a1), "mid": at((a0 + a1) / 2),
            "center": c, "radius": r * IN, "ccw": ccw}


def rounded_rect(w, h, r):
    """A w × h rectangle with corner radius r, walked counter-clockwise."""
    return [
        line((r, 0), (w - r, 0)), arc((w - r, r), r, -90, 0),
        line((w, r), (w, h - r)), arc((w - r, h - r), r, 0, 90),
        line((w - r, h), (r, h)), arc((r, h - r), r, 90, 180),
        line((0, h - r), (0, r)), arc((r, r), r, 180, 270),
    ]


def square(w, h):
    return [line((0, 0), (w, 0)), line((w, 0), (w, h)), line((w, h), (0, h)), line((0, h), (0, 0))]


def walked_backwards(edges):
    return [js._reverse(e) for e in reversed(edges)]


class InsideCornerTests(unittest.TestCase):
    def test_a_window_s_rounded_corners_are_inside_corners(self):
        window = rounded_rect(2, 1, 0.1)
        self.assertEqual(js.inside_corners(window, material_inside=False), [0.1] * 4)
        # Fusion may give the loop either way round.
        self.assertEqual(js.inside_corners(walked_backwards(window), material_inside=False), [0.1] * 4)

    def test_an_outline_s_rounded_corners_are_outside_corners(self):
        outline = rounded_rect(5, 3, 0.5)
        self.assertEqual(js.inside_corners(outline, material_inside=True), [])
        self.assertEqual(js.inside_corners(walked_backwards(outline), material_inside=True), [])

    def test_a_square_window_has_four_sharp_corners(self):
        self.assertEqual(js.inside_corners(square(1, 1), material_inside=False), [0.0] * 4)

    def test_a_square_outline_has_none(self):
        self.assertEqual(js.inside_corners(square(1, 1), material_inside=True), [])

    def test_an_l_shaped_outline_has_one_sharp_inside_corner(self):
        l_shape = [
            line((0, 0), (3, 0)), line((3, 0), (3, 1)), line((3, 1), (1, 1)),
            line((1, 1), (1, 3)), line((1, 3), (0, 3)), line((0, 3), (0, 0)),
        ]
        self.assertEqual(js.inside_corners(l_shape, material_inside=True), [0.0])

    def test_an_l_shaped_outline_with_a_fillet_reports_its_radius(self):
        # The inside corner at (1, 1) rounded with r = 0.124 (centre at 1.124, 1.124).
        r = 0.124
        l_shape = [
            line((0, 0), (3, 0)), line((3, 0), (3, 1)), line((3, 1), (1 + r, 1)),
            arc((1 + r, 1 + r), r, 270, 180, ccw=False),
            line((1, 1 + r), (1, 3)), line((1, 3), (0, 3)), line((0, 3), (0, 0)),
        ]
        self.assertEqual(js.inside_corners(l_shape, material_inside=True), [r])

    def test_a_round_hole_has_no_corners(self):
        hole = [{"kind": "circle", "start": (1, 0), "end": (1, 0), "mid": (-1, 0), "center": (0, 0), "radius": 1, "ccw": True}]
        self.assertEqual(js.inside_corners(hole, material_inside=False), [])

    def test_tangent_joins_are_not_corners(self):
        # A slot: two straight sides joined by half circles, no corner at all.
        slot = [line((0.25, 0), (1.75, 0)), arc((1.75, 0.25), 0.25, -90, 90),
                line((1.75, 0.5), (0.25, 0.5)), arc((0.25, 0.25), 0.25, 90, 270)]
        self.assertEqual(js.inside_corners(slot, material_inside=False), [0.25, 0.25])
        self.assertEqual(js.inside_corners(slot, material_inside=True), [])


if __name__ == "__main__":
    unittest.main()


class PartFeatureTests(unittest.TestCase):
    def test_one_summary_per_part_from_its_first_copy(self):
        geometry = [
            {"pocket_features": {"holes": [0.26599, 0.196], "corners": [{"r": 0.1, "where": "inside"}, {"r": 0.0, "where": "outline"}]}},
            {"pocket_features": {"holes": [0.5], "corners": []}},
            {"pocket_features": {"holes": [], "corners": [{"r": 0.25, "where": "inside"}]}},
        ]
        self.assertEqual(
            js.part_features([7, 7, 9], geometry),
            {
                "7": {"holes": [0.196, 0.266], "corners": [{"r": 0.1, "where": "inside"}, {"r": 0.0, "where": "outline"}]},
                "9": {"holes": [], "corners": [{"r": 0.25, "where": "inside"}]},
            },
        )

    def test_geometry_from_an_older_check_has_nothing_to_report(self):
        self.assertEqual(js.part_features([3], [{"thickness": 0.25}]), {"3": {"holes": [], "corners": []}})
