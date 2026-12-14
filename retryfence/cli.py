"""JSON contract for simple shell jobs. Only 'start' can grant dispatch."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from contextlib import nullcontext
from typing import BinaryIO

from .demo import show
from .ledger import Ledger
from .model import Blocked, Conflict, Evidence, Invalid, Missing, StorageError

_MAX_EVIDENCE = 16 * 1024


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Invalid("duplicate JSON property")
    return obj


def _evidence(stream: BinaryIO) -> Evidence:
    data = stream.read(_MAX_EVIDENCE + 1)
    if len(data) > _MAX_EVIDENCE:
        raise Invalid("evidence exceeds 16 KiB")
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise Invalid("expected one UTF-8 JSON evidence object") from exc
    return Evidence.from_dict(obj)


def _digest(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(65536), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="retryfence",
        description="Block duplicate dispatches after an ambiguous result.",
        epilog="Only a successful start with decision=dispatch grants one attempt.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="simulate a lost reply locally")
    demo.add_argument("--json", action="store_true", help="output machine-readable measurements")
    for name, summary in [
        ("init", "create a new ledger once"),
        ("start", "reserve one attempt, without sending anything"),
        ("status", "look up the latest attempt"),
        ("history", "list every attempt for one key"),
        ("pending", "list all unresolved attempts"),
        ("retryable", "list final non-applications with no later attempt"),
        ("resolve", "record a verified outcome for the current attempt"),
    ]:
        cmd = commands.add_parser(name, help=summary, description=summary)
        cmd.add_argument("db", help="local SQLite file")
        if name in {"start", "status", "history"}:
            cmd.add_argument("key", help="stable operation ID, reused on retries")
        if name == "start":
            cmd.add_argument("target", help="stable opaque destination alias")
            cmd.add_argument("payload", help="file of exact payload bytes, or - for stdin")
        if name == "resolve":
            cmd.add_argument("--dry-run", action="store_true", help="check only, without writing")
            cmd.add_argument("evidence", help="verified evidence file in JSON, or - for stdin")
    return parser


def _operation(args: argparse.Namespace) -> dict[str, object]:
    if args.command == "init":
        Ledger.initialize(args.db)
        return {"decision": "initialized"}
    ledger = Ledger(args.db)
    if args.command == "start":
        with (
            nullcontext(sys.stdin.buffer) if args.payload == "-" else open(args.payload, "rb") as f
        ):
            digest = _digest(f)
        ticket = ledger.start_digest(args.key, args.target, digest)
        return {"decision": "dispatch", "ticket": ticket.as_dict()}
    if args.command == "resolve":
        with (
            nullcontext(sys.stdin.buffer)
            if args.evidence == "-"
            else open(args.evidence, "rb") as f
        ):
            evidence = _evidence(f)
        if args.dry_run:
            current = ledger.check(evidence)
            verdict = "would_record" if current.state == "unknown" else "unchanged"
            return {"decision": verdict, "current": current.as_dict(), "proposed": evidence.outcome}
        return {"decision": "recorded", "record": ledger.resolve(evidence).as_dict()}
    if args.command == "status":
        return ledger.status(args.key).as_dict()
    if args.command == "history":
        return {"records": [row.as_dict() for row in ledger.history(args.key)]}
    rows = ledger.pending() if args.command == "pending" else ledger.retryable()
    return {"records": [row.as_dict() for row in rows]}


def _stop(code: int, reason: str, message: str) -> int:
    print(json.dumps({"decision": "stop", "error": reason, "message": message}), file=sys.stderr)
    return code


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "demo":
            show(args.json)
        else:
            print(json.dumps(_operation(args), sort_keys=True))
        return 0
    except Blocked as exc:
        state = exc.record.state
        return _stop(10 if state == "unknown" else 11, state, str(exc))
    except Conflict as exc:
        return _stop(12, "conflict", str(exc))
    except Invalid as exc:
        return _stop(13, "invalid", str(exc))
    except StorageError as exc:
        return _stop(14, "storage", str(exc))
    except Missing as exc:
        return _stop(15, "missing", str(exc))
    except OSError:
        return _stop(16, "io", "file or stream unavailable, do not dispatch")
