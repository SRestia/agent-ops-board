"""Agent registry: one append-only JSONL file that records every agent / background job, so a status board can show
work it cannot otherwise see (subagents inside a chat app, GPT jobs, scripts).

  python agent_registry.py start --id <id> --name "<short name>" --model <exact model id> --task "<one line>"
                           [--parent <id>] [--kind window|subagent|background] [--expect <minutes>] [--task-id <board id>]
  python agent_registry.py end   --id <id> --result ok|fail|stopped|handoff [--note "..."]
  python agent_registry.py meta  --id <id> --model <actual model> [--effort ..] --note "<where you read it>"

--model must name an exact model ("gpt", "claude", "opus" alone are refused: the record must show which model ran);
"<model> high" is split into model + effort. Scripts with no AI write "local".
--expect N: the board flags the entry at 1.5x N minutes (warn) and 3x N (fail).
--task-id links the entry to a task on the task board; children inherit it from their parent.
File: config "registry_file" (override with BOARD_REGISTRY). Same format as the multi-llm-orchestrator registry.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config, path_of  # noqa: E402

GENERIC = {'gpt', 'chatgpt', 'codex', 'openai', 'deepseek', 'claude', 'anthropic', 'opus', 'sonnet', 'haiku', 'ai', 'llm'}
EFFORTS = {'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}
KINDS = ('window', 'subagent', 'background')


def path() -> str:
    return os.environ.get('BOARD_REGISTRY') or str(path_of('registry_file', load_config()))


def split_model(model: str, effort: str = '') -> tuple[str, str]:
    parts = str(model or '').split()
    if len(parts) > 1 and parts[-1].lower() in EFFORTS:
        return ' '.join(parts[:-1]), effort or parts[-1].lower()
    return str(model or '').strip(), effort


def vague(model: str) -> bool:
    s = re.sub(r'[(].*?[)]', '', str(model or '')).strip().lower()
    return not s or (s.split()[0] in GENERIC and not re.search(r'\d', s))


def write(*records: dict) -> None:
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'a', encoding='utf-8') as f:
        f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Append start / end / meta events to the agent registry.')
    ap.add_argument('event', choices=['start', 'end', 'meta'])
    ap.add_argument('--id', required=True)
    ap.add_argument('--name', default='')
    ap.add_argument('--model', default=None)
    ap.add_argument('--effort', default='')
    ap.add_argument('--task', default='')
    ap.add_argument('--result', default='ok', choices=['ok', 'fail', 'stopped', 'handoff'])
    ap.add_argument('--note', default='')
    ap.add_argument('--parent', default='')
    ap.add_argument('--kind', default='subagent', choices=KINDS)
    ap.add_argument('--expect', type=float, default=None, help='expected minutes')
    ap.add_argument('--task-id', default='')
    a = ap.parse_args(argv)
    rec = {'event': a.event, 'id': a.id, 't': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}
    if a.event == 'start' and not a.model and a.kind != 'window':
        ap.error('subagent / background entries need --model (the exact model id)')
    model, effort = split_model(a.model or 'unrecorded', a.effort)
    if a.event in ('start', 'meta') and a.model and vague(model):
        ap.error(f'--model "{a.model}" is a family name; write the exact model id (effort goes in --effort)')
    if a.event == 'meta':
        if a.model:
            rec['model'] = model
        if effort:
            rec['effort'] = effort
        if a.task_id:
            rec['task_id'] = a.task_id
        rec['note'] = a.note
    elif a.event == 'start':
        rec.update(name=a.name or a.id[:8], model=model, task=a.task, parent=a.parent, kind=a.kind)
        if effort:
            rec['effort'] = effort
        if a.task_id:
            rec['task_id'] = a.task_id
        if a.expect is not None:
            if not a.expect > 0:
                ap.error('--expect must be a positive number of minutes')
            rec['expect_min'] = a.expect
    else:
        rec.update(result=a.result, note=a.note)
    write(rec)
    print('ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
