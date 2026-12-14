# RetryFence

[简体中文](README.zh-CN.md) · [Recovery guide](docs/recovery.md) · [Contributing](CONTRIBUTING.md)

**The webhook timed out. Did the other side accept it?**

RetryFence keeps a small local SQLite ledger for scripts and agents. A worker reserves an operation before calling the service. If it crashes or the response disappears, a second worker sees the unresolved attempt and stops. You can then look up the original request and record the outcome.

Python 3.10+ with SQLite · No runtime dependencies · Python API and JSON CLI · MIT

## Try the lost-reply experiment

From a fresh directory, clone the repository and run the demo. No package installation or account is required. Use `python` instead of `python3` if that is your Python 3.10+ command.

```sh
git clone --depth 1 https://github.com/bolingtong11-debug/retryfence.git
cd retryfence
python3 -m retryfence demo
```

```text
Offline demo  /  The receiver saved a message, but its reply was lost.
  Blind retry      2 deliveries
  RetryFence       1 delivery
  On retry         unknown (blocked)
  After readback   accepted (0 pending)
```

The in-memory receiver accepts every call and loses the first reply. Both counts come from the experiment. To reproduce an actual HTTP disconnect, run `python3 -m examples.review_comment`. It starts a temporary loopback server, submits a synthetic review and verifies its ID with a separate GET. [See the example](examples/review_comment.py).

[Report what you saw](https://github.com/bolingtong11-debug/retryfence/issues/new?template=tryout.yml) · A failed setup or confusing step is useful feedback too. Issues are public. Please use synthetic examples.

## Add a guard to a Python job

For installation from the source directory use `python3 -m pip install .` in a virtual environment. Run `python3 -m retryfence init reviews.db` **once** in a private directory. Give all workers the same absolute path in regular use.

```python
from retryfence import Blocked, Evidence, Ledger

ledger = Ledger("reviews.db")


def review_once(post_review, revision, body):
    def send(ticket, data):
        # Configure your client to make one attempt. Pass the key downstream
        # for native idempotency if supported. Retain the attempt ID for lookup.
        receipt = post_review(ticket.target, data, ticket.key, ticket.attempt_id)
        # The adapter must verify this exact request was accepted, or raise.
        return Evidence(ticket, "accepted", receipt.verified_id)

    try:
        return ledger.run(f"review-42-{revision}", "pull-42", body, send)
    except Blocked as stop:
        # Either a prior success or an unresolved call. Never resend here.
        return stop.record
```

Supply an adapter for your provider and pass the exact request body as `bytes`. Inspect the returned `.state`. A transport exception propagates to your caller. A later invocation with the same key will see `unknown` until a verified decision is recorded.

## Drive it from a shell

In a fresh scratch directory with RetryFence installed, reserve a synthetic operation. The CLI never sends the payload.

```sh
retryfence init jobs.db
printf '%s' 'sample' | retryfence start jobs.db job-42 inbox -
retryfence pending jobs.db
```

Repeat the second command. It exits with code `10`. Only a **new** `start` that exits `0` and returns `decision=dispatch` authorizes one attempt. Keep the original bytes immutable. A saved ticket, an old log line or a successful status command grants no permission to send.

| Observation | What the next worker does |
|---|---|
| No previous attempt | Reserve the key and commit `unknown` before sending |
| A worker is active, has crashed or timed out | Stop and check the original attempt |
| The receiver confirmed acceptance | Record `accepted` and block further dispatches |
| The receiver confirmed a terminal non-application and the prior worker has stopped | Record `not_applied` and allow a new reservation |
| The same key refers to different bytes or a different target | Stop with a conflict |

Use `resolve --dry-run` to check evidence without writing. See [the complete CLI contract and recovery procedure](docs/recovery.md).

## Where it fits

- Useful for overlapping jobs, duplicate queue deliveries and restarted agents **on one host** sharing a durable local file. Pick a key per logical effect, such as a repository, change number and revision. Reuse it on every retry.
- The ledger stores identifiers, hashes, timestamps, decisions and reference IDs. Keep original payloads in your own durable queue. A crash before the first reservation leaves no record here.
- The guard coordinates cooperating workers. It cannot make an external service execute exactly once, detect a lying adapter or prevent a client from retrying internally. Use provider idempotency when available.
- A timeout, a missing search result or an elapsed timer never authorizes a retry. If a provider cannot confirm the outcome, the operation stays pending. See [trust boundaries](SECURITY.md).

## Verify the source

```sh
python3 -B -W error -m unittest discover -s tests -v
```

The suite exercises competing processes, abrupt exits on either side of a simulated effect, stale evidence, conflicting decisions, locked databases, immutable key bindings and a dropped HTTP connection. It requires no account or external API.

[Changes](CHANGELOG.md) · [MIT license](LICENSE)
