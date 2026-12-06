"""Tailscale webhook receiver: verify the signature, forward each event to ntfy.

Tailscale POSTs a JSON array of events and signs it with the endpoint's secret:

    Tailscale-Webhook-Signature: t=<unix seconds>,v1=<hex>

where v1 is HMAC-SHA256(secret, "<t>.<raw body>"). A request is forwarded only
if one v1 matches and t is within TOLERANCE_SECONDS of now, so an unsigned,
forged or replayed request never reaches ntfy.

A failed delivery to ntfy answers 502, and Tailscale retries a non-2xx, so an
ntfy outage delays notifications rather than dropping them.

Standard library only. The secrets are read once at startup from
$SECRETS_DIR/WEBHOOK_SECRET and $SECRETS_DIR/NTFY_TOKEN (default /secrets); a
rotation restarts the pod (Reloader).
"""

import hashlib
import hmac
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIGNATURE_HEADER = "Tailscale-Webhook-Signature"
MAX_BODY_BYTES = 64 * 1024
TOLERANCE_SECONDS = 300
NTFY_TIMEOUT_SECONDS = 10

log = logging.getLogger("tailscale-webhook")


def parse_signature(header):
    """Return (timestamp, [v1 digests]) or None if the header is malformed."""
    if not header:
        return None
    timestamp = None
    digests = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep or not value:
            return None
        if key == "t":
            if timestamp is not None or not value.isdigit():
                return None
            timestamp = int(value)
        elif key == "v1":
            digests.append(value.lower())
    if timestamp is None or not digests:
        return None
    return timestamp, digests


def verify(secret, header, body, now):
    """Return None if the request is authentic, else the rejection outcome."""
    if not header:
        return "missing_signature"
    parsed = parse_signature(header)
    if parsed is None:
        return "malformed_signature"
    timestamp, digests = parsed
    expected = hmac.new(
        secret, str(timestamp).encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if not any(hmac.compare_digest(expected, d) for d in digests):
        return "bad_signature"
    if abs(now - timestamp) > TOLERANCE_SECONDS:
        return "stale"
    return None


def post_to_ntfy(url, token, message):
    request = urllib.request.Request(
        url,
        data=message.encode("utf-8"),
        method="POST",
        headers={
            "Title": "Tailscale",
            "Authorization": "Bearer " + token,
        },
    )
    with urllib.request.urlopen(request, timeout=NTFY_TIMEOUT_SECONDS) as response:
        response.read()


def make_handler(secret, ntfy_url, ntfy_token, clock=time.time):
    class Handler(BaseHTTPRequestHandler):
        server_version = "tailscale-webhook"
        sys_version = ""

        def log_message(self, format, *args):
            pass

        def respond(self, status, outcome, types=()):
            body = (outcome + "\n").encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if outcome != "healthy":
                log.info(
                    "outcome=%s status=%d types=%s",
                    outcome,
                    status,
                    ",".join(types) or "-",
                )

        def do_GET(self):
            if self.path == "/healthz":
                self.respond(200, "healthy")
            else:
                self.respond(404, "not_found")

        def do_POST(self):
            if self.path != "/":
                self.respond(404, "not_found")
                return
            length = self.headers.get("Content-Length")
            if length is None or not length.isdigit():
                self.respond(411, "length_required")
                return
            if int(length) > MAX_BODY_BYTES:
                self.respond(413, "too_large")
                return
            body = self.rfile.read(int(length))

            rejection = verify(
                secret, self.headers.get(SIGNATURE_HEADER), body, clock()
            )
            if rejection:
                self.respond(401, rejection)
                return

            try:
                events = json.loads(body)
            except ValueError:
                self.respond(400, "bad_json")
                return
            if not isinstance(events, list):
                self.respond(400, "bad_json")
                return

            types = [str(e.get("type", "?")) for e in events if isinstance(e, dict)]
            try:
                for event in events:
                    if isinstance(event, dict) and event.get("message"):
                        post_to_ntfy(ntfy_url, ntfy_token, str(event["message"]))
            except (urllib.error.URLError, OSError) as err:
                if isinstance(err, urllib.error.HTTPError):
                    err.close()
                log.warning("ntfy delivery failed: %s", err)
                self.respond(502, "ntfy_error", types)
                return
            self.respond(200, "ok", types)

        def do_PUT(self):
            self.respond(405, "method_not_allowed")

        do_DELETE = do_PATCH = do_PUT

    return Handler


def read_secret_file(name):
    path = os.path.join(os.environ.get("SECRETS_DIR", "/secrets"), name)
    with open(path, encoding="utf-8") as f:
        value = f.read().strip()
    if not value:
        sys.exit("%s is empty" % path)
    return value


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    secret = read_secret_file("WEBHOOK_SECRET").encode("utf-8")
    ntfy_token = read_secret_file("NTFY_TOKEN")
    ntfy_url = os.environ["NTFY_URL"]
    port = int(os.environ.get("PORT", "8080"))

    server = ThreadingHTTPServer(
        ("", port), make_handler(secret, ntfy_url, ntfy_token)
    )
    log.info("listening on :%d, forwarding to %s", port, ntfy_url)
    server.serve_forever()


if __name__ == "__main__":
    main()
