import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
package = types.ModuleType("lib")
package.__path__ = [str(ROOT / "lib")]
sys.modules.setdefault("lib", package)
for name in ("job_safety", "dxf_profile"):
    spec = importlib.util.spec_from_file_location(f"lib.{name}", ROOT / "lib" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"lib.{name}"] = module
    spec.loader.exec_module(module)
dxf = sys.modules["lib.dxf_profile"]
JobValidationError = sys.modules["lib.job_safety"].JobValidationError


def doc(*entities, header=None):
    head = ""
    if header:
        head = "0\nSECTION\n2\nHEADER\n" + "".join(f"9\n{k}\n70\n{v}\n" for k, v in header.items()) + "0\nENDSEC\n"
    return head + "0\nSECTION\n2\nENTITIES\n" + "".join(entities) + "0\nENDSEC\n0\nEOF\n"


def line(x0, y0, x1, y1, layer="0"):
    return f"0\nLINE\n8\n{layer}\n10\n{x0}\n20\n{y0}\n11\n{x1}\n21\n{y1}\n"


def circle(x, y, r, layer="0"):
    return f"0\nCIRCLE\n8\n{layer}\n10\n{x}\n20\n{y}\n40\n{r}\n"


def rect(x0, y0, x1, y1, layer="0"):
    return (line(x0, y0, x1, y0, layer) + line(x1, y0, x1, y1, layer)
            + line(x1, y1, x0, y1, layer) + line(x0, y1, x0, y0, layer))


INCH = {"$MEASUREMENT": 0}


class DxfProfileTests(unittest.TestCase):
    def test_plate_with_holes_in_inches(self):
        profile = dxf.parse(doc(rect(0, 0, 4, 2), circle(1, 1, 0.25), circle(3, 1, 0.1), header=INCH))
        self.assertAlmostEqual(profile.outer.size, 8, places=6)
        self.assertEqual(len(profile.holes), 2)
        self.assertEqual(profile.holes[0].kind, "circle")

    def test_millimetre_header_converts_to_inches(self):
        profile = dxf.parse(doc(rect(0, 0, 101.6, 50.8), header={"$MEASUREMENT": 1}))
        low_x, low_y, high_x, high_y = profile.bounds()
        self.assertAlmostEqual(high_x - low_x, 4, places=6)
        self.assertAlmostEqual(high_y - low_y, 2, places=6)

    def test_insunits_wins_over_measurement(self):
        profile = dxf.parse(doc(rect(0, 0, 4, 2), header={"$INSUNITS": 1, "$MEASUREMENT": 1}))
        self.assertAlmostEqual(profile.outer.size, 8, places=6)

    def test_unitless_drawing_uses_size_to_pick_units(self):
        small = dxf.parse(doc(rect(0, 0, 4, 2)))
        large = dxf.parse(doc(rect(0, 0, 254, 127)))
        self.assertAlmostEqual(small.outer.size, 8, places=6)
        self.assertAlmostEqual(large.outer.size, 50, places=4)

    def test_profile_is_moved_to_origin(self):
        profile = dxf.parse(doc(rect(-10, 5, -6, 7), circle(-8, 6, 0.25), header=INCH))
        self.assertEqual(profile.bounds()[:2], (0, 0))
        self.assertAlmostEqual(profile.holes[0].circle[0], 2)

    def test_tiny_gaps_are_joined_and_duplicates_dropped(self):
        edges = rect(0, 0, 4, 2).replace("10\n0\n20\n0\n", "10\n0.0005\n20\n0\n", 1)
        profile = dxf.parse(doc(edges, line(0, 0, 4, 0), circle(1, 1, 0.25), circle(1, 1, 0.25), header=INCH))
        self.assertEqual(len(profile.holes), 1)

    def test_open_outline_names_the_gap(self):
        with self.assertRaisesRegex(JobValidationError, "not closed near"):
            dxf.parse(doc(line(0, 0, 4, 0), line(4, 0, 4, 2), line(4, 2, 0, 2), line(0, 2, 0, 0.1), header=INCH))

    def test_two_separate_parts_are_rejected(self):
        with self.assertRaisesRegex(JobValidationError, "more than one separate part"):
            dxf.parse(doc(rect(0, 0, 2, 2), rect(5, 0, 7, 2), header=INCH))

    def test_island_inside_cutout_is_rejected(self):
        with self.assertRaisesRegex(JobValidationError, "island"):
            dxf.parse(doc(rect(0, 0, 10, 10), rect(2, 2, 8, 8), rect(4, 4, 6, 6), header=INCH))

    def test_bend_lines_text_and_hatch_are_ignored(self):
        text = "0\nTEXT\n8\n0\n10\n1\n20\n1\n40\n0.1\n1\nPART\n"
        hatch = "0\nHATCH\n8\n0\n"
        profile = dxf.parse(doc(rect(0, 0, 4, 2, "SHEETMETAL_CUT_LINES"),
                                line(2, 0, 2, 2, "SHEETMETAL_BEND_LINES_UP"), text, hatch, header=INCH))
        self.assertEqual(profile.holes, [])
        self.assertEqual(profile.ignored["layer SHEETMETAL_BEND_LINES_UP"], 1)
        self.assertEqual(profile.ignored["TEXT"], 1)

    def test_pocket_layers_hold_depth_in_inches(self):
        profile = dxf.parse(doc(rect(0, 0, 4, 2, "PROFILE"), circle(1, 1, 0.5, "POCKET_0.125"),
                                rect(2.5, 0.5, 3.5, 1.5, "POCKET_0.3125"), header=INCH))
        self.assertEqual(sorted(profile.pockets), [0.125, 0.3125])
        dxf.check_pockets(profile, 0.375)
        with self.assertRaisesRegex(JobValidationError, "not less than"):
            dxf.check_pockets(profile, 0.25)

    def test_pocket_outside_outline_is_rejected(self):
        with self.assertRaisesRegex(JobValidationError, "outside the part outline"):
            dxf.parse(doc(rect(0, 0, 4, 2), circle(9, 9, 0.5, "POCKET_0.1"), header=INCH))

    def test_lwpolyline_with_bulges_makes_rounded_slot(self):
        slot = ("0\nLWPOLYLINE\n8\n0\n90\n4\n70\n1\n"
                "10\n1\n20\n0\n10\n3\n20\n0\n42\n1\n10\n3\n20\n1\n10\n1\n20\n1\n42\n1\n")
        profile = dxf.parse(doc(slot, header=INCH))
        self.assertAlmostEqual(profile.outer.size, 2 + 3.14159265 * 0.25, places=2)

    def test_mirrored_arc_extrusion_is_flipped(self):
        # Onshape writes clockwise arcs with extrusion (0,0,-1): X is mirrored.
        arc = "0\nARC\n8\n0\n10\n-2\n20\n1\n40\n1\n210\n0\n220\n0\n230\n-1\n50\n90\n51\n270\n"
        profile = dxf.parse(doc(line(0, 0, 2, 0), line(0, 2, 2, 2), line(0, 0, 0, 2), arc, header=INCH))
        self.assertAlmostEqual(profile.outer.size, 4 + 3.14159265 / 2, places=2)

    def test_spline_edge_closes_outline(self):
        spline = ("0\nSPLINE\n8\n0\n70\n8\n71\n2\n" + "".join(f"40\n{k}\n" for k in (0, 0, 0, 1, 1, 1))
                  + "10\n4\n20\n0\n10\n5\n20\n1\n10\n4\n20\n2\n")
        profile = dxf.parse(doc(line(0, 0, 4, 0), line(4, 2, 0, 2), line(0, 2, 0, 0), spline, header=INCH))
        self.assertGreater(profile.outer.size, 8)

    def test_binary_and_empty_files_are_rejected(self):
        with self.assertRaisesRegex(JobValidationError, "ASCII DXF"):
            dxf.parse("AutoCAD Binary DXF\r\n\x1a\x00junk\nmore\n")
        with self.assertRaisesRegex(JobValidationError, "no closed outline"):
            dxf.parse(doc(header=INCH))



class PartKindTests(unittest.TestCase):
    def test_step_and_dxf_uploads_are_told_apart(self):
        kind = sys.modules["lib.job_safety"].part_kind
        self.assertEqual(kind(b"ISO-10303-21;\nHEADER;"), "step")
        self.assertEqual(kind(b"  0\r\nSECTION\r\n  2\r\nHEADER\r\n"), "dxf")
        with self.assertRaisesRegex(JobValidationError, "Binary DXF"):
            kind(b"AutoCAD Binary DXF\r\n\x1a\x00")
        with self.assertRaisesRegex(JobValidationError, "neither"):
            kind(b"%PDF-1.7")


if __name__ == "__main__":
    unittest.main()
