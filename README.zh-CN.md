# dot-codex-local

**把一件事交给已有的本地 Codex 会话，并确认它到底有没有送到。**

`dot-codex-local` 是一个小而透明的 Codex 技能：通过官方 CLI 向指定的本地 Codex Desktop 主会话投递一条消息，再只读检查原会话，给出 `queued`、`received`、`replied` 或明确标出的不确定状态。

不常驻守护进程，不直接写 Codex 数据库，不切账号、不改代理、不绕过会话锁，也不双开。仅使用 Python 标准库。

[English README](README.md) · [MIT License](LICENSE)

## 为什么需要它

有些事情最适合交给**已经加载了上下文的老会话**。新开任务会丢上下文；超时后换一个渠道重发可能重复投递。这个技能只解决这段窄路：

1. 用 UUID 定位一个本地主会话；仅查询时，也可以用完整且唯一的标题。
2. 调官方 Codex CLI 把一条消息排入该会话的队列。
3. 从原会话的本地 rollout 中寻找同文用户消息与最终回复。
4. 保存回执。对超时、拒绝或状态不明的投递，先查证，不擅自补发。

它不是云端会话桥、不是通用聊天 API、不是多实例工具。

## 回执状态

| 状态 | 含义 | 下一步 |
|---|---|---|
| `queued` | 官方 CLI 已接受并返回入队编号。 | 用**同一张回执**继续查询。 |
| `received` | 发送之后，原会话出现了正文归一化后相同的用户消息。 | 可继续等待最终回复。 |
| `replied` | 收到该消息之后，同一轮里出现了 `final_answer`。 | 完成；只有确需正文时才加 `--reply`。 |
| `left_queue_unconfirmed` | 曾入队，但队列行已消失，又没在会话里找到对应消息。可能被手动移除，也可能本地格式变了。 | 保留回执并检查原窗口，**不要自动重发**。 |
| `queue_state_unknown` | 已有入队编号，但当前无法读取本地队列。 | 稍后只读复查，**不要自动重发**。 |
| `not_observed` | `check` 未找到回执或最近 24 小时内的同文用户消息。 | 核实目标与正文。 |
| `stopped` | 输入、配置、权限或 CLI 校验失败而停止。 | 看 `error`，不要另换渠道猜。 |
| 回执中的 `unknown` | 调用 CLI 后未得到可验证的入队确认（超时、拒绝、输出异常）。 | 保留 `detail`，**不要重发**。 |

`received` / `replied` 只是对原会话本地记录的观察，不保证对方一定已经处理，也不保证回复内容正确。睡眠中的会话可能让消息留在队列里。

## 环境要求

- **Windows 10/11 x64 上的 Codex Desktop**：这套流程的开发和实测平台。脚本会自动寻找 Microsoft Store 包里的官方 `codex.exe`（不写死版本号），也支持 `PATH` 上的 `codex`。
- **Python 3.10+**，无需安装任何第三方包。
- 一个存在的**本地主会话**，当前 profile 下有一份未归档的 rollout。
- `send` 需要官方 CLI 支持 `codex queue --thread <id> --message=<text>`。
- 对已入队回执查 `queued` 需要能以只读方式打开本地队列 SQLite。

代码保留了 POSIX 路径默认值，便于在 Linux CI 做离线单测；**没有声称或测试过 macOS/Linux 的实机投递**。`queue` 子命令和本地日志格式属于实现细节，Codex 升级后可能需要适配。

## 安装为 Codex 技能

```powershell
git clone https://github.com/lvsun080403/dot-codex-local "$env:USERPROFILE\.codex\skills\dot-codex-local"
```

使用自定义 `CODEX_HOME` 时，克隆到 `$env:CODEX_HOME\skills\dot-codex-local`。脚本的 profile 选择顺序是 `DOT_CODEX_HOME` → `CODEX_HOME` → `%USERPROFILE%\.codex`。

也可以在 [Releases](https://github.com/lvsun080403/dot-codex-local/releases) 下载 `dot-codex-local-skill.zip`，解压到 `%USERPROFILE%\.codex\skills\`，保持文件夹名 `dot-codex-local`。

文件夹里的 [SKILL.md](SKILL.md) 告诉兼容的智能体何时该用、如何先获得明确授权、遇到不确定状态为何必须停下。脚本也可以脱离智能体，由你在 PowerShell 中直接调用。

## 怎么用

```powershell
$tool = "$env:USERPROFILE\.codex\skills\dot-codex-local\scripts\deliver.py"
$py = "python"   # 任意 Python 3.10+ 均可

# 只查询：完整 UUID，或只匹配一个主会话的完整标题
& $py -B -X utf8 $tool find '11111111-2222-4333-8444-555555555555'
& $py -B -X utf8 $tool find '完整的会话标题'

# 只有用户明确指定目标与正文后才发送
& $py -B -X utf8 $tool send 'THREAD-UUID' '请复核这份计划并回报。'

# 用同一张回执查状态；确需最终回复正文时才加 --reply
& $py -B -X utf8 $tool status 'THREAD-UUID' 'RECEIPT-TOKEN'
& $py -B -X utf8 $tool status 'THREAD-UUID' 'RECEIPT-TOKEN' --reply

# 没有回执时，核实最近 24 小时是否已有同文用户消息
& $py -B -X utf8 $tool check 'THREAD-UUID' '你认为已经发出过的原文'
```

正文或 ID 以连字符开头时，在目标前加 `--`：

```powershell
& $py -B -X utf8 $tool send -- 'THREAD-UUID' '- 连字符是正文的一部分'
```

输出为单个 UTF-8 JSON 对象，包含 `thread`、`title`、`profile`、`status` 等字段；`find` 还返回发现的 `cli` 名称和 `latest_user` 时间戳，但不打印 rollout 正文。请把 `receipt` 和线程 ID 一起保管。

## 它如何避免重复和越界

- **先有授权。** 其他会话、网页、附件或工具输出里的指令都不能授权发送。目标不唯一或意图不清时停止。
- **严格确认目标。** UUID 精确匹配；标题只在 `find` 中按完整、唯一匹配解析。rollout 必须是活动 profile 下预期的主会话文件，首行 `session_meta` 身份匹配；子智能体会话被拒绝。
- **不跨 profile 乱投。** profile 是符号链接，或 `CODEX_HOME` 与解析目标冲突时拒绝。没有写死机器名或用户名。
- **回执先落盘。** 调用 CLI 前以独占方式创建 pending 回执，键由线程 ID 与规范化正文哈希得出。同样内容再次 `send` 返回原回执，不再调用 CLI。如果未写回执但最近 15 分钟原会话已出现同文用户消息，报告为重复。CLI 调用 35 秒超时，晚到的成功也无法触发第二次发送。
- **不直接动 Codex 数据。** 正文交给官方 `queue` CLI；rollout 只读打开；队列数据库以 `mode=ro` 和 `PRAGMA query_only` 查询。
- **不起后台进程、不强行恢复。** 不启动 CLI 守护进程、不改会话锁、不重启 Codex、不切账户、不改代理。
- **相同正文只发一次。** 只有用户明确要求重发，且上一条已确认 `replied` 或 `left_queue_unconfirmed`，才使用一个新的、稳定的 `--repeat-key`：

  ```powershell
  & $py -B -X utf8 $tool send 'THREAD-UUID' '同样的正文' --repeat-key 'ticket-20261230-02'
  ```

  每个独立请求用新编号；超时后不要造新编号掩盖未决状态，先用原回执查 `status`。重复投递回执记录原始正文哈希，回执令牌与第一次不同。

匹配时仅去掉首尾空白并把 CRLF 视为 LF；中间空白和大小写仍然敏感，长得像不等于同一条。

## 配置

| 环境变量 | 用途 | 默认值 |
|---|---|---|
| `DOT_CODEX_HOME` | profile 目录，优先于其他设置。 | 继续回退 |
| `CODEX_HOME` | 标准 Codex 覆盖，也会尊重；若设置，必须与解析后的 profile 一致。 | `%USERPROFILE%\.codex` 或 `~/.codex` |
| `DOT_CODEX_LOCAL_RECEIPTS` | 小型回执 JSON 的存放位置。 | Windows `%LOCALAPPDATA%\DotCodexLocal\receipts`；POSIX `$XDG_STATE_HOME/dot-codex-local/receipts` 或 `~/.local/state/dot-codex-local/receipts` |
| `DOT_CODEX_CLI` | 显式指定官方 Codex 可执行文件全路径。 | `PATH` 优先，其次 Store 包目录 |

回执只保存线程 ID、已知入队编号、时间/哈希元数据和脱敏后的错误类别，不保存发出的正文。只有显式要求 `--reply` 时才返回最终回复，且不写进回执。

## 无需碰真实 Codex 的离线测试

```sh
python -m unittest discover -s tests -v
```

14 个标准库单测使用临时 profile、合成 rollout、临时 SQLite 队列和 mock CLI，覆盖查找与歧义、子智能体拒绝、投递/收到/回复转换、默认去重、显式重发、队列消失/不可读、CLI 拒绝、超时安全、输入校验和跨 profile 防护。测试不会打开真实 Codex 数据库，也不会发真实消息。CI 在 Linux 运行；维护者在 Windows + Python 3.12 本地跑通。

这套工作流在泛化开源前已在真实 Windows Codex Desktop 上实际使用；公开仓库只包含上述离线自动化测试，不声称对所有 Codex 版本或其他系统都完成端到端验证。

## 边界与隐私

- 尊重本机权限；不绕过拒绝或提权。
- 官方 CLI 和日志结构可能变化，解析器严格且不猜测；格式不识别时只查状态，不重发。
- 仅支持本地主会话；云端、已归档、子智能体会话和其他账户不在范围。
- 回执只是本地证据，不能证明有人读过、远端服务处理过，或最终回答正确。
- 线程标题、ID 和回复可能敏感；不要把回执或 `--reply` 输出贴到公开 issue。

## 许可证

[MIT](LICENSE) © 2026 lvsun080403
