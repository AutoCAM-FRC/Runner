import importlib.util
import pathlib
import socket
import struct
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("http_retry", ROOT / "lib/http_retry.py")
http_retry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(http_retry)
# Keep the test quick: same retries, tiny waits.
http_retry.BACKOFF = 0.01


class Server:
    """A local server that misbehaves for the first few requests, as AutoCAM does while restarting."""

    def __init__(self, plan):
        self.plan = list(plan)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append((self.command, body))
                step = outer.plan.pop(0) if outer.plan else 200
                if step == "reset":
                    # Abort the connection with a TCP reset: Windows reports it as 10054.
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    self.connection.close()
                    self.close_connection = True
                    return
                self.send_response(step)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class RetryTests(unittest.TestCase):
    def run_against(self, plan, method="post"):
        server = Server(plan)
        self.addCleanup(server.close)
        session = http_retry.new_session()
        self.addCleanup(session.close)
        call = getattr(session, method)
        kwargs = {"files": {"data": (None, '{"error": null}', "application/json")}} if method == "post" else {}
        return server, call(server.url + "/api/jobs/complete", timeout=5, **kwargs)

    def test_a_dropped_connection_is_retried(self):
        server, response = self.run_against(["reset", 204])
        self.assertEqual(response.status_code, 204)
        self.assertEqual(len(server.requests), 2)
        # The retry sends the whole upload again.
        self.assertEqual(server.requests[0][1], server.requests[1][1])
        self.assertIn(b'{"error": null}', server.requests[1][1])

    def test_gateway_errors_while_restarting_are_retried(self):
        server, response = self.run_against([502, 503, 504, 200], method="get")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(server.requests), 4)

    def test_gives_up_after_about_ninety_seconds_of_tries(self):
        server, response = self.run_against([502] * 20, method="get")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(server.requests), http_retry.ATTEMPTS + 1)

    def test_real_errors_are_not_retried(self):
        for status in (400, 403, 409, 500):
            server, response = self.run_against([status], method="get")
            self.assertEqual(response.status_code, status)
            self.assertEqual(len(server.requests), 1)

    def test_backoff_stays_near_ninety_seconds(self):
        # 2, 4, 8, 16 then capped at 30: the waits a deploy has to finish within.
        waits = [min(2 * 2 ** (n - 1), http_retry.BACKOFF_MAX) for n in range(1, http_retry.ATTEMPTS + 1)]
        self.assertEqual(waits, [2, 4, 8, 16, 30, 30])
        self.assertLessEqual(sum(waits), 120)


if __name__ == "__main__":
    unittest.main()
