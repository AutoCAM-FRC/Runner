import importlib.util
import math
import pathlib
import unittest

spec = importlib.util.spec_from_file_location(
    "sketch_runs", pathlib.Path(__file__).resolve().parents[1] / "lib" / "sketch_runs.py")
sr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sr)


def arc(cx, cy, r, a0, a1, steps):
    return [(cx + r * math.cos(a0 + (a1 - a0) * k / steps), cy + r * math.sin(a0 + (a1 - a0) * k / steps))
            for k in range(steps + 1)]


def closes(pieces):
    """Pieces chain end to start and come back to the first start."""
    for (_, a), (_, b) in zip(pieces, pieces[1:] + pieces[:1]):
        if a[-1] != b[0]:
            return False
    return True


class RunsTests(unittest.TestCase):
    def test_a_square_stays_four_lines(self):
        pieces = sr.runs([(0, 0), (2, 0), (2, 2), (0, 2)])
        self.assertEqual([k for k, _ in pieces], ["line"] * 4)
        self.assertTrue(closes(pieces))

    def test_a_rounded_rectangle_is_four_lines_and_four_splines(self):
        r, n = 0.5, 40
        pts = (arc(3, 0.5, r, -math.pi / 2, 0, n)[:-1] + arc(3, 2.5, r, 0, math.pi / 2, n)[:-1]
               + arc(0.5, 2.5, r, math.pi / 2, math.pi, n)[:-1] + arc(0.5, 0.5, r, math.pi, 1.5 * math.pi, n)[:-1])
        pieces = sr.runs(pts)
        self.assertEqual(sorted(k for k, _ in pieces), ["line"] * 4 + ["spline"] * 4)
        self.assertTrue(closes(pieces))
        drawn = {p for _, ps in pieces for p in ps}
        self.assertTrue(set(pts) <= drawn)

    def test_a_small_smooth_blob_is_one_closed_spline(self):
        pts = [(math.cos(t) * (0.5 + 0.01 * math.sin(3 * t)), math.sin(t) * (0.5 + 0.01 * math.sin(3 * t)))
               for t in (2 * math.pi * k / 40 for k in range(40))]
        self.assertEqual(sr.runs(pts), [("closed", pts)])

    def test_a_large_smooth_blob_is_chained_short_splines(self):
        # HAR-2150's pliers cutout: one 961-point spline locked Fusion up for hours.
        pts = [(math.cos(t) * (2 + 0.3 * math.sin(3 * t)), math.sin(t) * (2 + 0.3 * math.sin(3 * t)))
               for t in (2 * math.pi * k / 961 for k in range(961))]
        pieces = sr.runs(pts)
        self.assertTrue(all(kind == "spline" for kind, _ in pieces))
        self.assertTrue(all(sr.MIN_RUN_CHORDS + 1 <= len(p) <= sr.MAX_SPLINE_POINTS for _, p in pieces))
        self.assertTrue(closes(pieces))
        self.assertEqual(pieces[0][1][0], pts[0])
        self.assertEqual([q for _, p in pieces for q in p[:-1]], pts)

    def test_a_long_open_run_splits_into_even_chunks_through_every_point(self):
        # A long gentle arc between two sharp corners.
        curve = arc(0, 0, 10, 0, math.pi / 2, 300)
        pts = curve + [(0, -2), (12, -2)]
        pieces = sr.runs(pts)
        splines = [p for kind, p in pieces if kind == "spline"]
        self.assertGreater(len(splines), 1)
        self.assertTrue(all(len(p) <= sr.MAX_SPLINE_POINTS for p in splines))
        self.assertLessEqual(max(map(len, splines)) - min(map(len, splines)), 1)
        self.assertTrue(closes(pieces))
        self.assertEqual({q for p in splines for q in p}, set(curve))

    def test_a_slot_with_sharp_ends_breaks_at_the_corners(self):
        pts = [(0, 0), (1, 0)] + arc(1, 0.1, 0.1, -math.pi / 2, math.pi / 2, 20)[1:-1] + [(1, 0.2), (0, 0.2)]
        pieces = sr.runs(pts)
        self.assertIn("spline", [k for k, _ in pieces])
        self.assertTrue(closes(pieces))

    def test_a_long_edge_tangent_to_an_arc_is_never_bent(self):
        pts = [(0, 0), (5, 0)] + arc(5, 1, 1, -math.pi / 2, math.pi / 2, 30)[1:] + [(0, 2)]
        pieces = sr.runs(pts)
        lines = [ps for k, ps in pieces if k == "line"]
        self.assertIn([(0, 0), (5, 0)], lines)
        self.assertTrue(closes(pieces))

    def test_a_teardrop_with_one_corner_keeps_its_whole_outline(self):
        pts = [(0, 3)] + arc(0, 0, 1, math.radians(60), math.radians(480), 90)[1:-1]
        pieces = sr.runs(pts)
        splines = [p for k, p in pieces if k == "spline"]
        self.assertEqual(len(splines), 2)  # the 90-point arc, split under MAX_SPLINE_POINTS
        self.assertTrue(closes(pieces))
        self.assertTrue(set(pts) <= {p for _, ps in pieces for p in ps})

    def test_kraken_insert_collapses_from_thousands_of_lines(self):
        import sys
        root = pathlib.Path(__file__).resolve().parents[1]
        dxf = pathlib.Path("/private/tmp/claude-501/s/983302781082/scratchpad/realdxf/HAR-2013")
        files = list(dxf.glob("*.dxf")) if dxf.exists() else []
        if not files:
            self.skipTest("real DXF not available")
        sys.path.insert(0, str(dxf.parents[1]))
        from score_dxf import dp
        profile = dp.parse(files[0].read_text(errors="ignore"))
        loops = [profile.outer] + profile.holes
        chords = sum(len(l.points) for l in loops if not l.circle)
        pieces = sum(len(sr.runs(l.points)) for l in loops if not l.circle)
        self.assertGreater(chords, 20000)
        self.assertLess(pieces, chords / 20)


if __name__ == "__main__":
    unittest.main()
