# Recover a lost reply · 超时恢复手册

[English overview](../README.md) · [中文说明](../README.zh-CN.md)

## Before dispatch

Choose one stable key per intended effect. A good review key contains the repository, pull request and immutable revision. A random ID regenerated each run defeats the guard. Keep the destination alias stable and include routing changes in your business logic. Hash the exact bytes sent. If you rebuild JSON on retry, serialize it deterministically first.

Initialize a ledger once in a private, local directory. Every process must point at the same file. Keep durable input and authorization outside the ledger. Never bootstrap an empty database on every scheduler run.

## CLI reference

```text
retryfence init DB
retryfence start DB KEY TARGET PAYLOAD
retryfence status DB KEY
retryfence pending DB
retryfence retryable DB
retryfence history DB KEY
retryfence resolve DB EVIDENCE [--dry-run]
retryfence demo [--json]
```

`PAYLOAD` is a binary file or `-` for stdin. `EVIDENCE` is one UTF-8 JSON object up to 16 KiB, also a file or `-`. Use opaque ASCII labels for key, target and reference. They must match `[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}`. Hashes are lowercase SHA-256. Attempt IDs are 32 lowercase hex digits.

| Exit | Meaning | Action |
|---|---|---|
| 0 | Command succeeded | Only a fresh `start` response with `decision=dispatch` permits a single call |
| 2 | Command usage error | Fix the invocation |
| 10 | Existing operation is unknown or in flight | Stop and check the provider |
| 11 | Already accepted | Stop |
| 12 | Different payload, destination, stale ticket or conflicting decision | Compare identities and history |
| 13 | Invalid value or evidence | Inspect the trusted adapter |
| 14 | Ledger unavailable, busy or incompatible | Resolve the storage issue and inspect the same ledger |
| 15 | No such operation | Verify the path and key |
| 16 | Input or output unavailable | Recover the file or stream and inspect current status |

Success data goes to stdout. Operational failures emit JSON on stderr. Treat all missing, malformed or ambiguous output as a stop, including broken pipes. `history` returns an empty list for an unseen key. `status` exits 15 for that case. No lookup grants dispatch.

## Investigate before resolving

1. Find the pending attempt with `retryfence status jobs.db job-42`. The record includes a `ticket` with the stable key, target, payload hash and individual attempt ID.
2. Query the authoritative receiver by request identifier. Compare the destination, revision or payload, and unique request identity with the original. A search miss, a disconnected worker or a 404 alone is inconclusive.
3. Have a trusted operator or integration construct evidence only after verification. Use the **actual** ticket and a non-sensitive audit reference. RetryFence validates consistency with the ledger. It cannot authenticate your provider.
4. Run `retryfence resolve jobs.db evidence.json --dry-run`. A compatible decision returns `would_record`, an identical existing decision returns `unchanged`. The preview grants no lock. Run without `--dry-run` to recheck and commit. Inspect `history` after a write.

Here is the shape of a **synthetic** positive receipt. The sample IDs will not match your operation.

```json
{
  "ticket": {
    "key": "job-42",
    "target": "inbox",
    "sha256": "af2bdbe1aa9b6ec1e2ade1d694f41fc71a831d0268e9891562113d8a62add1bf",
    "attempt_id": "c1be4c650a414d12bed0761fff578a35"
  },
  "outcome": "accepted",
  "reference": "msg-127"
}
```

**Terminal non-application needs two facts.** The provider has conclusively rejected or cancelled this attempt with no effect, and the previous worker plus any in-flight requests cannot execute later. Only then specify `"outcome": "not_applied"`, an audited negative reference and `"prior_stopped": true`. This is a human or adapter attestation. A local flag cannot stop a remote job. Leave uncertain cases pending.

A later `start` with the original key, target and hash can now reserve attempt 2. A delayed decision for attempt 1 will conflict. Find negative outcomes waiting for a new reservation with `retryable`. Recheck business authorization before any new action.

## 中文核对清单

1. 从 `pending` 或 `status` 取得原始任务编号、目标代号、内容指纹和尝试编号。重试沿用业务编号，每次获准执行才会产生新的尝试编号。
2. 只读查询接收方。查到原请求确实已受理，才使用该请求对应的 `accepted` 回执。没有结果、网络错误、排队中都要继续等待核实。
3. 若接收方明确确认该次请求最终没有生效，还要保证原执行者和在途请求都无法再执行。两点都明确，才允许使用 `not_applied` 并声明 `prior_stopped=true`。
4. 先用 `resolve --dry-run` 预览，再执行 `resolve`，用 `history` 回读。旧回执和冲突回执都不能改写已记录的结论。
5. `retryable` 只列出已经确认未受理且没有更新尝试的任务。重新检查授权和原始数据，再通过 `start` 领取。不要更换编号来绕过拦截。

## Why it works and where it stops

A SQLite immediate transaction serializes the read and reservation. A partial unique index limits a key to one unresolved or accepted attempt. The worker commits before calling external code. A crash between those two steps intentionally leaves a possibly unsent request pending. No lock spans the network.

A separate transaction matches all four ticket fields and records one decision. The stored decision is read back before commit. Replaying the same evidence for the current attempt is harmless. There is no automatic expiry, queue consumer, force-send option or automatic purge. Plan disk capacity around retained attempts.

Use a filesystem with reliable SQLite locking. Do not share this ledger through a network drive, cloud sync, or independent CI runners. A stale backup, another copy of the ledger, key changes or a bypassing worker can all allow duplicates. After data loss, stop writers and reconcile against the receiver before resuming.
