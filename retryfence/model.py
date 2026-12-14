"""Values that may cross process boundaries. No message bodies or provider clients."""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Literal


class FenceError(Exception):
    """An operation was not authorized. Never dispatch on an error."""


class Invalid(FenceError):
    """Invalid input or evidence that cannot establish the claimed outcome."""


class StorageError(FenceError):
    """The ledger is unavailable, busy, damaged, or incompatible."""


class Missing(FenceError):
    """The key has no recorded attempt."""


class Conflict(FenceError):
    """The supplied identity, attempt or decision disagrees with the ledger."""


def label(value: str, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", value):
        raise Invalid(
            f"{name} must be a 1-160 character ASCII identifier ([A-Za-z0-9][A-Za-z0-9._:/-]*)"
        )
    return value


def fingerprint(payload: bytes) -> str:
    if not isinstance(payload, bytes):
        raise Invalid("payload must be bytes, encoded exactly as it will be sent")
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class Ticket:
    """Identity for one attempt. Only a newly returned start() grants a dispatch."""

    key: str
    target: str
    sha256: str
    attempt_id: str

    def __post_init__(self) -> None:
        label(self.key, "key")
        label(self.target, "target")
        for value, size, name in ((self.sha256, 64, "sha256"), (self.attempt_id, 32, "attempt_id")):
            if not isinstance(value, str) or not re.fullmatch(f"[0-9a-f]{{{size}}}", value):
                raise Invalid(f"{name} must contain {size} lower-case hex digits")

    @classmethod
    def new(cls, key: str, target: str, sha256: str) -> Ticket:
        return cls(key, target, sha256, uuid.uuid4().hex)

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class Evidence:
    """A decision from a trusted adapter or operator after checking the provider."""

    ticket: Ticket
    outcome: Literal["accepted", "not_applied"]
    reference: str
    prior_stopped: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.ticket, Ticket):
            raise Invalid("evidence must contain a ticket")
        if self.outcome not in ("accepted", "not_applied"):
            raise Invalid("outcome must be accepted or not_applied")
        label(self.reference, "reference")
        if self.outcome == "not_applied" and self.prior_stopped is not True:
            raise Invalid("not_applied requires a terminal result and prior_stopped=true")
        if self.outcome == "accepted" and self.prior_stopped is not False:
            raise Invalid("prior_stopped is only for not_applied")

    def as_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Evidence:
        required = {"ticket", "outcome", "reference"}
        if not isinstance(data, dict) or set(data) not in (required, required | {"prior_stopped"}):
            raise Invalid("expected ticket, outcome, reference and optionally prior_stopped")
        raw = data["ticket"]
        if not isinstance(raw, dict) or set(raw) != {"key", "target", "sha256", "attempt_id"}:
            raise Invalid("incomplete or unexpected ticket fields")
        return cls(
            Ticket(**raw), data["outcome"], data["reference"], data.get("prior_stopped", False)
        )


@dataclass(frozen=True)
class Record:
    ticket: Ticket
    number: int
    state: Literal["unknown", "accepted", "not_applied"]
    started_at: str
    reference: str | None
    decided_at: str | None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class Blocked(FenceError):
    """A known attempt already exists. Read the record, never reuse its ticket."""

    def __init__(self, record: Record) -> None:
        self.record = record
        message = (
            "outcome unknown, check the provider before taking action"
            if record.state == "unknown"
            else "already accepted"
        )
        super().__init__(message)
