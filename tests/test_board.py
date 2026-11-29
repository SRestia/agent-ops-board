"""Offline tests (standard library only; psutil optional).

  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'board'))


def iso(minutes_ago: float) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).isoformat(timespec='seconds')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='board-test-'))
        cfg = {'board_dir': str(self.tmp / 'board'), 'registry_file': str(self.tmp / 'reg.jsonl'),
               'jobs_dirs': [str(self.tmp / 'jobs')], 'heartbeat_file': str(self.tmp / 'hb.txt'), 'daemons': []}
        (self.tmp / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
        self.old = dict(os.environ)
        os.environ['BOARD_CONFIG'] = str(self.tmp / 'config.json')
        os.environ.pop('BOARD_DIR', None)
        (self.tmp / 'board').mkdir()
        (self.tmp / 'jobs').mkdir()
        shutil.copy(REPO / 'sample_data' / 'tasks.json', self.tmp / 'board' / 'tasks.json')

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)


class TestTaskBoard(Base):
    def test_ai_cannot_override_person_rating(self):
        import task_board as tb
        with self.assertRaises(tb.Refused):
            tb.apply({'op': 'set', 'id': 'de-1', 'urgency': 'low', 'why': 'x'}, by='agent-a')
        res = tb.apply({'op': 'set', 'id': 'de-1', 'urgency': 'low'}, by='user')
        self.assertEqual(res['changes'][0]['to'], 'low')

    def test_ai_added_item_goes_to_inbox_and_needs_person(self):
        import task_board as tb
        with self.assertRaises(tb.Refused):
            tb.apply({'op': 'add', 'project': 'demo', 'title': 'x', 'urgency': 'normal', 'importance': 'normal'}, by='agent-a')
        res = tb.apply({'op': 'add', 'project': 'demo', 'title': 'Release notes', 'desc': 'v1 notes', 'urgency': 'normal',
                        'importance': 'normal', 'why_u': 'soon', 'why_i': 'users', 'horizon': 'this_week'}, by='agent-a')
        new = res['changes'][0]['id']
        t = tb.by_id(tb.load())[new]
        self.assertEqual((t['horizon'], t['status']), ('inbox', 'proposed'))
        with self.assertRaises(tb.Refused):
            tb.apply({'op': 'move', 'id': new, 'horizon': 'this_week'}, by='agent-a')
        tb.apply({'op': 'move', 'id': new, 'horizon': 'this_week'}, by='user')
        self.assertEqual(tb.by_id(tb.load())[new]['status'], 'approved')

    def test_change_log_and_cursor(self):
        import task_board as tb
        tb.apply({'op': 'set', 'id': 'de-2', 'status': 'in_progress'}, by='user')
        self.assertEqual(len(tb.read_changes('lead')), 1)
        self.assertEqual(tb.read_changes('lead'), [])
        tb.apply({'op': 'set', 'id': 'de-2', 'progress': 'half'}, by='agent-b')
        self.assertEqual([r['field'] for r in tb.read_changes('lead')], ['progress'])

    def test_unknown_dependency_refused(self):
        import task_board as tb
        with self.assertRaises(tb.Refused):
            tb.apply({'op': 'set', 'id': 'de-1-2', 'deps': ['nope']}, by='agent-a')

    def test_summary_flags_inbox_and_blocked(self):
        import task_board as tb
        tb.apply({'op': 'set', 'id': 'de-3', 'status': 'blocked'}, by='user')
        s = tb.summary(tb.load())
        whys = {a['id']: a['why'] for a in s['attention']}
        self.assertEqual(whys['de-3'], 'blocked')
        self.assertIn('inbox', whys['de-4'])


class TestCollector(Base):
    def write_reg(self, rows):
        (self.tmp / 'reg.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')

    def test_registry_health_and_inheritance(self):
        import status_board as sb
        self.write_reg([
            {'event': 'start', 'id': 'w', 't': iso(300), 'name': 'w', 'kind': 'window', 'task_id': 'de-1'},
            {'event': 'start', 'id': 'a', 't': iso(10), 'name': 'a', 'kind': 'subagent', 'parent': 'w', 'expect_min': 20},
            {'event': 'start', 'id': 'b', 't': iso(40), 'name': 'b', 'kind': 'subagent', 'parent': 'w', 'expect_min': 20},
            {'event': 'start', 'id': 'c', 't': iso(70), 'name': 'c', 'kind': 'subagent', 'parent': 'w', 'expect_min': 20},
            {'event': 'start', 'id': 'd', 't': iso(30), 'name': 'd', 'kind': 'subagent', 'parent': 'w'},
            {'event': 'end', 'id': 'd', 't': iso(20), 'result': 'fail'},
        ])
        d = sb.collect()
        h = {i['id']: i['health'] for i in d['items']}
        self.assertEqual(h, {'w': 'ok', 'a': 'ok', 'b': 'warn', 'c': 'fail', 'd': 'fail'})
        self.assertEqual({i['task_id'] for i in d['items']}, {'de-1'})
        self.assertEqual(d['overall'], 'fail')

    def test_job_logs(self):
        import status_board as sb
        (self.tmp / 'jobs' / 'done.launch.log').write_text('model=m1 effort=low out=x\nexit=0 ok=True secs=120 out=x\n')
        (self.tmp / 'jobs' / 'bad.launch.log').write_text('exit=1 ok=False secs=5 out=x\n')
        quiet = self.tmp / 'jobs' / 'quiet.launch.log'
        quiet.write_text('model=m1 effort=low out=x\n')
        old = time.time() - 20 * 60
        os.utime(quiet, (old, old))
        items = {i['id']: i for i in sb.collect()['items']}
        self.assertEqual((items['done']['state'], items['done']['health'], items['done']['model']), ('finished', 'ok', 'm1'))
        self.assertEqual(items['bad']['health'], 'fail')
        self.assertEqual((items['quiet']['state'], items['quiet']['health']), ('running', 'warn'))

    def test_write_once_and_status_exit_code(self):
        import status_board as sb
        import agent_status
        sb.write_once()
        self.assertTrue((self.tmp / 'board' / 'live.json').exists())
        self.assertIn('window.BOARD_LIVE', (self.tmp / 'board' / 'live.js').read_text())
        self.assertEqual(agent_status.main(['--heartbeat']), 1)     # no heartbeat before this run -> warn
        self.assertEqual(agent_status.main([]), 0)                  # heartbeat written -> healthy


class TestBackup(unittest.TestCase):
    def test_incremental_then_verified_restore(self):
        import backup
        tmp = Path(tempfile.mkdtemp(prefix='backup-test-'))
        src, root = tmp / 'src', tmp / 'backups'
        (src / 'projA').mkdir(parents=True)
        (src / 'projB').mkdir()
        (src / 'projA' / 'one.jsonl').write_text('a' * 100)
        (src / 'projA' / 'two.jsonl').write_text('b' * 50)
        (src / 'projB' / 'skip.jsonl').write_text('c')
        i1 = backup.backup('2026-01-01', src, root, None, False, include=['projA'])
        self.assertEqual((i1['kind'], i1['copied']), ('full', 2))
        (src / 'projA' / 'one.jsonl').write_text('a' * 120)           # changed
        (src / 'projA' / 'two.jsonl').unlink()                         # deleted at source
        (src / 'projA' / 'three.jsonl').write_text('d' * 10)          # new
        i2 = backup.backup('2026-01-02', src, root, None, False, include=['projA'])
        self.assertEqual((i2['kind'], i2['new'], i2['changed'], i2['deleted_at_source'], i2['copied']),
                         ('incremental', 1, 1, 1, 2))
        out = tmp / 'restored'
        r = backup.restore('2026-01-02', root, out, False)
        self.assertEqual((r['missing'], r['mismatch']), (0, 0))
        self.assertEqual(sorted(p.name for p in (out / 'projA').iterdir()), ['one.jsonl', 'three.jsonl'])
        self.assertEqual((out / 'projA' / 'one.jsonl').read_text(), 'a' * 120)
        r1 = backup.restore('2026-01-01', root, None, True)            # the older state is still restorable
        self.assertEqual((r1['target'], r1['missing']), (2, 0))


if __name__ == '__main__':
    unittest.main()
