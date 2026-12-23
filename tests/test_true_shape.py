import importlib.util
import math
import pathlib
import random
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("safety", ROOT / "lib/job_safety.py")
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def rect(x, y, w, h):
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def ell(x, y, size=4.0, arm=1.0):
    """An L: a size x size square with its upper-right (size-arm) square cut out."""
    return [(x, y), (x + size, y), (x + size, y + arm), (x + arm, y + arm), (x + arm, y + size), (x, y + size)]


def turned(points, angle, x=0.0, y=0.0):
    low_x = min(p[0] for p in points)
    low_y = min(p[1] for p in points)
    return s.apply_affine(s.placement_affine(angle, x, y, low_x, low_y), points)


def layout(n, **extra):
    return {"frame": 0.5, "spacing": 0.26,
            "placements": [{"index": i, "x": 1.0 + i * 5, "y": 1.0, "angle": 0} for i in range(n)], **extra}


class LayoutRequestTests(unittest.TestCase):
    def test_accepts_and_sorts_a_complete_layout(self):
        raw = layout(3)
        raw["placements"].reverse()
        raw["placements"][0]["angle"] = -90
        out = s.layout_request(raw, 3, 48, 24)
        self.assertEqual([p["index"] for p in out["placements"]], [0, 1, 2])
        self.assertEqual(out["placements"][2]["angle"], 270.0)
        self.assertEqual((out["frame"], out["spacing"]), (0.5, 0.26))

    def test_every_instance_exactly_once(self):
        for bad in (layout(2), layout(4)):
            with self.assertRaises(s.JobValidationError):
                s.layout_request(bad, 3, 48, 24)
        dup = layout(3)
        dup["placements"][2]["index"] = 0
        with self.assertRaises(s.JobValidationError):
            s.layout_request(dup, 3, 48, 24)
        for index in (-1, 3, True, 1.0, "1", None):
            bad = layout(3)
            bad["placements"][1]["index"] = index
            with self.assertRaises(s.JobValidationError, msg=repr(index)):
                s.layout_request(bad, 3, 48, 24)

    def test_rejects_unreadable_numbers_and_margins(self):
        for key, value in (("x", "1"), ("y", float("nan")), ("angle", float("inf")), ("x", None), ("y", True)):
            bad = layout(1)
            bad["placements"][0][key] = value
            with self.assertRaises(s.JobValidationError, msg=(key, value)):
                s.layout_request(bad, 1, 48, 24)
        for extra in ({"spacing": 0}, {"spacing": 2.5}, {"frame": -1}, {"frame": 12}, {"spacing": None}):
            with self.assertRaises(s.JobValidationError, msg=extra):
                s.layout_request(layout(1, **extra), 1, 48, 24)
        for bad in (None, [], "layout", {"frame": 0.5, "spacing": 0.26, "placements": "x"}):
            with self.assertRaises(s.JobValidationError):
                s.layout_request(bad, 1, 48, 24)

    def test_missing_angle_means_unturned(self):
        raw = layout(1)
        del raw["placements"][0]["angle"]
        self.assertEqual(s.layout_request(raw, 1, 48, 24)["placements"][0]["angle"], 0.0)


class PlacementTests(unittest.TestCase):
    def test_pivot_lands_on_xy_unturned(self):
        placed = turned(rect(3, -2, 4, 1), 0, 10, 5)
        self.assertEqual(placed, rect(10, 5, 4, 1))

    def test_quarter_turn_turns_about_the_corner(self):
        placed = turned(rect(0, 0, 4, 1), 90, 10, 5)
        expected = [(10, 5), (10, 9), (9, 9), (9, 5)]
        for (ax, ay), (ex, ey) in zip(placed, expected):
            self.assertAlmostEqual(ax, ex)
            self.assertAlmostEqual(ay, ey)

    def test_any_turn_keeps_shape(self):
        shape = ell(2, 3)
        for angle in (0, 15, 90, 137.5, 180, 270, 359):
            placed = turned(shape, angle, 7, 1)
            for i in range(len(shape)):
                j = (i + 1) % len(shape)
                self.assertAlmostEqual(math.dist(shape[i], shape[j]), math.dist(placed[i], placed[j]))

    def test_same_outline_ignores_tracing_but_not_moves(self):
        ring = rect(0, 0, 4, 2)
        dense = [(x / 10, 0) for x in range(40)] + [(4, y / 10) for y in range(20)] + \
                [(4 - x / 10, 2) for x in range(40)] + [(0, 2 - y / 10) for y in range(20)]
        self.assertTrue(s.same_outline(ring, dense, 1e-6))
        self.assertFalse(s.same_outline(ring, rect(0.01, 0, 4, 2), 1e-3))
        self.assertFalse(s.same_outline(ring, turned(ring, 90), 1e-3))


class ConflictTests(unittest.TestCase):
    def test_interlocked_ells_pass_though_their_boxes_overlap(self):
        a = ell(0, 0)
        # Turned half round about its pivot, b's arms sit in a's notch, 0.3 in clear.
        b = turned(ell(0, 0), 180, 4 + 1.3, 4 + 1.3)
        for got, want in zip(s._ring_bounds(b), (1.3, 1.3, 5.3, 5.3)):
            self.assertAlmostEqual(got, want)
        self.assertEqual(s.true_shape_conflicts([a, b], 0.26), [])
        # The bounding-box packer's rule would refuse these two.
        box_a, box_b = s._ring_bounds(a), s._ring_bounds(b)
        self.assertTrue(box_a[2] > box_b[0] and box_a[3] > box_b[1])

    def test_gap_below_spacing_is_refused(self):
        a, b = rect(0, 0, 2, 2), rect(2.25, 0, 2, 2)
        self.assertEqual(s.true_shape_conflicts([a, b], 0.26), [(0, 1, "gap")])
        self.assertEqual(s.true_shape_conflicts([a, rect(2.26, 0, 2, 2)], 0.26), [])

    def test_tolerance_widens_the_needed_gap(self):
        a, b = rect(0, 0, 2, 2), rect(2.265, 0, 2, 2)
        self.assertEqual(s.true_shape_conflicts([a, b], 0.26), [])
        self.assertEqual(s.true_shape_conflicts([a, b], 0.26, tolerance=0.005), [(0, 1, "gap")])

    def test_overlap_and_touching_are_refused(self):
        self.assertEqual(s.true_shape_conflicts([rect(0, 0, 2, 2), rect(1, 1, 2, 2)], 0.26), [(0, 1, "gap")])
        self.assertEqual(s.true_shape_conflicts([rect(0, 0, 2, 2), rect(2, 0, 2, 2)], 0.26), [(0, 1, "gap")])

    def test_part_in_a_hole_is_refused(self):
        frame = rect(0, 0, 10, 10)  # outer outline only: the hole doesn't count
        small = rect(4, 4, 1, 1)
        self.assertEqual(s.true_shape_conflicts([frame, small], 0.26), [(0, 1, "inside")])
        self.assertEqual(s.true_shape_conflicts([small, frame], 0.26), [(0, 1, "inside")])

    def test_diagonal_neighbours_measure_corner_to_corner(self):
        a = rect(0, 0, 2, 2)
        b = rect(2.2, 2.2, 2, 2)  # boxes 0.2 apart on each axis, corners 0.283 apart
        self.assertEqual(s.true_shape_conflicts([a, b], 0.26), [])
        self.assertEqual(s.true_shape_conflicts([a, b], 0.3), [(0, 1, "gap")])

    def test_matches_brute_force_on_random_layouts(self):
        rng = random.Random(6800)
        for _ in range(300):
            rings = []
            for _ in range(rng.randint(2, 5)):
                n = rng.randint(3, 9)
                r = rng.uniform(0.5, 2)
                cx, cy = rng.uniform(0, 8), rng.uniform(0, 8)
                angles = sorted(rng.uniform(0, 2 * math.pi) for _ in range(n))
                rings.append([(cx + r * math.cos(a), cy + r * math.sin(a)) for a in angles])
            spacing = rng.uniform(0.05, 0.5)
            got = {(i, j) for i, j, _ in s.true_shape_conflicts(rings, spacing)}
            want = set()
            for i in range(len(rings)):
                for j in range(i + 1, len(rings)):
                    d = min(s.segment_distance(p, q, a, b) for p, q in s._segments(rings[i]) for a, b in s._segments(rings[j]))
                    inside = s.point_in_ring(rings[i][0], rings[j]) or s.point_in_ring(rings[j][0], rings[i])
                    if d < spacing - 1e-9 or inside:
                        want.add((i, j))
            self.assertEqual(got, want)


if __name__ == "__main__":
    unittest.main()
