# RetryFence

[English](README.md) · [回执格式及恢复步骤](docs/recovery.md) · [参与开发](CONTRIBUTING.md)

**请求超时了，对方到底有没有收到？**

一个定时任务发出了通知，接收方已经保存，网络却在回传结果前断开。此时直接重发，收件箱里就会出现两条一样的通知。

RetryFence 用本地 SQLite 账本记住每次尝试。发送前先占用任务编号，结果不明就保留待核对记录。下一个进程看到这条记录会停下来，等你查询原请求并补入回执。

Python 3.10 及以上，需包含 SQLite。运行时只用标准库。提供 Python 接口和输出 JSON 的命令行。采用 MIT 许可。

## 一分钟复现

从一个新目录开始，用下列命令下载并运行。无需安装依赖或登录。

```sh
git clone --depth 1 https://github.com/bolingtong11-debug/retryfence.git
cd retryfence
python3 -m retryfence demo
```

| 对照组 | 模拟接收方实际保存的记录数 |
|---|---:|
| 超时后直接再发一次 | 2 |
| 同一任务先检查 RetryFence | 1 |

运行 `python3 -m examples.review_comment` 可以再试一次真实的 HTTP 断连。示例只监听本机回环地址，使用虚构的代码审查评论。服务端收下评论就断开，任务重启后先拦截重复请求，再通过独立查询找回同一条记录。可查看[示例代码](examples/review_comment.py)。

[告诉我们你试到了哪一步](https://github.com/bolingtong11-debug/retryfence/issues/new?template=tryout.yml)。安装失败、说明看不懂也欢迎反馈。内容会公开，请用虚构示例。

## 用命令行试一遍

在虚拟环境中执行 `python3 -m pip install .`。进入一个新的私人临时目录，执行以下命令。示例只操作本地账本。

```sh
retryfence init jobs.db
printf '%s' 'sample' | retryfence start jobs.db job-42 inbox -
retryfence pending jobs.db
```

再次运行第二行，退出码会是 `10`，表示结果仍未知。只有新执行的 `start` 返回退出码 `0` 且输出里有 `decision=dispatch` 才能调用一次外部服务。命令行本身不负责发送。

## 接入 Python 脚本

先用 `python3 -m retryfence init reviews.db` 创建一次账本。让所有进程使用同一个绝对路径。下面的 `post_review` 由接入者实现，要关闭客户端内部盲重试，并核实回执确实属于原请求。

```python
from retryfence import Blocked, Evidence, Ledger

ledger = Ledger("reviews.db")


def review_once(post_review, revision, body):
    def send(ticket, data):
        receipt = post_review(ticket.target, data, ticket.key, ticket.attempt_id)
        return Evidence(ticket, "accepted", receipt.verified_id)

    try:
        return ledger.run(f"review-42-{revision}", "pull-42", body, send)
    except Blocked as stop:
        return stop.record
```

`body` 应为即将发送的原始字节。为每个业务动作选定稳定的编号，例如项目、变更编号和版本的组合。重试沿用同一编号。网络异常会继续抛给调用方，再次运行时检查返回记录的 `.state`。

| 情况 | 如何处理 |
|---|---|
| 两个进程同时领取一个任务 | 先完成占用的进程获得一次执行机会 |
| 发送中、程序突然退出或响应丢失 | 保留 `unknown`，查询接收方原记录 |
| 接收方确认已经受理 | 写入 `accepted`，后续重试被拦截 |
| 接收方确认最终未受理，旧进程和在途请求也已停止 | 写入 `not_applied`，允许重新申请一次执行机会 |
| 同一编号的目标或正文变了 | 拦截冲突，检查是否用错编号 |

用 `pending` 找待核对的任务，用 `retryable` 找已确认未受理且尚未重试的任务。`resolve --dry-run` 可以预览核对结果，正式写入时会再检查一次。详见[恢复手册](docs/recovery.md)。

## 使用边界

- 适合同一台机器上共享一个本地账本的脚本、定时任务和智能体。多机器、临时容器和每次重建的运行环境不适用。
- 账本只保存标识、指纹、时间、状态和回执编号。原始任务和正文仍要留在自己的持久队列。首次占用前丢失的任务无法从账本恢复。
- 工具无法阻止绕过它的发送，也无法判断上游提供的证据是否真实。服务端若支持幂等键，应同时使用。受理回执也不能证明收件人已读。
- 时间过去再久、搜索没找到、网络超时，都不足以证明对方没收到。没有可靠证据就继续保留待核对状态。
- [运行测试](CONTRIBUTING.md) · [安全与隐私](SECURITY.md) · [MIT 许可](LICENSE)
