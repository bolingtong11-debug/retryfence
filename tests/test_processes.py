"""Real child processes, abrupt termination and competing decisions."""

import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from retryfence import Blocked, Conflict, Evidence, Ledger

# stderr is captured. No processes are signalled outside these test children.
_CRASH = """
import os
import sys
from retryfence import Ledger
db, sink, phase = sys.argv[1:]
ticket = Ledger(db).start("request", "box", b"data")
if phase == "after":
    with open(sink, "w") as output:
        output.write(ticket.attempt_id)
        output.flush()
        os.fsync(output.fileno())
os._exit(37)
"""


class ProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "ledger.db"
        self.ledger = Ledger.initialize(self.db)

    def crash(self, phase):
        sink = self.root / "receiver"
        child = subprocess.run(
            [sys.executable, "-B", "-c", _CRASH, self.db, sink, phase],
            check=False,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(37, child.returncode, child.stderr)
        reopened = Ledger(self.db)
        with self.assertRaises(Blocked):
            reopened.start("request", "box", b"data")
        (attempt,) = reopened.pending()
        self.assertEqual("unknown", attempt.state)
        return sink, attempt.ticket

    def test_crash_before_effect_keeps_even_an_unsent_operation_pending(self):
        sink, _ = self.crash("before")
        self.assertFalse(sink.exists())

    def test_crash_after_receiver_commit_then_readback(self):
        sink, ticket = self.crash("after")
        self.assertEqual(ticket.attempt_id, sink.read_text())
        self.ledger.resolve(Evidence(ticket, "accepted", "receiver:1"))
        self.assertEqual([], self.ledger.pending())

    def test_only_one_process_wins_each_round(self):
        # Bound workers and use a barrier rather than relying on a sleep.
        count = 8
        barrier = Barrier(count, timeout=20)

        def run(_):
            barrier.wait()
            return subprocess.run(
                [sys.executable, "-B", "-m", "retryfence", "start", self.db, "report", "box", "-"],
                input=b"hi",
                capture_output=True,
                timeout=20,
                check=False,
            )

        with ThreadPoolExecutor(max_workers=count) as pool:
            for iteration in (1, 2):
                batch = list(pool.map(run, range(count)))
                self.assertEqual(
                    Counter({10: count - 1, 0: 1}), Counter(p.returncode for p in batch)
                )
                (winner,) = [p for p in batch if p.returncode == 0]
                (held,) = self.ledger.pending()
                self.assertEqual(held.number, iteration)
                self.assertEqual(held.ticket.as_dict(), json.loads(winner.stdout)["ticket"])
                self.ledger.resolve(Evidence(held.ticket, "not_applied", f"ref-{iteration}", True))

    def test_competing_decisions_cannot_both_win(self):
        ticket = self.ledger.start("report", "box", b"hi")
        options = [Evidence(ticket, "accepted", "yes"), Evidence(ticket, "not_applied", "no", True)]
        barrier = Barrier(2, timeout=20)

        def resolve(evidence):
            barrier.wait()
            try:
                return Ledger(self.db).resolve(evidence)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(resolve, options))
        (winner,) = [r for r in results if r is not None]
        self.assertEqual(winner, self.ledger.status("report"))
