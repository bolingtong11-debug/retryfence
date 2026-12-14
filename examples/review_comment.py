"""Simulate posting one automated review per revision, then losing the HTTP reply.

Run from the source tree with: python -m examples.review_comment
Only binds to IPv4 loopback, using an ephemeral port. No service account is used.
"""

from __future__ import annotations

import json
from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from retryfence import Blocked, Evidence, Ledger, Ticket, fingerprint


def run_example() -> dict:
    # The receiver accepts *every* POST. Its GET result is independent of the sender's DB.
    received = []

    class Inbox(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            body = self.rfile.read(length)
            received.append(
                {
                    "id": f"review-{len(received) + 1}",
                    "key": self.headers["X-Operation"],
                    "attempt": self.headers["X-Attempt"],
                    "target": self.path.removeprefix("/comments/"),
                    "digest": fingerprint(body),
                }
            )
            # Simulate the connection closing *after* commit and *before* any response.
            self.close_connection = True

        def do_GET(self):
            result = next(
                (item for item in received if self.path == "/lookup/" + item["attempt"]), None
            )
            if result is None:
                self.send_error(404)
                return
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Inbox) as server, TemporaryDirectory() as tmp:
        server.timeout = 3

        def connect():
            return HTTPConnection("127.0.0.1", server.server_port, timeout=3)

        def post(ticket: Ticket, payload: bytes) -> Evidence:
            with closing(connect()) as conn:
                conn.request(
                    "POST",
                    "/comments/" + ticket.target,
                    payload,
                    {
                        "X-Operation": ticket.key,
                        "X-Attempt": ticket.attempt_id,
                    },
                )
                conn.getresponse()  # This test server always drops the response.
                raise RuntimeError("test server unexpectedly sent a reply")

        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        try:
            path = Path(tmp) / "reviews.sqlite"
            ledger = Ledger.initialize(path)
            # One logical review of one revision. The retry must preserve this key.
            args = ("review-42-rev-a17", "pull-42", b"Missing test for empty input")
            try:
                ledger.run(*args, post)
            except (RemoteDisconnected, ConnectionResetError):
                pass

            reopened = Ledger(path)
            try:
                reopened.run(*args, post)
            except Blocked as exc:
                pending = exc.record
            else:
                raise RuntimeError("retry unexpectedly dispatched")

            # Real integrations must check provider identity, authorization and terminal state.
            # A timeout, 404 or ambiguous lookup must leave the operation pending.
            with closing(connect()) as conn:
                conn.request("GET", "/lookup/" + pending.ticket.attempt_id)
                response = conn.getresponse()
                if response.status != 200:
                    raise RuntimeError("cannot confirm remote state")
                item = json.loads(response.read())

            ticket = Ticket(item["key"], item["target"], item["digest"], item["attempt"])
            if ticket != pending.ticket:
                raise RuntimeError("provider returned a different review")
            resolved = reopened.resolve(Evidence(ticket, "accepted", item["id"]))
            return {
                "posts_received": len(received),
                "state_on_retry": pending.state,
                "verified_reference": resolved.reference,
                "final_state": resolved.state,
                "pending_after": len(reopened.pending()),
            }
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    print(json.dumps(run_example(), indent=2))
