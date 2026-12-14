# Contributing

A useful report describes what the receiver observed and what the next worker did. Include the Python and SQLite versions, the command exit code and a minimal reproduction with invented identifiers. Remove live payloads, database files, tokens and contact details.

## Local checks

Use Python 3.10 or later with SQLite. From the root of a source checkout run the following.

```sh
python -B -W error -m unittest discover -s tests -v
python -B -m retryfence demo --json
python -B -m examples.review_comment
```

The tests use temporary directories and local subprocesses. The HTTP example and one integration test bind to `127.0.0.1` on a temporary port. No external service or account is needed.

If the loopback interface cannot be used, run the core suite below and report the HTTP test as unverified.

```sh
python -B -m unittest discover -s tests -p 'test_ledger.py'
python -B -m unittest discover -s tests -p 'test_processes.py'
python -B -m unittest discover -s tests -p 'test_cli.py'
```

Optional development checks are `ruff check .`, `ruff format --check .` and `mypy retryfence`. To test the installed CLI, build a wheel with `python -m pip wheel --no-deps .` and install that file in a fresh virtual environment outside the source tree.

## Changes to the state machine

Add an example that previously failed and a neighboring case that should still succeed. Preserve the distinction between unknown and terminal non-application. Exercise retries from a separate process and stale evidence from earlier attempts. Keep the Python and CLI contracts consistent and update both language guides when behavior changes.

Keep fixtures synthetic. Please report sensitive issues using the [security guidance](SECURITY.md).
