"""Choosing between one small cutter and a rough-plus-rest pocket by time."""

import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load():
    adsk = types.ModuleType("adsk")
    adsk.doEvents = lambda: None
    adsk.core = types.SimpleNamespace()
    adsk.cam = types.SimpleNamespace()
    sys.modules.update({"adsk": adsk, "adsk.core": adsk.core, "adsk.cam": adsk.cam})
    for name in ("addin", "addin.lib", "addin.commands", "addin.workflows"):
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.partition(".")[2])] if "." in name else [str(ROOT)]
        sys.modules[name] = package
    spec = importlib.util.spec_from_file_location(
        "addin.commands.PocketPlan", ROOT / "commands" / "PocketPlan.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PocketPlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = load()

    def test_each_run_of_one_tool_costs_one_change(self):
        self.assertEqual(self.plan.tool_runs([]), 0)
        self.assertEqual(self.plan.tool_runs(["d9", "d29", "e244", "e125", "e244"]), 5)
        self.assertEqual(self.plan.tool_runs(["e244", "e244", "e125"]), 2)

    def test_plan_time_adds_two_minutes_per_bit_swap(self):
        ops = [("d9", 30.0), ("e125", 600.0), ("e244", 300.0)]
        self.assertEqual(self.plan.plan_seconds(ops), 930.0 + 3 * 120)

    def test_split_wins_only_when_it_saves_time_after_swaps(self):
        single = self.plan.plan_seconds([("e125", 900.0), ("e244", 300.0)])
        fast_split = self.plan.plan_seconds([("e244", 250.0), ("e125", 100.0), ("e244", 300.0)])
        slow_split = self.plan.plan_seconds([("e244", 500.0), ("e125", 300.0), ("e244", 300.0)])
        self.assertEqual(self.plan.choose(single, fast_split), "split")
        self.assertEqual(self.plan.choose(single, slow_split), "single")
        self.assertEqual(self.plan.choose(single, single), "single")

    def test_ops_are_sorted_into_plans_by_name(self):
        from_name = self.plan.role
        self.assertEqual(from_name("Pocket 1 (Polycarb 0.125)"), "single")
        self.assertEqual(from_name("Pocket rough (Polycarb 0.244)"), "split")
        self.assertEqual(from_name("Pocket rest (Polycarb 0.125)"), "split")
        self.assertIsNone(from_name("2D Contour2 (9)"))


if __name__ == "__main__":
    unittest.main()


class FakeParam:
    def __init__(self, value):
        self.value = type("V", (), {"value": value})()


class FakeOp:
    def __init__(self, name, strategy, kind, diameter, seconds, warning=""):
        self.name, self.strategy, self.warning, self.error = name, strategy, warning, ""
        self.seconds = seconds
        self.isSuppressed = False
        self.isGenerating = False
        self.hasToolpath = seconds > 0
        values = {"tool_type": FakeParam(kind), "tool_diameter": FakeParam(diameter)}
        self.tool = type("T", (), {"parameters": type("P", (), {"itemByName": staticmethod(values.get)})()})()


class FakeCam:
    def __init__(self, ops):
        self.ops = ops
        self.setups = type("S", (), {"item": lambda _, i: type("Setup", (), {"operations": ops})()})()
        self.timed_with_empty_drill = False

    def generateAllToolpaths(self, skipValid=True):
        pass

    def generateToolpath(self, op):
        pass

    def getMachiningTime(self, op, feed, rapid, change):
        if any(o.strategy == "drill" and not o.hasToolpath and not o.isSuppressed for o in self.ops):
            # Fusion cannot build rest material while an empty drill is active.
            self.timed_with_empty_drill = True
        return type("M", (), {"machiningTime": op.seconds})()


class ChoosePocketPlanTests(unittest.TestCase):
    def setUp(self):
        self.plan = load()
        sys.modules["adsk"].core.Application = type(
            "A", (), {"get": staticmethod(lambda: type("App", (), {"log": staticmethod(print)})())})

    def ops(self, rest_seconds):
        return [
            FakeOp("Drill #F", "drill", "drill", 0.65, 0, warning="No holes to drill.\n"),
            FakeOp("Drill #9", "drill", "drill", 0.50, 30),
            FakeOp("Pocket 1 (0.125)", "pocket_clearing", "flat end mill", 0.3175, 900),
            FakeOp("Pocket rough (0.244)", "pocket_clearing", "flat end mill", 0.62, 100),
            FakeOp("Pocket rest (0.125)", "pocket_clearing", "flat end mill", 0.3175, rest_seconds),
            FakeOp("2D Contour2", "contour2d", "flat end mill", 0.62, 300),
        ]

    def test_empty_drills_are_suppressed_before_timing(self):
        ops = self.ops(300)
        cam = FakeCam(ops)
        chosen, times = self.plan.choose_pocket_plan(cam)
        self.assertTrue(ops[0].isSuppressed)
        self.assertFalse(cam.timed_with_empty_drill)
        self.assertEqual(chosen, "split")
        self.assertEqual(times, {"single": 30 + 900 + 300 + 3 * 120, "split": 30 + 100 + 300 + 300 + 4 * 120})
        self.assertEqual([o.isSuppressed for o in ops[2:5]], [True, False, False])

    def test_split_loses_when_swaps_cost_more_than_it_saves(self):
        ops = self.ops(700)
        chosen, _ = self.plan.choose_pocket_plan(FakeCam(ops))
        self.assertEqual(chosen, "single")
        self.assertEqual([o.isSuppressed for o in ops[2:5]], [False, True, True])
