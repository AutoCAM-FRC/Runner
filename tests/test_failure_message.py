import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("job_status", ROOT / "workflows/job_status.py")
job_status = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job_status)


class Session:
    base_url = "https://autocam.example"

    def __init__(self):
        self.sent = None

    def post(self, url, files, timeout):
        self.sent = files["data"][1]
        return type("R", (), {"raise_for_status": lambda self: None})()


class FailureMessageTests(unittest.TestCase):
    def test_plain_error_unchanged(self):
        self.assertEqual(job_status.failure_message(RuntimeError("Tool too short")), "Tool too short")
        self.assertEqual(job_status.failure_message("Tool too short"), "Tool too short")

    def test_names_the_saved_file(self):
        error = RuntimeError("Tool too short")
        error.saved_to = '"Plate5Job9 FAILED" in the AutoCAM Drop folder'
        self.assertEqual(
            job_status.failure_message(error),
            'Tool too short.\n\nThe Fusion file is saved as "Plate5Job9 FAILED" in the AutoCAM Drop folder.',
        )

    def test_sentence_already_ended_gets_no_extra_stop(self):
        error = RuntimeError("Arrange this plate again.")
        error.saved_to = '"Plate5ArrangeJob9 FAILED" in the AutoCAM Drop folder'
        self.assertTrue(job_status.failure_message(error).startswith("Arrange this plate again.\n\nThe"))

    def test_long_error_keeps_the_note(self):
        error = RuntimeError("x" * 5000)
        error.saved_to = '"Plate5Job9 FAILED" in the AutoCAM Drop folder'
        message = job_status.failure_message(error)
        self.assertLessEqual(len(message), 2000)
        self.assertTrue(message.endswith("AutoCAM Drop folder."))

    def test_send_job_error_reports_it(self):
        session = Session()
        error = ValueError("Bad stock")
        error.saved_to = '"Tube3Job4 FAILED" in the AutoCAM Drop folder'
        job_status.send_job_error(session, error)
        self.assertIn("Tube3Job4 FAILED", session.sent)
        self.assertIn('"excess_parts": []', session.sent)


if __name__ == "__main__":
    unittest.main()
