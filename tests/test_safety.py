import importlib.util
import pathlib
import random
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


s = module("safety", "lib/job_safety.py")
tools = module("template_tools", "workflows/templateTools.py")


class PocketNeedTests(unittest.TestCase):
    def test_holes_every_drill_matches_need_no_pocket(self):
        features = {"recessed": False, "cutouts": 0, "holes": [0.196, 0.136, 0.1975]}
        self.assertFalse(s.needs_pocket(features, [0.196, 0.136]))

    def test_a_hole_no_drill_matches_needs_the_pocket(self):
        features = {"recessed": False, "cutouts": 0, "holes": [0.196, 0.25]}
        self.assertTrue(s.needs_pocket(features, [0.196, 0.136]))
        self.assertTrue(s.needs_pocket(features, []))

    def test_recesses_and_cutouts_always_need_the_pocket(self):
        self.assertTrue(s.needs_pocket({"recessed": True, "cutouts": 0, "holes": []}, [0.196]))
        self.assertTrue(s.needs_pocket({"recessed": False, "cutouts": 1, "holes": []}, [0.196]))

    def test_plain_outline_needs_no_pocket(self):
        self.assertFalse(s.needs_pocket({"recessed": False, "cutouts": 0, "holes": []}, []))

    def test_round_hole_from_one_circle_or_split_arcs(self):
        circle = [("circle", (1.0, 2.0), 0.249)]
        arcs = [("arc", (1.0, 2.0), 0.249), ("arc", (1.0, 2.0), 0.249)]
        self.assertAlmostEqual(s.round_hole_diameter(circle), 0.498 / 2.54)
        self.assertAlmostEqual(s.round_hole_diameter(arcs), 0.498 / 2.54)

    def test_slots_and_mixed_loops_are_not_round_holes(self):
        slot = [("arc", (0.0, 0.0), 0.2), ("line", None, None), ("arc", (1.0, 0.0), 0.2), ("line", None, None)]
        offset = [("arc", (0.0, 0.0), 0.2), ("arc", (0.5, 0.0), 0.2)]
        self.assertIsNone(s.round_hole_diameter(slot))
        self.assertIsNone(s.round_hole_diameter(offset))
        self.assertIsNone(s.round_hole_diameter([]))


class SafetyTests(unittest.TestCase):
    def test_cam_positions_must_match_approved_geometry(self):
        approved = [(41.27, 1.27, 0, 55.56, 25.72, 0.3175)]
        s.validate_cam_model_bounds(
            approved, [(41.27001, 1.27, 0, 55.56, 25.72, 0.3175)]
        )
        for actual in (
            [(13.18, -12.22, -6.67, 27.46, 12.22, -6.35)],
            [],
            approved * 2,
            [(float("nan"), 1.27, 0, 55.56, 25.72, 0.3175)],
        ):
            with self.subTest(actual=actual), self.assertRaisesRegex(
                ValueError, "Arrange again"
            ):
                s.validate_cam_model_bounds(approved, actual)

    def test_bad_dimensions(self):
        for value in (0, -1, float("nan"), float("inf"), None, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                s.positive(value, "dimension")

    def test_thickness(self):
        self.assertEqual(s.check_thickness(0.125, 0.125, 0.126), 0.125)
        for args in ((0.5, 0.125, 0.125), (0.125, 0.125, 0.124), (0.125, 0.125, 0.25)):
            with self.assertRaises(ValueError):
                s.check_thickness(*args)

    def test_assignments(self):
        for rows in (
            [],
            [{"part_id": 1, "quantity": 1.5}],
            [{"part_id": 1, "quantity": 1}] * 2,
        ):
            with self.assertRaises(ValueError):
                s.assignments({"assignments": rows})

    def test_stock(self):
        with self.assertRaises(ValueError):
            s.stock(
                {
                    "length": 24,
                    "width": 48,
                    "true_depth": 0.1,
                    "category": {"thickness": 0.125, "material": "AL 6061"},
                }
            )

    def test_overflow_and_oversized(self):
        result = s.pack_rectangles(
            [{"index": i, "length": 1, "width": 1} for i in range(3)], 2.1, 2.1
        )
        self.assertEqual(len(result["placed"]), 1)
        self.assertEqual(len(result["excess"]), 2)
        self.assertEqual(
            s.pack_rectangles([{"index": 0, "length": 8, "width": 8}], 5, 5)[
                "oversized"
            ],
            [0],
        )

    def test_packing_never_overlaps_or_exceeds_sheet(self):
        rng = random.Random(361)
        for _ in range(500):
            length, width = rng.uniform(2, 30), rng.uniform(2, 30)
            rows = [
                {
                    "index": i,
                    "length": rng.uniform(0.1, 10),
                    "width": rng.uniform(0.1, 10),
                }
                for i in range(25)
            ]
            result = s.pack_rectangles(rows, length, width)
            self.assertEqual(
                len(result["placed"])
                + len(result["excess"])
                + len(result["oversized"]),
                len(rows),
            )
            placed = result["placed"]
            for i, a in enumerate(placed):
                self.assertGreaterEqual(a["x"], 0.5 - 1e-8)
                self.assertGreaterEqual(a["y"], 0.5 - 1e-8)
                self.assertLessEqual(a["x"] + a["length"], length - 0.5 + 1e-8)
                self.assertLessEqual(a["y"] + a["width"], width - 0.5 + 1e-8)
                for b in placed[i + 1 :]:
                    separated = (
                        a["x"] + a["length"] + 0.26 <= b["x"] + 1e-8
                        or b["x"] + b["length"] + 0.26 <= a["x"] + 1e-8
                        or a["y"] + a["width"] + 0.26 <= b["y"] + 1e-8
                        or b["y"] + b["width"] + 0.26 <= a["y"] + 1e-8
                    )
                    self.assertTrue(separated)

    def test_material_named_default(self):
        tool = {
            "description": "6061Al 4mm End Mill",
            "start-values": {"presets": [{"name": "Default preset"}]},
        }
        self.assertEqual(
            tools._choose_preset(tool, "Aluminum")["name"], "Default preset"
        )
        with self.assertRaises(ValueError):
            tools._choose_preset(tool, "Polycarbonate")
        # A tool whose name says no material is trusted to the library it's in.
        tool["description"] = "NotCorrect!"
        self.assertEqual(tools._choose_preset(tool, "Aluminum")["name"], "Default preset")

    def test_no_wrong_material_fallback(self):
        tool = {"start-values": {"presets": [{"name": "Aluminum 6061"}]}}
        with self.assertRaises(ValueError):
            tools._choose_preset(tool, "Polycarbonate")
        self.assertEqual(tools._choose_preset(tool, "AL 6061")["name"], "Aluminum 6061")

    def test_drill_with_only_a_default_preset_is_accepted(self):
        drill = {"description": "Drill #29 (0.136\")", "type": "drill",
                 "start-values": {"presets": [{"name": "Default preset", "n": 8000}]}}
        self.assertEqual(tools._choose_preset(drill, "Polycarb")["n"], 8000)
        self.assertEqual(tools._choose_preset(drill, "AL 7075")["n"], 8000)

    def test_end_mill_default_preset_is_trusted_to_its_library(self):
        # The team's PolycarbSwift library: a generic plastics bit with Fusion's default preset.
        mill = {"description": "Plastic 4mm End Mill", "type": "flat end mill",
                "start-values": {"presets": [{"name": "Default preset"}]}}
        self.assertEqual(tools._choose_preset(mill, "Polycarb")["name"], "Default preset")

    def test_end_mill_named_for_another_material_is_refused(self):
        for description, material in (("6061 Aluminum End Mill", "Polycarb"), ("Polycarb O-flute", "AL 6061"),
                                      ("MDF Compression Bit", "Polycarb"), ("Acrylic O-flute", "AL 7075")):
            mill = {"description": description, "type": "flat end mill",
                    "start-values": {"presets": [{"name": "Default preset"}]}}
            with self.subTest(description=description, material=material), self.assertRaises(ValueError):
                tools._choose_preset(mill, material)

    def test_default_preset_is_used_when_no_preset_names_the_material(self):
        drill = {"description": "Drill #7", "type": "drill",
                 "start-values": {"presets": [{"name": "Aluminum - Drilling"}, {"name": "Default preset", "n": 9000}]}}
        self.assertEqual(tools._choose_preset(drill, "Polycarb")["n"], 9000)
        self.assertEqual(tools._choose_preset(drill, "AL 6061")["name"], "Aluminum - Drilling")

    def test_only_other_materials_presets_is_still_refused(self):
        mill = {"description": "End Mill (0.125\")", "type": "flat end mill",
                "start-values": {"presets": [{"name": "Aluminum"}, {"name": "MDF"}]}}
        with self.assertRaises(ValueError):
            tools._choose_preset(mill, "Polycarb")

    def test_aluminum_grades_do_not_share_presets(self):
        def mill(preset, description="End Mill (0.125\")"):
            return {"description": description, "type": "flat end mill",
                    "start-values": {"presets": [{"name": preset}]}}
        self.assertEqual(tools._choose_preset(mill("AL 5052"), "AL 5052")["name"], "AL 5052")
        self.assertEqual(tools._choose_preset(mill("Aluminum 7075"), "AL 7075")["name"], "Aluminum 7075")
        for preset, material in (("Aluminum 6061", "AL 5052"), ("Aluminum", "AL 7075"),
                                 ("AL 5052", "AL 6061"), ("Aluminum 7075", "AL 6061"),
                                 ("AL 7075", "AL 5052")):
            with self.subTest(preset=preset, material=material), self.assertRaises(ValueError):
                tools._choose_preset(mill(preset), material)
        # The existing 6061 libraries keep working.
        self.assertEqual(tools._choose_preset(mill("Default preset", "Aluminum Onsrud End Mill"), "AL 6061")["name"],
                         "Default preset")
        with self.assertRaises(ValueError):
            tools._choose_preset(mill("Default preset", "Aluminum Onsrud End Mill"), "AL 5052")


class TemplateTests(unittest.TestCase):
    def test_template_tool_reach_in_inches_and_millimeters(self):
        import tempfile

        for unit, flute in (("inches", "0.3937007874"), ("millimeters", "10")):
            with self.subTest(unit=unit), tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "template.xml"
                path.write_text(
                    f'<templates xmlns="{tools._TEMPLATE_NS}">'
                    f'<template description="Contour" strategy="contour2d">'
                    f'<tool unit="{unit}"><body flute-length="{flute}"/></tool>'
                    "</template></templates>"
                )
                tools.validate_template_tool_reach(str(path), 0.125)
                with self.assertRaisesRegex(ValueError, "flute length.*shorter"):
                    tools.validate_template_tool_reach(str(path), 1.0)

    def test_template_tool_reach_requires_a_known_cutting_length(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "template.xml"
            path.write_text(
                f'<templates xmlns="{tools._TEMPLATE_NS}">'
                '<template description="Contour" strategy="contour2d">'
                '<tool unit="inches"><body/></tool></template></templates>'
            )
            with self.assertRaisesRegex(ValueError, "valid flute length"):
                tools.validate_template_tool_reach(str(path), 0.125)

    def test_units_and_operation_presets(self):
        import tempfile, json, xml.etree.ElementTree as ET

        def tool(guid, diameter, kind="flat end mill", unit="inches"):
            return {
                "guid": guid,
                "description": "Aluminum " + guid,
                "type": kind,
                "unit": unit,
                "geometry": {"DC": diameter, "LCF": 0.5, "OAL": 2},
                "start-values": {
                    "presets": [
                        {
                            "guid": "preset-" + guid,
                            "name": "Aluminum",
                            "n": 18000,
                            "v_f": 50,
                            "v_f_plunge": 15,
                            "stepdown": 0.015,
                        }
                    ]
                },
            }

        library = {
            "data": [
                tool("small", 0.125),
                tool("large-metric", 6, unit="millimeters"),
                tool("drill-a", 0.196, "drill"),
                tool("drill-b", 0.159, "drill"),
            ]
        }
        self.assertAlmostEqual(tools._tool_diameter(library["data"][1]), 6 / 25.4)
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "tools.json"
            path.write_text(json.dumps(library))
            output = pathlib.Path(folder) / "patched.xml"
            for template in ("Plates", "boxtubes"):
                tools.patch_cam_template_with_tool_libraries(
                    str(ROOT / "templates" / (template + ".f3dhsm-template")),
                    str(output),
                    [str(path)],
                    material_name="Aluminum",
                )
                root = ET.parse(output).getroot()
                ns = {"n": tools._TEMPLATE_NS}
                operations = list(root)
                self.assertEqual(
                    sum(t.get("strategy") == "drill" for t in operations), 2
                )
                self.assertFalse(
                    any(t.get("description") == "Suppress" for t in operations)
                )
                pockets = [
                    t
                    for t in operations
                    if t.get("strategy") in ("pocket_new", "pocket2d")
                ]
                self.assertEqual(len(pockets), 1)
                for pocket in pockets:
                    self.assertEqual(pocket.find("n:tool", ns).get("guid"), "small")
                    params = {
                        p.get("name"): p.get("expression")
                        for p in pocket.findall("n:parameter", ns)
                    }
                    self.assertEqual(params["tool_feedCutting"], "50.0 in/min")
                    # Drills run first; the pocket leaves the holes they cut.
                    self.assertEqual(params["useRestMachining"], "true" if template == "Plates" else "false")
                    self.assertEqual(params["useStockToLeave"], "false")
            library["data"] = library["data"][:2]
            path.write_text(json.dumps(library))
            tools.patch_cam_template_with_tool_libraries(
                str(ROOT / "templates" / "Plates.f3dhsm-template"), str(output), [str(path)],
                material_name="Aluminum")
            root = ET.parse(output).getroot()
            ns = {"n": tools._TEMPLATE_NS}
            (pocket,) = [t for t in root if t.get("strategy") == "pocket_new"]
            params = {p.get("name"): p.get("expression") for p in pocket.findall("n:parameter", ns)}
            self.assertEqual(params["useRestMachining"], "false")


    def test_plate_pocket_offers_a_rough_and_rest_split(self):
        """With a larger end mill available the plate gets both pocket plans: the
        smallest cutter alone, or the contour's cutter roughing and the smallest
        cutter clearing only what it left."""
        import tempfile, json, xml.etree.ElementTree as ET

        def mill(guid, diameter):
            return {"guid": guid, "description": "Polycarb " + guid, "type": "flat end mill",
                    "unit": "inches", "geometry": {"DC": diameter, "LCF": 0.5, "OAL": 2},
                    "start-values": {"presets": [{"guid": "p" + guid, "name": "Polycarb",
                                                  "n": 18000, "v_f": 50, "v_f_plunge": 15,
                                                  "stepdown": 0.1}]}}

        ns = {"n": tools._TEMPLATE_NS}

        def pockets(library, **options):
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "tools.json"
                path.write_text(json.dumps({"data": library}))
                output = pathlib.Path(folder) / "patched.xml"
                tools.patch_cam_template_with_tool_libraries(
                    str(ROOT / "templates" / "Plates.f3dhsm-template"), str(output),
                    [str(path)], material_name="Polycarb", **options)
                result = []
                for t in ET.parse(output).getroot():
                    if t.get("strategy") not in ("pocket_new", "drill"):
                        continue
                    params = {p.get("name"): p.get("expression") for p in t.findall("n:parameter", ns)}
                    result.append((t.get("description"), t.find("n:tool", ns).get("guid"),
                                   params.get("useRestMachining") if t.get("strategy") == "pocket_new" else None))
                return result

        drill = {"guid": "d9", "description": "Drill #9", "type": "drill", "unit": "inches",
                 "geometry": {"DC": 0.196, "LCF": 1, "OAL": 2},
                 "start-values": {"presets": [{"guid": "pd", "name": "Default preset", "n": 3000,
                                               "v_f": 10, "v_f_plunge": 10}]}}
        both = [mill("small", 0.125), mill("mid", 0.157), mill("large", 0.244), drill]
        split = pockets(both, pocket_plans=True)
        # Drills run first and every pocket skips what they cut; the rest pass
        # also skips what the rough pass cut.
        self.assertEqual([(d.split(" (")[0], g, r) for d, g, r in split], [
            ("Drill #9", "d9", None),
            (tools.POCKET_SINGLE, "small", "true"),
            (tools.POCKET_ROUGH, "large", "true"),
            (tools.POCKET_REST, "small", "true"),
        ])
        self.assertEqual(len([p for p in pockets(both) if p[0].startswith("Pocket")]), 1)
        self.assertEqual(len(pockets([mill("small", 0.125)], pocket_plans=True)), 1)


class ExportTests(unittest.TestCase):
    def exporter(self, folder, fail=False, write=True):
        import sys, types
        from unittest.mock import patch

        package = types.ModuleType("reviewrunner")
        package.__path__ = [str(ROOT)]
        config = types.ModuleType("reviewrunner.config")
        config.TOOLS_PATH = folder
        config.FINAL_PATH = folder
        operations = [
            types.SimpleNamespace(
                name="Pocket",
                isSuppressed=False,
                isGenerating=False,
                isToolpathValid=True,
                hasToolpath=True,
                hasError=False,
                error="",
                warning="",
            )
            for _ in range(2)
        ]
        cam = types.SimpleNamespace(
            setups=[types.SimpleNamespace(name="Setup", operations=operations)]
        )
        names = []

        def post(op, request):
            names.append(request.stem)
            if fail:
                raise RuntimeError("Injected post failure")
            if write:
                pathlib.Path(request.folder, request.stem + ".nc").write_text(
                    "G0 X0 Y0"
                )
            return True

        cam.postProcess = post
        core = types.ModuleType("adsk.core")
        core.Application = types.SimpleNamespace(
            get=lambda: types.SimpleNamespace(
                activeDocument=types.SimpleNamespace(
                    products=types.SimpleNamespace(itemByProductType=lambda _: cam)
                )
            )
        )
        adsk = types.ModuleType("adsk")
        adsk.core = core
        cammod = types.ModuleType("adsk.cam")
        adsk.cam = cammod
        cammod.CAM = types.SimpleNamespace(cast=lambda c: c)
        cammod.PostOutputUnitOptions = types.SimpleNamespace(MillimetersOutput=1)
        cammod.PostProcessInput = types.SimpleNamespace(
            create=lambda stem, post, folder, unit: types.SimpleNamespace(
                stem=stem, folder=folder, isOpenInEditor=False
            )
        )
        pathlib.Path(folder, "machine_1.cps").write_text("// test fixture")
        with patch.dict(
            sys.modules,
            {
                "reviewrunner": package,
                "reviewrunner.config": config,
                "adsk": adsk,
                "adsk.core": core,
                "adsk.cam": cammod,
            },
        ):
            spec = importlib.util.spec_from_file_location(
                "reviewrunner.commands.NewNCProgram", ROOT / "commands/NewNCProgram.py"
            )
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
        return m, names, operations

    def test_post_failure_aborts_bundle(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            exporter, names, _ = self.exporter(folder, fail=True)
            with self.assertRaisesRegex(RuntimeError, "Injected"):
                exporter.export("job", 1)
            self.assertFalse(pathlib.Path(folder, "job", "manifest.json").exists())

    def test_unique_files_and_manifest(self):
        import tempfile, json

        with tempfile.TemporaryDirectory() as folder:
            exporter, names, _ = self.exporter(folder)
            result = exporter.export("job", 1)
            self.assertEqual(len(result), 2)
            self.assertEqual(len(set(names)), 2)
            self.assertTrue(
                json.loads(pathlib.Path(folder, "job", "manifest.json").read_text())[
                    "review_required"
                ]
            )

    def test_post_without_output_is_failure(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            exporter, _, _ = self.exporter(folder, write=False)
            with self.assertRaisesRegex(ValueError, "No nonempty NC"):
                exporter.export("job", 1)

    def test_error_or_missing_toolpath_is_never_posted(self):
        import tempfile

        for field, value in [
            ("hasError", True),
            ("hasToolpath", False),
            ("error", "Generation failed"),
        ]:
            with tempfile.TemporaryDirectory() as folder:
                exporter, names, operations = self.exporter(folder)
                setattr(operations[0], field, value)
                with self.assertRaises(ValueError):
                    exporter.export("job", 1)
                self.assertEqual(names, [])

    def test_invalid_toolpath_is_never_posted(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            exporter, names, operations = self.exporter(folder)
            operations[0].isToolpathValid = False
            with self.assertRaises(ValueError):
                exporter.export("job", 1)
            self.assertEqual(names, [])

    def test_retract_note_alone_does_not_block_export(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            exporter, names, operations = self.exporter(folder)
            operations[0].warning = "Lifting retract height to safe height.\n"
            exporter.export("job", 1)
            self.assertEqual(len(names), 2)
            operations[1].warning = "Gouge detected.\n"
            with self.assertRaises(ValueError):
                exporter.export("job2", 1)


class PollingTests(unittest.TestCase):
    @staticmethod
    def _load_polling(fire=lambda: None):
        """Exercise the production polling functions without loading Fusion's GUI modules."""
        import ast
        import queue
        import threading
        import time
        import traceback
        import types
        import typing

        tree = ast.parse((ROOT / "test.py").read_text())
        functions = [
            n
            for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in ("handleServer", "_poll_server")
        ]
        namespace = {
            "threading": threading,
            "time": time,
            "traceback": traceback,
            "List": typing.List,
            "Optional": typing.Optional,
            "requests": types.SimpleNamespace(Session=object),
            "_job_processing": threading.Event(),
            "_job_queue": queue.Queue(),
            "_queue_log": lambda _: None,
            "_fire_job_queue_event": fire,
        }
        exec(
            compile(ast.Module(body=functions, type_ignores=[]), "test.py", "exec"),
            namespace,
        )
        return namespace

    @staticmethod
    def _server(name, calls, response):
        import types

        def post(url, **_):
            calls.append(name)
            if isinstance(response, Exception):
                raise response
            return response

        return types.SimpleNamespace(
            server_name=name, base_url="https://" + name + ".invalid", post=post
        )

    def test_stopping_runner_interrupts_poll_delay(self):
        import threading
        import time
        import types

        namespace = self._load_polling()
        calls = []
        idle = types.SimpleNamespace(status_code=204)
        stopped = threading.Event()
        worker = threading.Thread(
            target=namespace["handleServer"],
            args=("", stopped, [self._server("only", calls, idle)]),
            daemon=True,
        )
        worker.start()
        time.sleep(0.03)
        stopped.set()
        worker.join(timeout=0.25)
        self.assertFalse(
            worker.is_alive(),
            "Stopping must interrupt the polling delay before runner state is reset",
        )
        self.assertEqual(calls, [], "A stopped runner must not claim another job")

    def test_servers_are_polled_in_priority_order_and_a_down_server_is_skipped(self):
        import threading
        import types
        from unittest import mock

        queued = threading.Event()
        namespace = self._load_polling(fire=queued.set)
        calls = []
        job = {"id": 7, "kind": "plate:cam", "payload": {}}
        response = types.SimpleNamespace(
            status_code=200, raise_for_status=lambda: None, json=lambda: dict(job)
        )
        servers = [
            self._server("down", calls, ConnectionError("unreachable")),
            self._server("mit", calls, types.SimpleNamespace(status_code=204)),
            self._server("robotics", calls, response),
        ]
        stopped = threading.Event()
        real_wait = stopped.wait
        # Skip the 5 s poll delay so the cycle runs immediately.
        with mock.patch.object(stopped, "wait", lambda t=None: real_wait(0) if t == 5 else real_wait(t)):
            worker = threading.Thread(
                target=namespace["handleServer"], args=("", stopped, servers), daemon=True
            )
            worker.start()
            self.assertTrue(queued.wait(2), "A job from the reachable server must be queued")
            stopped.set()
            worker.join(timeout=2)

        self.assertEqual(calls[:3], ["down", "mit", "robotics"])
        queued_job, queued_session = namespace["_job_queue"].get_nowait()
        self.assertEqual(queued_job["id"], 7)
        self.assertIs(queued_session, servers[2], "The job must keep the server it came from")


if __name__ == "__main__":
    unittest.main()
