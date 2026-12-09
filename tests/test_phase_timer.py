import importlib.util
import pathlib
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    "phase_timer", pathlib.Path(__file__).resolve().parents[1] / "lib" / "phase_timer.py")
phase_timer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phase_timer)


class PhaseTimerTests(unittest.TestCase):
    def test_logs_each_phase_since_the_last_mark_and_the_total(self):
        ticks = iter([0.0, 2.5, 10.0, 11.0])
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "t.log"
            timer = phase_timer.PhaseTimer("job 9", path=str(path), clock=lambda: next(ticks))
            timer.mark("import")
            timer.mark("toolpaths")
            timer.finish()
            self.assertEqual(path.read_text().splitlines(),
                             ["job 9 import: 2.5s", "job 9 toolpaths: 7.5s", "job 9 total: 11.0s"])

    def test_an_unwritable_log_never_fails_the_job(self):
        timer = phase_timer.PhaseTimer("job 9", path="/nonexistent/dir/t.log")
        timer.mark("import")
        self.assertEqual(timer.phases[0][0], "import")


if __name__ == "__main__":
    unittest.main()
