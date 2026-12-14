"""Simulate a receiver that appends every request and loses the first reply."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .ledger import Ledger
from .model import Blocked, Evidence, Ticket


class _Inbox:
    """An offline test double with no built-in deduplication."""

    def __init__(self) -> None:
        self.receipts: list[Evidence] = []

    def deliver(self, ticket: Ticket, payload: bytes) -> Evidence:
        receipt = Evidence(ticket, "accepted", f"msg-{len(self.receipts) + 1}")
        self.receipts.append(receipt)
        if len(self.receipts) == 1:
            raise TimeoutError("receiver committed, reply lost")
        return receipt

    def lookup(self, attempt_id: str) -> Evidence:
        return next(e for e in self.receipts if e.ticket.attempt_id == attempt_id)


def experiment() -> dict[str, int | str]:
    """Run a real local retry and an independent readback, without a network."""
    key, target, body = "report-42", "demo-inbox", b"report is ready"
    plain, guarded = _Inbox(), _Inbox()
    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.db"
        ledger = Ledger.initialize(path)
        try:
            ledger.run(key, target, body, guarded.deliver)
        except TimeoutError:
            pass

        # A fresh process could find the ticket through pending() after a crash.
        reopened = Ledger(path)
        pending = reopened.pending()
        ticket = pending[0].ticket
        try:
            reopened.run(key, target, body, guarded.deliver)
        except Blocked as exc:
            blocked = exc.record.state
        else:
            raise RuntimeError("unconfirmed attempt was sent again")
        observation = guarded.lookup(ticket.attempt_id)
        resolved = reopened.resolve(observation)

        # Control: redeliver the same request on timeout, with no gate.
        try:
            plain.deliver(ticket, body)
        except TimeoutError:
            plain.deliver(ticket, body)

        return {
            "unguarded_deliveries": len(plain.receipts),
            "guarded_deliveries": len(guarded.receipts),
            "state_on_retry": blocked,
            "readback": resolved.state,
            "pending_after": len(reopened.pending()),
        }


def show(as_json: bool) -> None:
    result = experiment()
    if as_json:
        print(json.dumps(result, sort_keys=True))
        return
    print("Offline demo  /  The receiver saved a message, but its reply was lost.")
    print(f"  Blind retry      {result['unguarded_deliveries']} deliveries")
    print(f"  RetryFence       {result['guarded_deliveries']} delivery")
    print(f"  On retry         {result['state_on_retry']} (blocked)")
    print(f"  After readback   {result['readback']} ({result['pending_after']} pending)")
