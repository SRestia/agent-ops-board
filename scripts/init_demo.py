"""Create a demo board under ./var with fake, neutral data (timestamps relative to now). Then run
  python board/status_board.py      and open http://127.0.0.1:8787/
Refuses to overwrite an existing tasks.json unless --force is given.
"""
import argparse
import datetime as dt
import json
import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'board'))
from common import load_config, path_of, resolve  # noqa: E402


def iso(minutes_ago: float) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).isoformat(timespec='seconds')


DEMO_REGISTRY = [
    {'event': 'start', 'id': 'win-docs', 'm': 180, 'name': 'docs window', 'model': 'example-model-large',
     'task': 'write the user guide', 'parent': '', 'kind': 'window', 'task_id': 'de-1'},
    {'event': 'start', 'id': 'sub-api-ref', 'm': 25, 'name': 'API reference draft', 'model': 'example-model-large',
     'effort': 'high', 'task': 'draft the API reference', 'parent': 'win-docs', 'kind': 'subagent', 'expect_min': 30},
    {'event': 'start', 'id': 'sub-link-check', 'm': 70, 'name': 'link checker', 'model': 'example-model-small',
     'task': 'check every link in docs/', 'parent': 'win-docs', 'kind': 'subagent', 'expect_min': 20},
    {'event': 'start', 'id': 'sub-spell', 'm': 50, 'name': 'spell check', 'model': 'example-model-small',
     'task': 'spell check the guide', 'parent': 'win-docs', 'kind': 'subagent'},
    {'event': 'end', 'id': 'sub-spell', 'm': 40, 'result': 'ok', 'note': ''},
    {'event': 'start', 'id': 'win-tests', 'm': 300, 'name': 'tests window', 'model': 'example-model-large',
     'task': 'keep the nightly tests green', 'parent': '', 'kind': 'window', 'task_id': 'de-2'},
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    cfg = load_config()
    bdir = str(path_of('board_dir', cfg))
    tasks = os.path.join(bdir, 'tasks.json')
    if os.path.exists(tasks) and not a.force:
        print(f'{tasks} exists; use --force to replace it with the demo data')
        return 1
    os.makedirs(bdir, exist_ok=True)
    shutil.copy(os.path.join(REPO, 'sample_data', 'tasks.json'), tasks)
    open(os.path.join(bdir, 'changes.jsonl'), 'w').close()
    rf = str(path_of('registry_file', cfg))
    os.makedirs(os.path.dirname(rf), exist_ok=True)
    with open(rf, 'w', encoding='utf-8') as f:
        for r in DEMO_REGISTRY:
            r = dict(r)
            r['t'] = iso(r.pop('m'))
            f.write(json.dumps(r) + '\n')
    jobs = str(resolve(cfg['jobs_dirs'][0], cfg))
    os.makedirs(jobs, exist_ok=True)
    with open(os.path.join(jobs, 'nightly-tests.launch.log'), 'w', encoding='utf-8') as f:
        f.write('model=example-model-medium effort=medium out=var/out/nightly.md\n'
                'exit=0 ok=True secs=412 out=var/out/nightly.md\n')
    with open(os.path.join(jobs, 'integration-suite.launch.log'), 'w', encoding='utf-8') as f:
        f.write('model=example-model-medium effort=medium out=var/out/integration.md\n')
    print(f'demo data written under {os.path.dirname(rf)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
