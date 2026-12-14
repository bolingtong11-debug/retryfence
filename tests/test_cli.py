import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from retryfence import fingerprint


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test data.db"
        self.invoke("init")
        self.payload = b"unprinted sample bytes\n"

    def invoke(self, cmd, *args, data=b"", code=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "retryfence", cmd, self.db, *args],
            input=data,
            capture_output=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(code, proc.returncode, proc.stderr)
        self.assertNotIn(b"unprinted sample", proc.stderr + proc.stdout)
        if code:
            self.assertFalse(proc.stdout)
            error = json.loads(proc.stderr)
            self.assertEqual("stop", error["decision"])
            return error
        self.assertFalse(proc.stderr)
        return json.loads(proc.stdout)

    def start(self, code=0):
        return self.invoke("start", "k", "dest", "-", data=self.payload, code=code)

    def test_offline_demo(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "retryfence", "demo", "--json"],
            capture_output=True,
            timeout=15,
            check=True,
        )
        self.assertEqual(
            {
                "guarded_deliveries": 1,
                "unguarded_deliveries": 2,
                "state_on_retry": "unknown",
                "readback": "accepted",
                "pending_after": 0,
            },
            json.loads(proc.stdout),
        )

    def test_timeout_readback_and_duplicate_exit_codes(self):
        result = self.start()
        self.assertEqual("dispatch", result["decision"])
        ticket = result["ticket"]
        self.assertEqual("unknown", self.start(10)["error"])
        self.assertEqual(ticket, self.invoke("pending")["records"][0]["ticket"])
        evidence = {"ticket": ticket, "outcome": "accepted", "reference": "confirmed:1"}
        reply = self.invoke("resolve", "-", data=json.dumps(evidence).encode())
        self.assertEqual("accepted", reply["record"]["state"])
        self.assertEqual(reply["record"], self.invoke("status", "k"))
        self.assertEqual([], self.invoke("pending")["records"])
        self.assertEqual("accepted", self.start(11)["error"])
        self.invoke("start", "k", "dest", "-", data=b"other", code=12)

    def test_file_input_terminal_rejection_and_stale_receipt(self):
        file = self.root / "payload"
        body = self.payload * 5000
        file.write_bytes(body)
        ticket = self.invoke("start", "k", "dest", file)["ticket"]
        self.assertEqual(fingerprint(body), ticket["sha256"])
        reply = self.root / "receipt.json"
        evidence = {
            "ticket": ticket,
            "outcome": "not_applied",
            "reference": "terminal",
            "prior_stopped": True,
        }
        reply.write_text(json.dumps(evidence))
        self.invoke("resolve", reply)
        self.invoke("start", "k", "dest", file)
        self.invoke("resolve", reply, code=12)
        rows = self.invoke("history", "k")["records"]
        self.assertEqual(["not_applied", "unknown"], [r["state"] for r in rows])

    def test_malformed_evidence_fails_closed(self):
        ticket = self.start()["ticket"]
        obj = {"ticket": ticket, "outcome": "not_applied", "reference": "terminal"}
        for data in (
            b"[]",
            b"{",
            b"\xff",
            b" " * 16385,
            b'{"ticket":1,"ticket":2}',
            json.dumps(obj).encode(),
            json.dumps(dict(obj, prior_stopped=1)).encode(),
            json.dumps(dict(obj, outcome="accepted", secret="unexpected")).encode(),
            json.dumps(dict(obj, outcome="accepted", ticket={"key": "k"})).encode(),
        ):
            self.invoke("resolve", "-", data=data, code=13)
        self.start(10)

    def test_other_exit_codes(self):
        self.invoke("init", code=14)
        self.invoke("status", "unknown", code=15)
        self.invoke("start", "k", "dest", self.root / "absent", code=16)
        self.assertEqual([], self.invoke("pending")["records"])

    def test_dry_run_and_retryable_do_not_dispatch(self):
        ticket = self.start()["ticket"]
        data = json.dumps(
            {
                "ticket": ticket,
                "outcome": "not_applied",
                "reference": "no-42",
                "prior_stopped": True,
            }
        ).encode()
        before = self.db.read_bytes()
        result = self.invoke("resolve", "-", "--dry-run", data=data)
        self.assertEqual("would_record", result["decision"])
        self.assertEqual("unknown", result["current"]["state"])
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual([], self.invoke("retryable")["records"])
        self.start(10)
        self.invoke("resolve", "-", data=data)
        self.assertEqual(
            "unchanged", self.invoke("resolve", "-", "--dry-run", data=data)["decision"]
        )
        self.assertEqual(ticket, self.invoke("retryable")["records"][0]["ticket"])
        self.start()
        self.assertEqual([], self.invoke("retryable")["records"])
        self.invoke("resolve", "-", "--dry-run", data=data, code=12)

    def test_default_demo_shows_observed_counts(self):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "retryfence", "demo"],
            capture_output=True,
            timeout=15,
            check=True,
            text=True,
        )
        self.assertIn("2 deliveries", proc.stdout)
        self.assertIn("1 delivery", proc.stdout)
        self.assertIn("accepted (0 pending)", proc.stdout)
