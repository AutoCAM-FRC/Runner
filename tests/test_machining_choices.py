import importlib.util
import math
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("job_safety", ROOT / "lib/job_safety.py")
js = importlib.util.module_from_spec(spec)
spec.loader.exec_module(js)
spec_t = importlib.util.spec_from_file_location("corner_tests", ROOT / "tests/test_inside_corners.py")
ct = importlib.util.module_from_spec(spec_t)
spec_t.loader.exec_module(ct)

IN = 2.54


def near(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class CornerPointTests(unittest.TestCase):
    def test_a_square_window_s_corners_point_into_the_window(self):
        corners = js.inside_corner_points(ct.square(1, 1), material_inside=False)
        self.assertEqual(len(corners), 4)
        s = math.sqrt(0.5)
        by_corner = {tuple(round(v / IN, 6) for v in c["at"]): c["toward"] for c in corners}
        self.assertTrue(near(by_corner[(0, 0)], (s, s)))
        self.assertTrue(near(by_corner[(1, 1)], (-s, -s)))
        self.assertTrue(near(by_corner[(1, 0)], (-s, s)))
        # Either way round, the same corners.
        again = js.inside_corner_points(ct.walked_backwards(ct.square(1, 1)), material_inside=False)
        self.assertEqual(sorted(tuple(round(v, 6) for v in c["at"]) for c in again),
                         sorted(tuple(round(v, 6) for v in c["at"]) for c in corners))

    def test_a_fillet_s_deepest_point_and_direction(self):
        corners = js.inside_corner_points(ct.rounded_rect(2, 1, 0.1), material_inside=False)
        low_left = min(corners, key=lambda c: c["at"][0] + c["at"][1])
        s = math.sqrt(0.5)
        self.assertTrue(near(low_left["at"], ((0.1 - 0.1 * s) * IN, (0.1 - 0.1 * s) * IN)))
        self.assertTrue(near(low_left["toward"], (s, s)))
        self.assertEqual(low_left["r"], 0.1)

    def test_an_l_outline_s_inside_corner_points_out_of_the_part(self):
        # An L: the notch's corner at (1, 1) is the one inside corner.
        L = [ct.line((0, 0), (2, 0)), ct.line((2, 0), (2, 1)), ct.line((2, 1), (1, 1)),
             ct.line((1, 1), (1, 2)), ct.line((1, 2), (0, 2)), ct.line((0, 2), (0, 0))]
        [corner] = js.inside_corner_points(L, material_inside=True)
        self.assertTrue(near(corner["at"], (IN, IN)))
        s = math.sqrt(0.5)
        self.assertTrue(near(corner["toward"], (s, s)))


class NotchTests(unittest.TestCase):
    def test_a_dogbone_passes_just_beyond_the_corner(self):
        corner = {"at": (0.0, 0.0), "toward": (math.sqrt(0.5), math.sqrt(0.5))}
        centre, radius = js.notch_circle(corner, 0.125)
        self.assertAlmostEqual(math.hypot(*centre), 0.125 * IN)
        self.assertAlmostEqual(radius, (0.125 + js.NOTCH_SLACK_IN) * IN)
        # The corner itself is inside the circle, with the slack to spare.
        self.assertLess(math.hypot(*centre), radius)


class PlanTests(unittest.TestCase):
    sizes = {"F": 0.257, "9": 0.196}

    def drill(self, tool):
        return self.sizes.get(tool.get("tool_guid"))

    def test_the_website_s_choices_become_a_plan(self):
        plan = js.machining_plan([
            {"kind": "hole", "size": 0.266, "choice": {"do": "drill", "tool": {"tool_id": 2, "tool_guid": "F"}}},
            {"kind": "hole", "size": 0.3, "choice": {"do": "skip"}},
            {"kind": "corner", "where": "inside", "size": 0.1, "cutter": 0.25, "choice": {"do": "dogbone"}},
            {"kind": "corner", "where": "outline", "size": 0.0, "cutter": 0.25, "choice": {"do": "relief", "tool": {"tool_guid": "9"}}},
            {"kind": "corner", "where": "inside", "size": 0.05, "cutter": 0.25, "choice": {"do": "keep"}},
        ], self.drill)
        self.assertEqual(plan["holes"], [(0.266, "drill", 0.257), (0.3, "skip", None)])
        self.assertEqual(plan["corners"], [("inside", 0.1, "dogbone", 0.125), ("outline", 0.0, "relief", 0.098)])

    def test_no_choices_change_nothing(self):
        self.assertEqual(js.machining_plan(None, self.drill), {"holes": [], "corners": []})

    def test_a_drill_not_in_the_libraries_is_refused(self):
        with self.assertRaises(js.JobValidationError):
            js.machining_plan([{"kind": "hole", "size": 0.266, "choice": {"do": "drill", "tool": {"tool_guid": "gone"}}}], self.drill)

    def test_a_choice_this_runner_can_t_apply_is_refused(self):
        with self.assertRaises(js.JobValidationError):
            js.machining_plan([{"kind": "hole", "size": 0.266, "choice": {"do": "bore"}}], self.drill)
        with self.assertRaises(js.JobValidationError):
            js.machining_plan([{"kind": "slot", "size": 0.266, "choice": {"do": "skip"}}], self.drill)

    def test_sizes_match_to_the_reported_rounding(self):
        self.assertTrue(js.plan_matches(0.266, 0.26604))
        self.assertFalse(js.plan_matches(0.266, 0.2672))


if __name__ == "__main__":
    unittest.main()
