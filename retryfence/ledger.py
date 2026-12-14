"""Single-host dispatch gate. Transactions end before any provider call."""

from __future__ import annotations

import math
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .model import (
    Blocked,
    Conflict,
    Evidence,
    Invalid,
    Missing,
    Record,
    StorageError,
    Ticket,
    fingerprint,
    label,
)

_APP = 0x52464E43  # RFNC
_VERSION = 1
_SCHEMA = """
CREATE TABLE attempts (
    action_key TEXT NOT NULL,
    number INTEGER NOT NULL CHECK (number >= 1),
    target TEXT NOT NULL,
    digest TEXT NOT NULL,
    attempt_id TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('unknown', 'accepted', 'not_applied')),
    reference TEXT,
    decided_at TEXT,
    PRIMARY KEY (action_key, number),
    CHECK ((state = 'unknown' AND reference IS NULL AND decided_at IS NULL)
        OR (state != 'unknown' AND reference IS NOT NULL AND decided_at IS NOT NULL))
)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _record(row: sqlite3.Row) -> Record:
    ticket = Ticket(row["action_key"], row["target"], row["digest"], row["attempt_id"])
    return Record(
        ticket, row["number"], row["state"], row["started_at"], row["reference"], row["decided_at"]
    )


def _latest(db: sqlite3.Connection, key: str) -> Record | None:
    row = db.execute(
        "SELECT * FROM attempts WHERE action_key=? ORDER BY number DESC LIMIT 1", (key,)
    ).fetchone()
    return _record(row) if row else None


class Ledger:
    """Open an existing ledger. Call initialize() exactly once during setup."""

    def __init__(self, path: str | Path, *, timeout: float = 5.0):
        if (
            not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or not 0 <= timeout <= 3600
        ):
            raise Invalid("timeout must be between 0 and 3600 seconds")
        if not isinstance(path, (str, Path)) or str(path) in ("", ":memory:") or "\0" in str(path):
            raise Invalid("a local file path is required")
        self.path = Path(path).absolute()
        self.timeout = timeout

    @classmethod
    def initialize(cls, path: str | Path) -> Ledger:
        """Create a private file exclusively. An existing ledger is never replaced."""
        ledger = cls(path)
        try:
            fd = os.open(ledger.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        except FileExistsError as exc:
            raise StorageError("ledger path already exists, refusing to reinitialize") from exc
        except OSError as exc:
            raise StorageError("cannot create ledger in this directory") from exc
        with ledger._transaction(write=True, new=True) as db:
            db.execute(f"PRAGMA application_id = {_APP}")
            db.execute(f"PRAGMA user_version = {_VERSION}")
            db.execute(_SCHEMA)
            db.execute("""CREATE UNIQUE INDEX one_live_attempt ON attempts (action_key)
                          WHERE state != 'not_applied'""")
            db.execute("""CREATE INDEX unresolved ON attempts (started_at, action_key)
                          WHERE state = 'unknown'""")
        return ledger

    @contextmanager
    def _transaction(
        self, *, write: bool = False, new: bool = False
    ) -> Iterator[sqlite3.Connection]:
        db = None
        try:
            # Neither mode creates a missing file. A typo must never reset deduplication.
            uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
            db = sqlite3.connect(uri, uri=True, timeout=self.timeout, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema = OFF")
            if write:
                db.execute("PRAGMA synchronous = FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if not new:
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if (app, version) != (_APP, _VERSION):
                    raise StorageError("not a supported RetryFence ledger")
            yield db
            db.execute("COMMIT")
        except sqlite3.Error as exc:
            raise StorageError("cannot complete ledger transaction, do not dispatch") from exc
        finally:
            if db is not None:
                db.close()  # Rolls back any uncommitted changes on an error.

    def start(self, key: str, target: str, payload: bytes) -> Ticket:
        """Return a fresh ticket only after durable reservation. Never auto-expire it."""
        return self.start_digest(key, target, fingerprint(payload))

    def start_digest(self, key: str, target: str, sha256: str) -> Ticket:
        """Streaming variant. The caller must hash exactly the bytes it will send."""
        ticket = Ticket.new(key, target, sha256)
        with self._transaction(write=True) as db:
            previous = _latest(db, key)
            number = 1
            if previous:
                if (previous.ticket.target, previous.ticket.sha256) != (target, sha256):
                    raise Conflict("key already bound to another target or payload")
                if previous.state != "not_applied":
                    raise Blocked(previous)
                number = previous.number + 1
            db.execute(
                """INSERT INTO attempts
                   (action_key, number, target, digest, attempt_id, started_at, state)
                   VALUES (?, ?, ?, ?, ?, ?, 'unknown')""",
                (key, number, target, sha256, ticket.attempt_id, _now()),
            )
        return ticket

    @staticmethod
    def _check(db: sqlite3.Connection, evidence: Evidence) -> Record:
        if not isinstance(evidence, Evidence):
            raise Invalid("a checked Evidence object is required")
        latest = _latest(db, evidence.ticket.key)
        if latest is None:
            raise Missing("no such operation")
        if latest.ticket != evidence.ticket:
            raise Conflict("evidence does not match the latest ticket")
        if latest.state != "unknown" and (latest.state, latest.reference) != (
            evidence.outcome,
            evidence.reference,
        ):
            raise Conflict("a recorded decision cannot be changed")
        return latest

    def check(self, evidence: Evidence) -> Record:
        """Validate a proposed decision without writing. Return the current record."""
        with self._transaction() as db:
            return self._check(db, evidence)

    def resolve(self, evidence: Evidence) -> Record:
        """Record a checked outcome for the latest attempt. Identical replays are harmless."""
        with self._transaction(write=True) as db:
            latest = self._check(db, evidence)
            if latest.state != "unknown":
                return latest
            change = db.execute(
                """UPDATE attempts SET state=?, reference=?, decided_at=?
                   WHERE attempt_id=? AND state='unknown'""",
                (evidence.outcome, evidence.reference, _now(), latest.ticket.attempt_id),
            )
            saved = self._check(db, evidence)
            if change.rowcount != 1 or saved.state != evidence.outcome:
                raise StorageError("decision did not persist, do not dispatch")
            return saved

    def run(
        self, key: str, target: str, payload: bytes, send: Callable[[Ticket, bytes], Evidence]
    ) -> Record:
        """Call send once with no database lock. Errors propagate and leave the attempt unknown."""
        if not callable(send):
            raise Invalid("send must be callable")
        ticket = self.start(key, target, payload)
        evidence = send(ticket, payload)
        if not isinstance(evidence, Evidence) or evidence.ticket != ticket:
            raise Invalid("sender did not return evidence for this attempt")
        return self.resolve(evidence)

    def status(self, key: str) -> Record:
        with self._transaction() as db:
            record = _latest(db, label(key, "key"))
            if record is None:
                raise Missing("no such operation")
            return record

    def history(self, key: str) -> list[Record]:
        with self._transaction() as db:
            return [
                _record(row)
                for row in db.execute(
                    "SELECT * FROM attempts WHERE action_key=? ORDER BY number",
                    (label(key, "key"),),
                )
            ]

    def pending(self) -> list[Record]:
        """List unknown outcomes, including calls that may still be in flight."""
        with self._transaction() as db:
            return [
                _record(row)
                for row in db.execute(
                    "SELECT * FROM attempts WHERE state='unknown' ORDER BY started_at, action_key"
                )
            ]

    def retryable(self) -> list[Record]:
        """List terminal negative outcomes with no newer attempt. This grants no tickets."""
        with self._transaction() as db:
            return [
                _record(row)
                for row in db.execute(
                    """SELECT * FROM attempts AS a
                       WHERE a.state='not_applied' AND NOT EXISTS (
                           SELECT 1 FROM attempts AS b
                           WHERE b.action_key=a.action_key AND b.number > a.number
                       )
                       ORDER BY a.decided_at, a.action_key"""
                )
            ]
