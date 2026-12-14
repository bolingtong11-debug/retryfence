from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from retryfence import (
    Blocked,
    Conflict,
    Evidence,
    Invalid,
    Ledger,
    Missing,
    StorageError,
    Ticket,
    fingerprint,
)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local ?#% 测试.db"
        self.ledger = Ledger.initialize(self.path)
        self.args = ("build:7", "reviews", b"new artifact")

    def test_exclusive_setup_and_permissions(self):
        with self.assertRaises(StorageError):
            Ledger.initialize(self.path)
        if os.name == "posix":
            self.assertEqual(0, self.path.stat().st_mode & 0o077)
        self.assertEqual([], self.ledger.pending())

    def test_mistyped_path_never_becomes_a_new_ledger(self):
        wrong = self.path.with_suffix(".typo")
        for operation in (lambda: Ledger(wrong).start(*self.args), lambda: Ledger(wrong).pending()):
            with self.assertRaises(StorageError):
                operation()
            self.assertFalse(wrong.exists())

    def test_foreign_or_damaged_file_rejected(self):
        foreign = self.path.with_suffix(".other")
        with sqlite3.connect(foreign) as cx:
            cx.execute("CREATE TABLE unrelated (n)")
        cx.close()
        damaged = self.path.with_suffix(".damaged")
        damaged.write_bytes(b"no database here")
        for path in (foreign, damaged):
            before = path.read_bytes()
            with self.assertRaises(StorageError):
                Ledger(path).start(*self.args)
            self.assertEqual(before, path.read_bytes())

    def test_incompatible_future_version_is_rejected(self):
        with sqlite3.connect(self.path) as cx:
            cx.execute("PRAGMA user_version=999")
        cx.close()
        with self.assertRaises(StorageError):
            self.ledger.start(*self.args)

    def test_writer_contention_fails_closed(self):
        cx = sqlite3.connect(self.path)
        self.addCleanup(cx.close)
        cx.execute("BEGIN IMMEDIATE")
        calls = []
        with self.assertRaises(StorageError):
            Ledger(self.path, timeout=0).run(*self.args, lambda *args: calls.append(1))
        cx.rollback()
        self.assertEqual([], calls)
        self.assertEqual([], self.ledger.pending())

    def test_input_validation(self):
        for path in ("", ":memory:", "bad\x00path", 42):
            with self.assertRaises(Invalid):
                Ledger(path)
        for seconds in (-1, float("nan"), float("inf"), 7200):
            with self.assertRaises(Invalid):
                Ledger(self.path, timeout=seconds)
        for key in ("", "k\n", "../file", "a@b", "x" * 161, None, []):
            with self.assertRaises(Invalid):
                self.ledger.start(key, "demo", b"ok")
        for digest in ("0" * 63, "z" * 64, "B" * 64):
            with self.assertRaises(Invalid):
                self.ledger.start_digest("a", "b", digest)
        with self.assertRaises(Invalid):
            self.ledger.start("a", "b", "forgot to encode")
        with self.assertRaises(Invalid):
            self.ledger.run(*self.args, None)
        self.assertEqual([], self.ledger.pending())

    def test_empty_key_lookup_and_history(self):
        with self.assertRaises(Missing):
            self.ledger.status("nothing")
        with self.assertRaises(Missing):
            self.ledger.resolve(Evidence(Ticket.new("nothing", "box", "0" * 64), "accepted", "r"))
        self.assertEqual([], self.ledger.history("nothing"))

    def test_no_payload_storage(self):
        body = b"confidential content should stay out of every SQLite page" * 200
        ticket = self.ledger.start("k", "box", body)
        self.assertEqual(hashlib.sha256(body).hexdigest(), ticket.sha256)
        self.assertNotIn(body[:40], self.path.read_bytes())
        self.assertNotIn(body[:40].decode(), str(self.ledger.status("k").as_dict()))

    def test_reservation_is_durable_before_call_and_lock_is_released(self):
        def send(ticket, data):
            self.assertEqual(data, self.args[2])
            self.assertEqual(ticket, Ledger(self.path).status(ticket.key).ticket)
            Ledger(self.path, timeout=0).start("another", "box", b"independent")
            return Evidence(ticket, "accepted", "reply:1")

        result = self.ledger.run(*self.args, send)
        self.assertEqual("accepted", result.state)
        self.assertEqual("reply:1", result.reference)
        self.assertEqual(result, Ledger(self.path).status(self.args[0]))
        self.assertEqual(["another"], [r.ticket.key for r in self.ledger.pending()])

    def test_timeout_then_verified_readback(self):
        remote = []

        def send(ticket, data):
            remote.append(Evidence(ticket, "accepted", "ack:7"))
            raise TimeoutError("lost response")

        with self.assertRaises(TimeoutError):
            self.ledger.run(*self.args, send)
        reopened = Ledger(self.path)
        with self.assertRaises(Blocked) as err:
            reopened.run(*self.args, send)
        self.assertEqual("unknown", err.exception.record.state)
        self.assertEqual(1, len(reopened.pending()))
        recorded = reopened.resolve(remote[0])
        self.assertEqual(recorded, reopened.resolve(remote[0]))
        with self.assertRaises(Blocked) as err:
            reopened.run(*self.args, send)
        self.assertEqual("accepted", err.exception.record.state)
        self.assertEqual([], reopened.pending())
        self.assertEqual(1, len(remote))

    def test_malformed_response_or_wrong_ticket_keeps_attempt_unknown(self):
        other = self.ledger.start("other", "box", b"other")
        for key, value in (("bad", True), ("wrong", Evidence(other, "accepted", "ref"))):
            with self.assertRaises(Invalid):
                self.ledger.run(key, "box", b"", lambda *_, value=value: value)
        self.assertEqual(3, len(self.ledger.pending()))

    def test_bad_evidence_cannot_unlock_dispatch(self):
        ticket = self.ledger.start(*self.args)
        for unsafe in (False, None, 1, "true"):
            with self.assertRaises(Invalid):
                Evidence(ticket, "not_applied", "negative", prior_stopped=unsafe)
        for outcome, ref in (
            ("timeout", "t"),
            ("accepted", ""),
            ("unknown", "a"),
            ("accepted", "bad\tref"),
        ):
            with self.assertRaises(Invalid):
                Evidence(ticket, outcome, ref)
        with self.assertRaises(Invalid):
            self.ledger.resolve(None)
        with self.assertRaises(Blocked):
            self.ledger.start(*self.args)

    def test_all_four_identity_fields_must_match(self):
        ticket = self.ledger.start(*self.args)
        self.ledger.start("other", "reviews", b"new artifact")
        for change in (
            {"target": "wrong"},
            {"key": "other"},
            {"sha256": fingerprint(b"different")},
            {"attempt_id": "0" * 32},
        ):
            with self.assertRaises(Conflict):
                self.ledger.resolve(Evidence(replace(ticket, **change), "accepted", "ref"))
        self.assertEqual(2, len(self.ledger.pending()))

    def test_same_key_cannot_change_identity_in_any_state(self):
        def check():
            for target, body in (("other", self.args[2]), (self.args[1], b"different")):
                with self.assertRaises(Conflict):
                    self.ledger.start(self.args[0], target, body)

        first = self.ledger.start(*self.args)
        check()
        self.ledger.resolve(Evidence(first, "not_applied", "rejected", prior_stopped=True))
        check()
        next_ticket = self.ledger.start(*self.args)
        self.ledger.resolve(Evidence(next_ticket, "accepted", "ref"))
        check()

    def test_only_checked_terminal_non_application_can_admit_another_attempt(self):
        one = self.ledger.start(*self.args)
        negative = Evidence(one, "not_applied", "rejection:1", prior_stopped=True)
        record = self.ledger.resolve(negative)
        self.assertEqual(record, self.ledger.resolve(negative))
        self.assertEqual([], self.ledger.pending())
        two = self.ledger.start(*self.args)
        self.assertNotEqual(one.attempt_id, two.attempt_id)
        for stale in (negative, Evidence(one, "accepted", "late")):
            with self.assertRaises(Conflict):
                self.ledger.resolve(stale)
        with self.assertRaises(Blocked):
            self.ledger.start(*self.args)
        final = self.ledger.resolve(Evidence(two, "accepted", "ok"))
        self.assertEqual(2, final.number)
        self.assertEqual([record, final], self.ledger.history(one.key))

    def test_cannot_overwrite_accepted_decision(self):
        ticket = self.ledger.start(*self.args)
        saved = self.ledger.resolve(Evidence(ticket, "accepted", "id1"))
        for revised in (
            Evidence(ticket, "accepted", "id2"),
            Evidence(ticket, "not_applied", "bad", prior_stopped=True),
        ):
            with self.assertRaises(Conflict):
                self.ledger.resolve(revised)
        self.assertEqual(saved, self.ledger.status(ticket.key))

    def test_preflight_never_authorizes_later_conflicting_decision(self):
        ticket = self.ledger.start(*self.args)
        negative = Evidence(ticket, "not_applied", "no-1", prior_stopped=True)
        self.assertEqual("unknown", self.ledger.check(negative).state)
        self.ledger.resolve(Evidence(ticket, "accepted", "ok"))
        with self.assertRaises(Conflict):
            self.ledger.resolve(negative)
        self.assertEqual([], self.ledger.retryable())

    def test_lost_decision_write_cannot_be_reported_as_success(self):
        ticket = self.ledger.start(*self.args)
        cx = sqlite3.connect(self.path)
        self.addCleanup(cx.close)
        cx.execute(
            "CREATE TRIGGER discard BEFORE UPDATE ON attempts BEGIN SELECT RAISE(IGNORE); END"
        )
        cx.commit()
        with self.assertRaises(StorageError):
            self.ledger.resolve(Evidence(ticket, "accepted", "ref1"))
        self.assertEqual("unknown", self.ledger.status(ticket.key).state)

    def test_creation_failure_keeps_missing_directory_missing(self):
        missing_dir = self.path.parent / "not-created"
        with self.assertRaises(StorageError):
            Ledger.initialize(missing_dir / "ops.db")
        self.assertFalse(missing_dir.exists())

    def test_round_trip_and_untrusted_types(self):
        ticket = self.ledger.start(*self.args)
        for ev in (Evidence(ticket, "accepted", "r1"), Evidence(ticket, "not_applied", "r2", True)):
            self.assertEqual(ev, Evidence.from_dict(ev.as_dict()))
        with self.assertRaises(Invalid):
            Evidence(ticket.as_dict(), "accepted", "r1")
        with self.assertRaises(Invalid):
            Evidence(ticket, "accepted", "r1", True)

    def test_multi_key_recovery_across_restarts(self):
        # Repeated negative attempts must never reappear after a later outcome.
        keys = [f"review-{n}" for n in range(9)]
        for turn in range(3):
            for key in reversed(keys):
                ledger = Ledger(self.path)
                ticket = ledger.start(key, "reviews", key.encode())
                if turn < 2:
                    ledger.resolve(Evidence(ticket, "not_applied", f"reject-{turn}", True))
                elif key in keys[:3]:
                    ledger.resolve(Evidence(ticket, "accepted", "ack-" + key))
                elif key in keys[3:6]:
                    ledger.resolve(Evidence(ticket, "not_applied", "final-" + key, True))
        self.assertEqual(set(keys[6:]), {r.ticket.key for r in self.ledger.pending()})
        self.assertEqual(set(keys[3:6]), {r.ticket.key for r in self.ledger.retryable()})
        for key in keys:
            history = self.ledger.history(key)
            self.assertEqual([1, 2, 3], [r.number for r in history])
            self.assertEqual(3, len({r.ticket.attempt_id for r in history}))
