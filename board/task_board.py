"""Task board: one JSON file is the single source of truth (tasks.json); every field change appends a line to
changes.jsonl, so whoever coordinates the agents can see exactly what a person changed on the page and when.

Writers: the web page (via status_board.py's local API, by = "user") and the command line (by = an agent id).
Rules that keep people in charge of priorities:
  - top-level items have a horizon (this_week / next_week / later / inbox), urgency and importance;
    subtasks belong to one top-level item and only have status, assignees, dependencies;
  - an AI that sets urgency / importance must give a one-line reason; a rating a person set cannot be changed by an
    AI (it may only propose it in chat);
  - a top-level item added by an AI always lands in the inbox as "proposed" (with --suggest for where it should go);
    it counts as approved only when a person drags it out of the inbox (or the AI passes --user-said).

  python task_board.py list    [--project demo] [--all]
  python task_board.py add     --title ".." --desc ".." (--parent <id> | --project demo --urgency .. --importance ..
                               --why-u ".." --why-i ".." [--suggest this_week]) [--assignee ..] [--deps <id> ..] [--by agent-x]
  python task_board.py set     --id <id> [--status ..] [--progress ..] [--now ".."] [--next ".."] [--urgency .. --why ..]
                               [--horizon ..] [--user-said] [--by agent-x]
  python task_board.py changes [--reader agent-x] [--all] [--peek]       unread changes since this reader's cursor
  python task_board.py summary [--project demo] [--json]
Data folder: config "board_dir" (override with BOARD_DIR for test copies).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config, now_iso, path_of, read_json, read_text, replace_retry  # noqa: E402

HORIZONS = ['this_week', 'next_week', 'later', 'inbox']
URGENCY = ['urgent', 'high', 'normal', 'low', 'paused']
IMPORTANCE = ['critical', 'important', 'normal']
STATUS = ['proposed', 'approved', 'todo', 'in_progress', 'blocked', 'waiting_user', 'done', 'paused', 'dropped']
DONE = ('done', 'dropped')
ATTENTION = ('blocked', 'waiting_user')


class Refused(Exception):
    """An edit the rules do not allow; nothing was written. The message is shown to the user."""


def board_dir() -> str:
    return os.environ.get('BOARD_DIR') or str(path_of('board_dir', load_config()))


def files() -> dict:
    d = board_dir()
    return {'tasks': os.path.join(d, 'tasks.json'), 'changes': os.path.join(d, 'changes.jsonl'),
            'lock': os.path.join(d, 'tasks.lock'), 'cursors': os.path.join(d, '_cursors.json')}


class _Lock:
    """Cross-process lock file (page server thread + command-line writers). Stale after 30 s."""

    def __enter__(self):
        self.path, t0 = files()['lock'], time.time()
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 30:
                        os.remove(self.path)
                        continue
                except OSError:
                    continue
                if time.time() - t0 > 10:
                    raise Refused('the task file has been locked for over 10 s; try again')
                time.sleep(0.05)

    def __exit__(self, *exc):
        os.close(self.fd)
        try:
            os.remove(self.path)
        except OSError:
            pass


def load() -> dict:
    with open(files()['tasks'], encoding='utf-8') as f:
        return json.load(f)


def save(d: dict) -> None:
    p = files()['tasks']
    with open(p + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    replace_retry(p + '.tmp', p)


def _log(rows: list) -> None:
    if rows:
        with open(files()['changes'], 'a', encoding='utf-8') as f:
            f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))


def by_id(d: dict) -> dict:
    return {t['id']: t for t in d['tasks']}


def is_user(who: str) -> bool:
    return str(who).startswith('user')


def as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r'[,]', v) if x.strip()]
    return [str(x) for x in v if str(x).strip()]


def check(field: str, v) -> None:
    allowed = {'horizon': HORIZONS, 'urgency': URGENCY, 'importance': IMPORTANCE, 'status': STATUS}[field]
    if v not in allowed:
        raise Refused(f'{field} must be one of {" / ".join(allowed)}, got "{v}"')


def new_id(d: dict, t: dict) -> str:
    base = f'{t["parent"]}-' if t.get('parent') else f'{t["project"][:2]}-'
    ids, n = set(by_id(d)), 1
    while f'{base}{n}' in ids:
        n += 1
    return f'{base}{n}'


def apply(op: dict, by: str) -> dict:
    """One edit from the page or the command line -> {'rev', 'changes', 'data'}. Raises Refused (nothing written)."""
    with _Lock():
        d = load()
        rows = _op_add(d, op, by) if op.get('op') == 'add' else _op_edit(d, op, by)
        if rows:
            d['rev'] = int(d.get('rev', 0)) + 1
            d['updated_at'] = now_iso()
            for r in rows:
                r['rev'] = d['rev']
            save(d)
            _log(rows)
        return {'rev': d.get('rev', 0), 'changes': rows, 'data': d}


def _op_add(d: dict, op: dict, by: str) -> list:
    ids, ts = by_id(d), now_iso()
    title = str(op.get('title') or '').strip()
    if not title:
        raise Refused('a new task needs a title')
    parent = op.get('parent') or None
    desc = str(op.get('desc') or '').strip()
    t = {'title': title, 'desc': desc, 'parent': parent, 'status': op.get('status') or 'todo',
         'assignees': as_list(op.get('assignees')), 'deps': as_list(op.get('deps')), 'progress': '',
         'created_by': by, 'created_at': ts, 'history': []}
    if parent:
        p = ids.get(parent)
        if p is None:
            raise Refused(f'no such top-level item: {parent}')
        if p.get('parent'):
            raise Refused('subtasks are one level deep: attach to a top-level item')
        t['project'] = p['project']
    else:
        proj = op.get('project')
        if proj not in {p['id'] for p in d['projects']}:
            raise Refused(f'no such project: {proj}')
        t['project'] = proj
        check('urgency', op.get('urgency'))
        check('importance', op.get('importance'))
        if is_user(by):
            h = op.get('horizon') or 'inbox'
            rating = {f: {'by': 'user', 'at': ts} for f in ('urgency', 'importance')}
        else:
            h = 'inbox'                                   # AI-added items wait for a person's approval
            wu, wi = str(op.get('why_u') or '').strip(), str(op.get('why_i') or '').strip()
            if not (wu and wi):
                raise Refused('an AI adding a top-level item must give a reason for urgency and importance (--why-u / --why-i)')
            if not desc:
                raise Refused('an AI adding a top-level item must write a one-line --desc (what, why, deliverable)')
            rating = {'urgency': {'by': 'ai', 'who': by, 'why': wu, 'at': ts},
                      'importance': {'by': 'ai', 'who': by, 'why': wi, 'at': ts}}
            if op.get('suggest'):
                check('horizon', op['suggest'])
                t['suggest'] = op['suggest']
            if t['status'] == 'todo':
                t['status'] = 'proposed'
        check('horizon', h)
        t.update(horizon=h, urgency=op['urgency'], importance=op['importance'], rating=rating)
    check('status', t['status'])
    bad = [x for x in t['deps'] if x not in ids]
    if bad:
        raise Refused(f'unknown dependencies: {", ".join(bad)}')
    t['id'] = str(op.get('id') or '') or new_id(d, t)
    if t['id'] in ids:
        raise Refused(f'id {t["id"]} already exists')
    d['tasks'].append(t)
    return [{'t': ts, 'by': by, 'op': 'add', 'id': t['id'], 'project': t['project'], 'title': title,
             'field': 'created', 'from': None, 'to': t.get('horizon') or f'under {parent}'}]


def _op_edit(d: dict, op: dict, by: str) -> list:
    kind = op.get('op')
    if kind not in ('move', 'set'):
        raise Refused(f'unknown operation {kind!r}')
    t = by_id(d).get(op.get('id'))
    if t is None:
        raise Refused(f'no such task: {op.get("id")}')
    rows, ts = [], now_iso()

    def change(field, new, why=''):
        old = t.get(field)
        if old == new:
            return
        t[field] = new
        t.setdefault('history', []).append({'t': ts, 'by': by, 'field': field, 'from': old, 'to': new})
        del t['history'][:-50]
        rows.append({'t': ts, 'by': by, 'op': kind, 'id': t['id'], 'project': t['project'], 'title': t['title'],
                     'field': field, 'from': old, 'to': new, **({'why': why} if why else {})})

    for f in ('horizon', 'urgency', 'importance'):
        if op.get(f) is not None and t.get('parent'):
            raise Refused(f'subtasks have no {f}; they follow their top-level item')
    for f in ('urgency', 'importance'):
        v = op.get(f)
        if v is None or v == t.get(f):
            continue
        check(f, v)
        r = t.setdefault('rating', {}).get(f) or {}
        if not is_user(by) and r.get('by') == 'user':
            raise Refused(f'the {f} of "{t["title"]}" was set by a person ({t.get(f)}); an AI cannot change it, only propose')
        why = str(op.get('why') or '').strip()
        if not is_user(by) and not why:
            raise Refused(f'an AI setting {f} must give a reason (--why)')
        change(f, v, why)
        t['rating'][f] = {'by': 'user', 'at': ts} if is_user(by) else {'by': 'ai', 'who': by, 'why': why, 'at': ts}
    h = op.get('horizon')
    if h is not None and h != t.get('horizon'):
        check('horizon', h)
        if h == 'inbox' and not is_user(by):
            raise Refused('an AI cannot put items back into the inbox')
        if t.get('horizon') == 'inbox' and not is_user(by) and not op.get('user_said'):
            raise Refused('inbox items are approved by a person dragging them out (or --user-said after they said so)')
        was_inbox = t.get('horizon') == 'inbox'
        change('horizon', h)
        if was_inbox and t.get('status') == 'proposed':
            change('status', 'approved')
    if op.get('status') is not None:
        check('status', op['status'])
        change('status', op['status'])
    for f in ('progress', 'title', 'desc', 'due'):
        if op.get(f) is not None:
            change(f, str(op[f]))
    for f in ('assignees', 'deps'):
        if op.get(f) is not None:
            v = as_list(op[f])
            if f == 'deps':
                bad = [x for x in v if x not in by_id(d) or x == t['id']]
                if bad:
                    raise Refused(f'unknown dependencies: {", ".join(bad)}')
            change(f, v)
    if op.get('now') is not None or op.get('next') is not None:     # one-line progress update, other fields untouched
        cur = dict(t.get('detail') or {})
        for k in ('now', 'next'):
            if op.get(k) is not None:
                cur[k] = str(op[k]).strip()
        cur.update(at=ts, by=by)
        change('detail', cur)
    return rows


# ---------------------------------------------------------------- read side
def effective_status(t: dict, ids: dict) -> str:
    p = ids.get(t.get('parent'))
    if t.get('status') not in DONE and p and p.get('status') in ('paused', 'dropped'):
        return p['status']
    return t.get('status', 'todo')


def summary(d: dict, project: str | None = None, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    ids = by_id(d)
    ts = [t for t in d['tasks'] if project in (None, t['project'])]
    counts: dict = {}
    for t in ts:
        s = effective_status(t, ids)
        counts[s] = counts.get(s, 0) + 1
    attention = []
    for t in ts:
        s = effective_status(t, ids)
        if s in ATTENTION:
            attention.append({'id': t['id'], 'title': t['title'], 'why': s})
        elif s not in DONE and t.get('due'):
            try:
                if dt.date.fromisoformat(t['due']) < today:
                    attention.append({'id': t['id'], 'title': t['title'], 'why': f'overdue (due {t["due"]})'})
            except ValueError:
                pass
        if t.get('horizon') == 'inbox' and s == 'proposed':
            attention.append({'id': t['id'], 'title': t['title'], 'why': 'waiting for approval in the inbox'})
    return {'rev': d.get('rev', 0), 'counts': counts, 'attention': attention, 'total': len(ts)}


def read_changes(reader: str, all_: bool = False, peek: bool = False) -> list:
    f = files()
    try:
        rows = [json.loads(x) for x in read_text(f['changes']).splitlines() if x.strip()]
    except FileNotFoundError:
        rows = []
    try:
        cur = read_json(f['cursors'])
    except (OSError, ValueError):
        cur = {}
    seen = int(cur.get(reader, 0))
    out = rows if all_ else [r for r in rows if int(r.get('rev', 0)) > seen]
    if not peek and rows:
        cur[reader] = max(int(r.get('rev', 0)) for r in rows)
        with open(f['cursors'], 'w', encoding='utf-8') as fh:
            json.dump(cur, fh)
    return out


def change_line(r: dict) -> str:
    who = 'person' if is_user(r.get('by', '')) else r.get('by', '?')
    return f'r{r.get("rev")} {str(r.get("t", ""))[5:16].replace("T", " ")} {who}: {r.get("title")} {r.get("field")} {r.get("from")} -> {r.get("to")}'


def print_plan(d: dict, project: str | None, all_: bool) -> None:
    ids = by_id(d)
    tops = [t for t in d['tasks'] if not t.get('parent') and project in (None, t['project'])]
    for h in HORIZONS:
        group = [t for t in tops if t.get('horizon') == h and (all_ or t.get('status') not in DONE)]
        if not group:
            continue
        print(f'== {h}')
        for t in sorted(group, key=lambda x: (URGENCY.index(x['urgency']), IMPORTANCE.index(x['importance']))):
            print(f'  [{t["id"]}] {t["title"]}  ({t["urgency"]}/{t["importance"]}, {effective_status(t, ids)})')
            for s in [x for x in d['tasks'] if x.get('parent') == t['id'] and (all_ or x.get('status') not in DONE)]:
                print(f'      - [{s["id"]}] {s["title"]} ({effective_status(s, ids)})'
                      + (f' <- {", ".join(s["deps"])}' if s.get('deps') else ''))


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='Task board command line.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list'); p.add_argument('--project'); p.add_argument('--all', action='store_true')
    p = sub.add_parser('changes'); p.add_argument('--reader', default='agent'); p.add_argument('--all', action='store_true')
    p.add_argument('--peek', action='store_true')
    p = sub.add_parser('summary'); p.add_argument('--project'); p.add_argument('--json', action='store_true')
    for name in ('add', 'set'):
        p = sub.add_parser(name)
        p.add_argument('--by', default='agent')
        for k in ('title', 'desc', 'status', 'progress', 'due', 'now', 'next', 'urgency', 'importance', 'horizon', 'why'):
            p.add_argument('--' + k)
        p.add_argument('--assignee', dest='assignees', action='append')
        p.add_argument('--deps', nargs='*')
        if name == 'add':
            for k in ('parent', 'project', 'suggest', 'id'):
                p.add_argument('--' + k)
            p.add_argument('--why-u', dest='why_u'); p.add_argument('--why-i', dest='why_i')
        else:
            p.add_argument('--id', required=True)
            p.add_argument('--user-said', dest='user_said', action='store_true')
    a = ap.parse_args(argv)
    if a.cmd == 'list':
        print_plan(load(), a.project, a.all)
        return 0
    if a.cmd == 'changes':
        rows = read_changes(a.reader, a.all, a.peek)
        print('\n'.join(change_line(r) for r in rows) if rows else 'no new changes')
        return 0
    if a.cmd == 'summary':
        s = summary(load(), a.project)
        if a.json:
            print(json.dumps(s, ensure_ascii=False, indent=1))
        else:
            print(f'rev {s["rev"]}, {s["total"]} tasks: ' + ', '.join(f'{k} {v}' for k, v in sorted(s['counts'].items())))
            for x in s['attention']:
                print(f'  needs attention: [{x["id"]}] {x["title"]} ({x["why"]})')
        return 0
    op = {k: v for k, v in vars(a).items() if k not in ('cmd', 'by') and v not in (None, False)}
    op['op'] = 'add' if a.cmd == 'add' else ('move' if a.horizon else 'set')
    try:
        res = apply(op, a.by)
    except Refused as e:
        print(f'refused: {e}', file=sys.stderr)
        return 1
    print('\n'.join(change_line(r) for r in res['changes']) or 'nothing changed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
