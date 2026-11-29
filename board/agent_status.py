"""Self-check: a plain-text snapshot of all background work, meant to run on a schedule (e.g. every 20 minutes).

  python agent_status.py               print one line per item (state, health, minutes, why)
  python agent_status.py --heartbeat   also write the heartbeat file the board shows ("last self-check")
Exit code: 0 all healthy, 1 something needs attention (warn), 2 something failed, so a scheduler or another agent
can react without parsing text.
Also checks the collector itself: if live.json is older than 3 collection rounds, the board is reported DEAD.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config, now_iso, path_of, write_atomic  # noqa: E402
import status_board as sb  # noqa: E402


def collector_alive(cfg: dict) -> tuple[bool, float | None]:
    p = os.path.join(str(path_of('board_dir', cfg)), 'live.json')
    try:
        age = time.time() - os.path.getmtime(p)
    except OSError:
        return False, None
    return age <= 3 * max(int(cfg['every_s']), 1) + 10, age


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='Plain-text status snapshot / scheduled self-check.')
    ap.add_argument('--heartbeat', action='store_true')
    a = ap.parse_args(argv)
    cfg = load_config()
    d = sb.collect(cfg)
    print(f'# status {d["generated_at"]}  running={d["counts"]["running"]} warn={d["counts"]["warn"]} fail={d["counts"]["fail"]}')
    alive, age = collector_alive(cfg)
    worst = d['overall']
    if not alive:
        worst = 'fail'
        print('board collector | DEAD | ' + ('no live.json yet' if age is None else f'live.json {age:.0f} s old')
              + ' | start it with scripts/start_board.ps1')
    for it in d['items']:
        mins = it.get('minutes')
        print(' | '.join([it['name'], it.get('state', ''), it.get('health', ''),
                          '' if mins is None else f'{mins:.0f} min', it.get('why', '')]))
    hb = d['heartbeat']
    print(f'self-check heartbeat | {hb["at"] or "never"} | {hb["health"]}')
    if a.heartbeat:
        write_atomic(path_of('heartbeat_file', cfg), now_iso())
    return {'ok': 0, 'warn': 1, 'fail': 2}[worst]


if __name__ == '__main__':
    sys.exit(main())
