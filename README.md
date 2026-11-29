# agent-ops-board

A local operations board for people who run many AI agents and background jobs at once: a collector that checks
every agent, job and long-running script every 5 seconds, a task board with drag-and-drop priorities and a full
change log, a scheduled self-check, and an incremental backup of agent session logs with a verified restore.

![Agents tab of the demo board](docs/screenshot.png)

![Tasks tab of the demo board](docs/screenshot-tasks.png)

*Demo board with fake data from `scripts/init_demo.py`.*

## Why

Chat apps for coding agents show little about subagents and background jobs once they are started: which model,
how long, whether it is stuck. When work is spread over several agent sessions, scheduled jobs and scripts, someone
has to be able to answer "what is running, what is stuck, and what changed in the plan" at a glance. This board
answers that from plain files (JSONL registry, launch logs, one tasks.json), so any agent or script can feed it.

## Features

- **Collector** (`board/status_board.py`): every 5 s gathers
  - agents from an append-only registry (`agent_registry.py`, or Claude Code hooks): windows, subagents and
    background jobs, nested by parent, task ids inherited from the parent;
  - job launch logs (`*.launch.log`): finished when the log ends with `exit=.. ok=.. secs=..`, otherwise running;
  - long-running scripts by command-line match (needs `psutil`, optional);
  - the self-check heartbeat and a task summary.

  Health rules: a running subagent is "warn" at 1.5x and "fail" at 3x its expected minutes (or default limits); a
  job log that stays quiet for 15 / 45 minutes is warn / fail; a late self-check is warn. Every item records the last
  time it was seen healthy. Output: `live.json` and `live.js`.
- **Local page** (127.0.0.1 only): Agents tab (alerts, counters, agent tree) and Tasks tab (four horizon columns,
  drag a card to re-plan it, change status from a menu). The write API accepts only "move" and "set status" from
  the board page itself (Host and Origin checked, size-limited JSON), and the server refuses to share its port.
- **Task board** (`board/task_board.py`): one `tasks.json` is the source of truth; every field change appends to
  `changes.jsonl` with who / when / from / to, and each reader keeps a cursor (`changes --reader X` shows only what
  is new). Rules that keep a person in charge: an AI must give a reason when it rates urgency or importance, cannot
  change a rating a person set, and the top-level items it adds wait in the inbox until a person drags them out.
- **Self-check** (`board/agent_status.py`): plain-text snapshot with exit code 0 / 1 / 2 (healthy / warn / fail),
  writes the heartbeat, and reports the collector DEAD when `live.json` stops updating. A PowerShell script
  registers it to run every 20 minutes.
- **Session log backup** (`board/backup.py`): incremental copies (path + size + mtime, byte-compare when only the
  time moved), a manifest and info file per run, and a restore that rebuilds any date from the chain and checks
  every file size; it never deletes or edits the source or older backups.

## Quick start

Python 3.10+, standard library only (`psutil` is optional, for the process check).

```bash
python scripts/init_demo.py          # fake, neutral demo data under ./var
python board/status_board.py         # then open http://127.0.0.1:8787/
python board/task_board.py list      # the same plan from the command line
python board/agent_status.py         # one-shot self-check
python -m unittest discover -s tests -v
```

Windows background setup (optional): `scripts/start_board.ps1` starts the collector hidden;
`scripts/register_tasks.ps1` registers it at logon plus the 20-minute self-check.
Settings: copy `config.example.json` to `config.json` (paths, port, thresholds, watched scripts, backup source).

Feed it from your own tools:

```bash
python board/agent_registry.py start --id sub-42 --name "API docs" --model <exact model id> --task "draft docs" --parent win-docs --expect 30
python board/agent_registry.py end --id sub-42 --result ok
python board/task_board.py set --id de-1-2 --now "half the endpoints done" --next "auth endpoints" --by agent-a
```

The registry format is the same as in the multi-llm-orchestrator repository, whose background
launcher and Claude Code hook write it automatically.

**Platform:** developed and used on Windows 11 (Windows-first: hidden `pythonw` start, Task Scheduler scripts,
long-path handling in the backup). Linux and macOS are not tested.

## Tech stack

Python 3 standard library (`http.server`, `json`, `argparse`, `unittest`), optional `psutil`, plain HTML / CSS /
JavaScript (no build step, no framework), Windows Task Scheduler (PowerShell).

## Layout

```text
board/status_board.py   collector + local page server and API
board/task_board.py     task source of truth, rules, change log, CLI
board/agent_registry.py append start / end / meta events
board/agent_status.py   scheduled self-check
board/backup.py         incremental backup + verified restore
board/web/              the page (index.html, board.js, board.css)
sample_data/tasks.json  neutral demo tasks
scripts/                demo seeding, hidden start, scheduled tasks
tests/                  offline unit tests
```

## My role

I designed this board for my own multi-agent workflow, split the work into tasks, had AI coding agents implement
them, and reviewed and accepted each piece. It is a cleaned, generic extraction of tools I use in a private
project: the internal dashboard's data, wording and project-specific rules were removed, the web page was rewritten
as a small neutral page, and the repository was re-tested on its own with fake demo data.

## License

MIT, see [LICENSE](LICENSE).
