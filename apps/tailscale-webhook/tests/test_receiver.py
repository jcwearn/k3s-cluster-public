import hashlib
import hmac
import http.client
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "data"))

import receiver  # noqa: E402

SECRET = b"test-secret"
TOKEN = "tk_test"
NOW = 1_800_000_000


def sign(body, timestamp=NOW, secret=SECRET):
    digest = hmac.new(
        secret, str(timestamp).encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return "t=%d,v1=%s" % (timestamp, digest)


class StubNtfy:
    """A local ntfy that records what it was sent and answers `status`."""

    def __init__(self):
        self.requests = []
        self.status = 200
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                stub.requests.append((self.path, dict(self.headers), body))
                self.send_response(stub.status)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/tailscale" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.ntfy = StubNtfy()
        handler = receiver.make_handler(
            SECRET, self.ntfy.url, TOKEN, clock=lambda: NOW
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.ntfy.close()

    def request(self, method, path, body=b"", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port)
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        text = response.read().decode().strip()
        conn.close()
        return response.status, text

    def post(self, body, signature):
        headers = {}
        if signature is not None:
            headers[receiver.SIGNATURE_HEADER] = signature
        return self.request("POST", "/", body, headers)

    def events(self, *messages):
        return json.dumps(
            [{"type": "test", "message": m} for m in messages]
        ).encode()

    def test_valid_signature_is_forwarded(self):
        body = self.events("node joined", "key expiring")
        self.assertEqual(self.post(body, sign(body)), (200, "ok"))
        self.assertEqual(len(self.ntfy.requests), 2)
        path, headers, sent = self.ntfy.requests[0]
        self.assertEqual(path, "/tailscale")
        self.assertEqual(sent, b"node joined")
        self.assertEqual(headers["Title"], "Tailscale")
        self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)

    def test_any_matching_v1_is_accepted(self):
        body = self.events("hello")
        signature = "t=%d,v1=%s,%s" % (NOW, "0" * 64, sign(body).split(",")[1])
        self.assertEqual(self.post(body, signature), (200, "ok"))

    def test_bad_signature_is_rejected(self):
        body = self.events("hello")
        status, outcome = self.post(body, sign(body, secret=b"wrong"))
        self.assertEqual((status, outcome), (401, "bad_signature"))
        self.assertEqual(self.ntfy.requests, [])

    def test_tampered_body_is_rejected(self):
        body = self.events("hello")
        self.assertEqual(
            self.post(self.events("goodbye"), sign(body)), (401, "bad_signature")
        )

    def test_missing_signature_is_rejected(self):
        self.assertEqual(
            self.post(self.events("hello"), None), (401, "missing_signature")
        )
        self.assertEqual(self.ntfy.requests, [])

    def test_malformed_signature_is_rejected(self):
        body = self.events("hello")
        for header in ("garbage", "t=abc,v1=00", "v1=00", "t=1", "t=1,t=2,v1=00"):
            with self.subTest(header=header):
                self.assertEqual(
                    self.post(body, header), (401, "malformed_signature")
                )
        self.assertEqual(self.ntfy.requests, [])

    def test_stale_timestamp_is_rejected(self):
        body = self.events("hello")
        old = NOW - receiver.TOLERANCE_SECONDS - 1
        self.assertEqual(self.post(body, sign(body, old)), (401, "stale"))
        self.assertEqual(self.ntfy.requests, [])

    def test_future_timestamp_is_rejected(self):
        body = self.events("hello")
        future = NOW + receiver.TOLERANCE_SECONDS + 1
        self.assertEqual(self.post(body, sign(body, future)), (401, "stale"))

    def test_timestamp_within_tolerance_is_accepted(self):
        body = self.events("hello")
        edge = NOW - receiver.TOLERANCE_SECONDS
        self.assertEqual(self.post(body, sign(body, edge)), (200, "ok"))

    def test_oversized_body_is_rejected(self):
        body = b"[" + b" " * receiver.MAX_BODY_BYTES + b"]"
        self.assertEqual(self.post(body, sign(body)), (413, "too_large"))

    def test_ntfy_failure_returns_502(self):
        self.ntfy.status = 500
        body = self.events("hello")
        self.assertEqual(self.post(body, sign(body)), (502, "ntfy_error"))

    def test_signed_non_array_is_rejected(self):
        body = b'{"message": "hello"}'
        self.assertEqual(self.post(body, sign(body)), (400, "bad_json"))
        self.assertEqual(self.ntfy.requests, [])

    def test_event_without_message_is_skipped(self):
        body = json.dumps([{"type": "test"}]).encode()
        self.assertEqual(self.post(body, sign(body)), (200, "ok"))
        self.assertEqual(self.ntfy.requests, [])

    def test_healthz(self):
        self.assertEqual(self.request("GET", "/healthz"), (200, "healthy"))

    def test_other_paths_and_methods(self):
        body = self.events("hello")
        self.assertEqual(
            self.request("POST", "/other", body, {receiver.SIGNATURE_HEADER: sign(body)}),
            (404, "not_found"),
        )
        self.assertEqual(self.request("GET", "/"), (404, "not_found"))
        self.assertEqual(self.request("PUT", "/"), (405, "method_not_allowed"))


if __name__ == "__main__":
    unittest.main()
