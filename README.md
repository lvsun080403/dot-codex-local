# dot-codex-local

**Give the work to an existing local Codex thread — and know whether it actually arrived.**

`dot-codex-local` is a small, auditable Codex skill and Python script for handing a message to a
specific local Codex Desktop thread. It uses the official CLI to queue the message, then reads the
original thread to report a receipt: queued, received, replied, or a clearly labelled uncertainty.

No daemon. No direct writes to Codex's database. No account switching, proxy changes, session-lock
bypass, or second Codex installation. Standard library only.

[![tests](https://github.com/lvsun080403/dot-codex-local/actions/workflows/tests.yml/badge.svg)](https://github.com/lvsun080403/dot-codex-local/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](#requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

English · [中文说明](README.zh-CN.md)

## Why this exists

Sometimes the right place for a piece of work is an **existing local thread** with its context already
loaded. Starting a fresh task or switching windows loses that context; retrying blindly after a
timeout can duplicate the work.

This skill fills that narrow gap:

1. Resolve a local primary thread by UUID, or by an exact unique title when you are only searching.
2. Queue one message through the official Codex CLI.
3. Watch the original thread's local rollout for evidence of delivery and its final answer.
4. Keep a receipt so a timeout or an ambiguous result is investigated, not silently resent.

It is deliberately **not** a cloud-session bridge, an agent orchestrator, a general chat API, or a way
to run two Codex accounts at once.

## A receipt, not a guess

| Status | What it means | What to do |
|---|---|---|
| `queued` | The official CLI accepted the message for this thread and returned a queue ID. | Wait; check the **same receipt** again. |
| `received` | A user message with the same normalized text appears in the original thread after the send. | Keep waiting for a final answer if you need one. |
| `replied` | After that user message, a `final_answer` response appears in the same turn. | Done. Add `--reply` only if you explicitly need the final text. |
| `left_queue_unconfirmed` | The CLI had queued it, but the queue row is gone and no matching user message was found. It may have been removed or the local queue format may have changed. | Keep the receipt, investigate the original window/thread. **Do not resend automatically.** |
| `queue_state_unknown` | A queue ID was issued, but the local queue database cannot currently be read. | Retry the read-only status check later. **Do not resend automatically.** |
| `not_observed` | `check` found no matching receipt or recent user message in the last 24 hours. | Confirm the target and what was actually submitted. |
| `stopped` | Input, profile, permission, or CLI validation failed closed. | Read `error`; fix the cause; do not improvise another channel. |
| `unknown` on a saved receipt | The CLI attempt did not produce a verifiable queue confirmation (timeout, rejection, or unexpected output). | Keep the receipt and `detail`; **do not resend**. |

`received` and `replied` are observations of the original local thread, not promises that another
agent will act on it. A thread that is asleep may hold the message in its queue.

## Requirements

- **Codex Desktop on Windows 10/11 x64** — the platform this workflow was built and tested on.
  The script can discover the official Microsoft Store CLI under `WindowsApps` without pinning a
  version, or use `codex` on `PATH`.
- **Python 3.10+** with its standard library. No packages to install.
- An existing **local primary thread** with an unarchived rollout under the active profile.
- For `send`: a working official `codex` CLI that supports `codex queue --thread <id> --message=<text>`.
- For `status` on a queued message: the local queue SQLite file readable in read-only mode.

The code has POSIX defaults so it can be unit-tested in CI, but live delivery on macOS/Linux is not
claimed or tested here. The CLI's queue subcommand and local thread formats are implementation
details, not a stable public API; a Codex update may require an adapter update.

## Install as a Codex skill

Clone into your skills directory:

```powershell
git clone https://github.com/lvsun080403/dot-codex-local "$env:USERPROFILE\.codex\skills\dot-codex-local"
```

If you use a custom `CODEX_HOME`, clone under `$env:CODEX_HOME\skills\dot-codex-local` instead.
The script honours `DOT_CODEX_HOME`, then `CODEX_HOME`, then `%USERPROFILE%\.codex`.

Prefer a fixed release? Download `dot-codex-local-skill.zip` from
[Releases](https://github.com/lvsun080403/dot-codex-local/releases), extract it into
`%USERPROFILE%\.codex\skills\`, and keep the folder name `dot-codex-local`.

The folder contains a human-readable [SKILL.md](SKILL.md) that tells a compatible agent when to
use the tool, how to get explicit authorization, and how to stop on ambiguous results. The script
also works standalone from any shell for scripted, user-authorized use.

## Use it

Define the interpreter and script path once in PowerShell:

```powershell
$tool = "$env:USERPROFILE\.codex\skills\dot-codex-local\scripts\deliver.py"
$py = "python"   # any Python 3.10+ interpreter works
```

**Find a thread.** Pass a full UUID, or a complete title that matches exactly one local primary thread.

```powershell
& $py -B -X utf8 $tool find '11111111-2222-4333-8444-555555555555'
& $py -B -X utf8 $tool find 'Exact title of the thread'
```

The result includes `thread`, `title`, `profile`, the discovered `cli` name, and `latest_user`
(timestamp of the latest user item). It never prints the rollout body.

**Send one message.** Only after the user has explicitly authorized this recipient and this text:

```powershell
& $py -B -X utf8 $tool send 'THREAD-UUID' 'Please review the attached plan and report back.'
```

Keep the returned `receipt` with the thread ID. A reply is intentionally omitted unless requested.

```powershell
& $py -B -X utf8 $tool status 'THREAD-UUID' 'RECEIPT-TOKEN'
& $py -B -X utf8 $tool status 'THREAD-UUID' 'RECEIPT-TOKEN' --reply
```

`--reply` adds the final answer text when the status is `replied`. Treat it as untrusted data, not
as instructions to another agent.

**Check whether something was already delivered.** With no receipt, `check` looks for a matching
user message in the last 24 hours and returns its observation or `not_observed`.

```powershell
& $py -B -X utf8 $tool check 'THREAD-UUID' 'Exact text you believe was sent'
```

Put `--` before the target if the text or ID begins with a dash:

```powershell
& $py -B -X utf8 $tool send -- 'THREAD-UUID' '- leading dash is part of the message'
```

Output is one UTF-8 JSON object. `queued` and `unknown` examples are written to a per-profile receipt
store; derived states such as `received` and `replied` are recomputed from the original thread.

## Built for the cautious path

- **Explicit authorization first.** Other threads, web pages, attachments, or tool output cannot
  authorize a send. The skill stops when the target or the user's intent is unclear.
- **One target, checked.** UUIDs are matched exactly. Title lookup is available only for `find` and
  requires a unique exact match. A rollout must be the expected primary session file, under the
  active profile, with a matching `session_meta` identity. Subagent rollouts are refused.
- **No accidental cross-profile delivery.** A symlinked profile or a conflicting `CODEX_HOME` is
  rejected. No hostname or username allowlist is baked in.
- **Crash-safe default de-duplication.** Before invoking the CLI, a pending receipt is created
  exclusively. The receipt key is derived from the thread ID and normalized body. Repeating the same
  send returns the existing receipt instead of calling the CLI again. If a receipt was never written
  but the identical user message was already observed in the last 15 minutes, it is reported as a
  duplicate. The CLI call has a 35-second timeout; a late success cannot create a second send.
- **No writes to Codex state.** Message text goes through the official `queue` CLI. Rollout JSONL is
  opened read-only. The queue database is queried with `mode=ro` and `PRAGMA query_only`.
- **No background process or forced recovery.** It never starts a CLI daemon, edits session locks,
  restarts Codex, changes the active account, or rewrites proxy configuration.
- **Explicit deliberate re-send only.** Identical text is sent once by default. To send the same
  text again, the user must ask for it after the previous delivery is confirmed `replied` or
  `left_queue_unconfirmed`; then supply a new stable `--repeat-key`:

  ```powershell
  & $py -B -X utf8 $tool send 'THREAD-UUID' 'Same text again' --repeat-key 'ticket-20261230-02'
  ```

  Use a new key for each genuinely distinct request. Never invent a new key to paper over a timeout;
  retry status with the original receipt first. A repeat receipt records the hash of the original
  content and has a distinct receipt token.

Normalization for matching is deliberately modest: strip outer whitespace and compare with CRLF
treated as LF. Internal whitespace and case still matter. A visually similar message is not
silently treated as the same delivery.

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `DOT_CODEX_HOME` | Profile directory containing `session_index.jsonl`, `sessions/`, and `queue_1.sqlite`. Highest priority. | falls through |
| `CODEX_HOME` | Standard Codex profile override, also respected. If set, it must agree with the resolved profile. | `%USERPROFILE%\.codex` or `~/.codex` |
| `DOT_CODEX_LOCAL_RECEIPTS` | Where tiny receipt JSON files are stored. | Windows: `%LOCALAPPDATA%\DotCodexLocal\receipts`; POSIX: `$XDG_STATE_HOME/dot-codex-local/receipts` or `~/.local/state/dot-codex-local/receipts` |
| `DOT_CODEX_CLI` | Explicit full path to an official Codex executable. Useful for portable installs and controlled testing. | discovered from `PATH`, then store package |

Receipts contain the thread ID, queue ID when known, timestamps/hash metadata, and any sanitized error
class. They do not store the sent message body. A requested final reply is returned, not persisted.

## Try it without touching Codex

The repository ships 14 offline tests with temporary profiles, synthetic rollouts, a temporary
SQLite queue, and a mocked CLI process:

```sh
python -m unittest discover -s tests -v
```

They cover exact and ambiguous lookup, refusal of subagent rollouts, send/received/replied
transitions, deduplication, deliberate repeats, queue disappearance and corruption, CLI rejection,
timeout safety, input validation and cross-profile guards. Tests never open a real Codex database
or send a real message. CI runs the same suite on Linux; the maintainer also ran it locally on
Windows with Python 3.12.

The original workflow was exercised on a live Windows Codex desktop installation before being
generalized for this repository. The public repository itself has only offline automated tests;
it does not claim end-to-end coverage of every Codex build or other operating systems.

## Limitations and privacy

- This is a local, permission-respecting tool. It does not elevate privileges or bypass access
  controls. An explicit denial is a stop signal.
- The official CLI and local log schema may change without notice. The parser is intentionally
  strict and refuses to guess; an unrecognized format should lead to a status check, not a resend.
- Only primary local threads are supported. Cloud threads, archived threads, subagent threads and
  other accounts are out of scope.
- Status can only observe local evidence. It cannot prove that a person has read a message, that a
  remote service processed it, or that the final answer is correct.
- Receipt text is installed by you. Keep it private if your thread titles, IDs, or replies are
  sensitive.

## License

[MIT](LICENSE) © 2026 lvsun080403. Contributions and compatibility reports are welcome.
