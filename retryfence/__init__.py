"""A local, durable dispatch guard for operations with ambiguous outcomes."""

from .ledger import Ledger
from .model import (
    Blocked,
    Conflict,
    Evidence,
    FenceError,
    Invalid,
    Missing,
    Record,
    StorageError,
    Ticket,
    fingerprint,
)

__all__ = [
    "Blocked",
    "Conflict",
    "Evidence",
    "FenceError",
    "Invalid",
    "Ledger",
    "Missing",
    "Record",
    "StorageError",
    "Ticket",
    "fingerprint",
]
