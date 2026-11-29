"""Status board collector + local page server.

Every few seconds (default 5) it collects the state of all background work and writes live.json / live.js into the
board folder; a page on 127.0.0.1 shows it and lets a person drag tasks between horizons and change their status.

What it looks at
  - the agent registry (agent_registry.py / hooks): windows, subagents and background jobs, nested by parent;
    running entries are judged against their expected minutes (1.5x = warn, 3x = fail) or default limits;
  - job launch logs (*.launch.log in config "jobs_dirs"): a log ending in "exit=.. ok=.. secs=.." is finished,
    otherwise running; a running log that has not changed for N minutes is "quiet" (warn / fail);
  - long-running scripts named in config "daemons" (by command-line match; needs psutil, optional);
  - the self-check heartbeat file (agent_status.py --heartbeat writes it); late = warn;
  - a summary of the task board.
Every item carries "last_ok": the last time the collector saw it healthy.

  python status_board.py                 collect forever + serve http://127.0.0.1:<port>/
  python status_board.py --once          collect once, print counts, exit
  python status_board.py --no-server     collect forever, no page server
Page API (127.0.0.1 only; Host and Origin are checked):
  GET  /  /board.js  /board.css  /live.json  /api/tasks
  POST /api/op   {"op": "move", "id", "horizon"} or {"op": "set", "id", "status"}   (by = "user")
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import HERE, load_config, now, parse_time, path_of, read_json, read_text, resolve, write_atomic  # noqa: E402
import task_board as tb  # noqa: E402

WEB = HERE / 'web'
EXIT_RE = re.compile(r'exit=(-?\d+) ok=(\w+) secs=(\d+)')
MODEL_RE = re.compile(r'^model=(\S+) effort=(\S+)', re.M)
RANK = {'ok': 0, 'warn': 1, 'fail': 2}


def worst(states) -> str:
    return max(states, key=lambda s: RANK.get(s, 0), default='ok')


def minutes_since(t, ref) -> float | None:
    return None if t is None else max(0.0, (ref - t).total_seconds() / 60)


# ---------------------------------------------------------------- registry
def registry_items(path: str, ref, th: dict) -> list[dict]:
    starts, ends, metas = {}, {}, {}
    try:
        lines = read_text(path).splitlines()
    except FileNotFoundError:
        lines = []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        aid = r.get('id')
        if r.get('event') == 'start':
            starts[aid] = r                 # the last start line wins (hooks rewrite it with better details)
        elif r.get('event') == 'end':
            ends[aid] = r
        elif r.get('event') == 'meta':
            metas.setdefault(aid, {}).update({k: v for k, v in r.items() if k in ('model', 'effort', 'task_id')})
    items = []
    for aid, s in starts.items():
        s = {**s, **metas.get(aid, {})}
        t0 = parse_time(s.get('t'))
        e = ends.get(aid)
        te = parse_time(e.get('t')) if e else None
        finished = bool(e and te and t0 and te >= t0)
        kind = s.get('kind', 'subagent')
        it = {'key': f'reg:{aid}', 'id': aid, 'name': s.get('name') or aid, 'kind': kind, 'model': s.get('model', ''),
              'effort': s.get('effort', ''), 'task': s.get('task', ''), 'parent': s.get('parent', ''),
              'task_id': s.get('task_id', ''), 'started': s.get('t'), 'source': 'registry'}
        if finished:
            if minutes_since(te, ref) > th['finished_keep_h'] * 60:
                continue
            it.update(state='finished', health='ok' if e.get('result') in ('ok', 'handoff') else 'fail',
                      ended=e.get('t'), result=e.get('result'), note=e.get('note', ''),
                      minutes=minutes_since(t0, te))
        else:
            age = minutes_since(t0, ref) or 0
            it.update(state='online' if kind == 'window' else 'running', minutes=age)
            if kind == 'window':
                it['health'] = 'ok'
            else:
                exp = s.get('expect_min')
                warn, fail = (1.5 * float(exp), 3 * float(exp)) if exp else (th['agent_long_warn_min'], th['agent_long_fail_min'])
                it['health'] = 'fail' if age > fail else 'warn' if age > warn else 'ok'
                if it['health'] != 'ok':
                    it['why'] = f'running {age:.0f} min (limit {warn:.0f} / {fail:.0f})'
        items.append(it)
    by = {i['id']: i for i in items}
    for i in items:                                  # children inherit the task id of their parent
        p, hops = by.get(i['parent']), 0
        while not i['task_id'] and p and hops < 5:
            i['task_id'], p, hops = p.get('task_id', ''), by.get(p.get('parent')), hops + 1
    return items


# ---------------------------------------------------------------- job logs
def job_items(dirs: list[str], ref, th: dict) -> list[dict]:
    items = []
    for d in dirs:
        for launch in sorted(glob.glob(os.path.join(d, '*.launch.log'))):
            name = os.path.basename(launch)[:-len('.launch.log')]
            try:
                txt = read_text(launch, 'replace')
            except OSError:
                continue
            mtime = os.path.getmtime(launch)
            changed = minutes_since(dt.datetime.fromtimestamp(mtime, ref.tzinfo), ref)
            it = {'key': f'job:{name}', 'id': name, 'name': name, 'kind': 'job', 'source': 'launch log'}
            m = MODEL_RE.search(txt)
            if m:
                it.update(model=m.group(1), effort=m.group(2))
            x = EXIT_RE.search(txt)
            if x:
                if changed > th['finished_keep_h'] * 60:
                    continue
                ok = x.group(2) == 'True'
                it.update(state='finished', health='ok' if ok else 'fail', result='ok' if ok else f'exit {x.group(1)}',
                          minutes=int(x.group(3)) / 60)
            else:
                it.update(state='running', minutes=changed,
                          health='fail' if changed > th['job_quiet_fail_min'] else 'warn' if changed > th['job_quiet_warn_min'] else 'ok')
                if it['health'] != 'ok':
                    it['why'] = f'log quiet for {changed:.0f} min'
            items.append(it)
    return items


# ---------------------------------------------------------------- processes / heartbeat
def daemon_items(daemons: list[dict]) -> list[dict]:
    try:
        import psutil
    except ImportError:
        return [{'key': f'daemon:{d["match"]}', 'name': d.get('name') or d['match'], 'kind': 'daemon',
                 'state': 'unknown', 'health': 'ok', 'why': 'psutil not installed'} for d in daemons]
    cmdlines = []
    for p in psutil.process_iter(['pid', 'cmdline']):
        try:
            cmdlines.append((p.info['pid'], ' '.join(p.info['cmdline'] or [])))
        except (psutil.Error, TypeError):
            continue
    out = []
    for d in daemons:
        pids = [pid for pid, c in cmdlines if d['match'] in c and pid != os.getpid()]
        if d['match'] == 'status_board.py':
            pids = pids or [os.getpid()]          # the collector itself
        out.append({'key': f'daemon:{d["match"]}', 'name': d.get('name') or d['match'], 'kind': 'daemon',
                    'state': 'alive' if pids else 'dead', 'health': 'ok' if pids else 'fail', 'pids': pids,
                    **({} if pids else {'why': 'process not found'})})
    return out


def heartbeat(cfg: dict, ref) -> dict:
    p = path_of('heartbeat_file', cfg)
    try:
        t = parse_time(read_text(p).strip())
    except OSError:
        t = None
    late = cfg['thresholds']['heartbeat_late_min']
    age = minutes_since(t, ref)
    return {'at': t.isoformat() if t else None, 'minutes': age,
            'health': 'warn' if age is None or age > late else 'ok',
            'why': 'no self-check yet' if age is None else (f'last self-check {age:.0f} min ago' if age > late else '')}


# ---------------------------------------------------------------- collect / write
def load_state(path: str) -> dict:
    try:
        return read_json(path)
    except (OSError, ValueError):
        return {}


def collect(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    ref, th = now(), cfg['thresholds']
    bdir = str(path_of('board_dir', cfg))
    items = registry_items(str(path_of('registry_file', cfg)), ref, th)
    items += job_items([str(resolve(d, cfg)) for d in cfg['jobs_dirs']], ref, th)
    items += daemon_items(cfg['daemons'])
    state_file = os.path.join(bdir, '_state.json')
    st = load_state(state_file)
    for it in items:
        if it.get('health') == 'ok':
            st[it['key']] = ref.isoformat(timespec='seconds')
        it['last_ok'] = st.get(it['key'])
    hb = heartbeat(cfg, ref)
    try:
        tasks = tb.summary(read_json(os.path.join(bdir, 'tasks.json')))
    except (OSError, ValueError):
        tasks = None
    alerts = [{'name': i['name'], 'health': i['health'], 'why': i.get('why') or i.get('result', '')}
              for i in items if i.get('health') in ('warn', 'fail')]
    if hb['health'] != 'ok':
        alerts.append({'name': 'self-check', 'health': hb['health'], 'why': hb['why']})
    alerts.sort(key=lambda a: -RANK[a['health']])
    counts = {'running': sum(i.get('state') in ('running', 'online', 'alive') for i in items),
              'finished': sum(i.get('state') == 'finished' for i in items),
              'warn': sum(i.get('health') == 'warn' for i in items), 'fail': sum(i.get('health') == 'fail' for i in items)}
    os.makedirs(bdir, exist_ok=True)
    write_atomic(state_file, json.dumps(st))
    return {'generated_at': ref.isoformat(timespec='seconds'), 'every_s': cfg['every_s'], 'overall': worst([a['health'] for a in alerts]),
            'counts': counts, 'alerts': alerts, 'items': items, 'heartbeat': hb, 'tasks': tasks}


def write_once(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    d = collect(cfg)
    bdir = str(path_of('board_dir', cfg))
    body = json.dumps(d, ensure_ascii=False, default=str)
    write_atomic(os.path.join(bdir, 'live.json'), body)
    write_atomic(os.path.join(bdir, 'live.js'), f'window.BOARD_LIVE = {body};\n')
    return d


# ---------------------------------------------------------------- page server
WAKE = threading.Event()
PAGE_OPS = {'move': ('id', 'horizon'), 'set': ('id', 'status')}
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'), '/index.html': ('index.html', 'text/html; charset=utf-8'),
          '/board.js': ('board.js', 'text/javascript; charset=utf-8'), '/board.css': ('board.css', 'text/css; charset=utf-8')}


def make_handler(cfg: dict):
    port = cfg['port']
    hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
    origins = {f'http://{h}' for h in hosts}
    bdir = str(path_of('board_dir', cfg))

    class Handler(BaseHTTPRequestHandler):
        server_version = 'AgentOpsBoard/1'

        def log_message(self, *a):            # pythonw has no console
            pass

        def send(self, code: int, body, ctype: str = 'text/plain; charset=utf-8') -> None:
            b = body.encode('utf-8') if isinstance(body, str) else body
            self.send_response(code)
            for k, v in (('Content-Type', ctype), ('Content-Length', str(len(b))), ('Cache-Control', 'no-store'),
                         ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY')):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def send_json(self, code: int, obj) -> None:
            self.send(code, json.dumps(obj, ensure_ascii=False), 'application/json; charset=utf-8')

        def send_file(self, p: str, ctype: str) -> None:
            try:
                with open(p, 'rb') as f:
                    self.send(200, f.read(), ctype)
            except OSError:
                self.send(404, 'not found')

        def do_GET(self):
            if self.headers.get('Host', '') not in hosts:
                return self.send(403, 'forbidden')
            u = urllib.parse.urlsplit(self.path).path
            if u in STATIC:
                name, ctype = STATIC[u]
                return self.send_file(str(WEB / name), ctype)
            if u == '/live.json':
                return self.send_file(os.path.join(bdir, 'live.json'), 'application/json; charset=utf-8')
            if u == '/api/tasks':
                try:
                    d = read_json(os.path.join(bdir, 'tasks.json'))
                except (OSError, ValueError) as e:
                    return self.send_json(500, {'ok': False, 'error': str(e)})
                d['tasks'] = [{k: v for k, v in t.items() if k != 'history'} for t in d.get('tasks', [])]
                return self.send_json(200, d)
            self.send(404, 'not found')

        def do_POST(self):
            if self.headers.get('Host', '') not in hosts or self.headers.get('Origin') not in origins:
                return self.send_json(403, {'ok': False, 'error': 'only the local board page may write'})
            if urllib.parse.urlsplit(self.path).path != '/api/op':
                return self.send_json(404, {'ok': False, 'error': 'not found'})
            if not (self.headers.get('Content-Type') or '').startswith('application/json'):
                return self.send_json(415, {'ok': False, 'error': 'JSON expected'})
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = 0
            if not 0 < n <= 65536:
                return self.send_json(413, {'ok': False, 'error': 'empty or too large'})
            try:
                op = json.loads(self.rfile.read(n))
            except ValueError:
                return self.send_json(400, {'ok': False, 'error': 'invalid JSON'})
            keys = PAGE_OPS.get(op.get('op')) if isinstance(op, dict) else None
            if keys is None:
                return self.send_json(400, {'ok': False, 'error': 'the page may only move tasks or change status'})
            op = {'op': op['op'], **{k: op[k] for k in keys if k in op}}
            try:
                os.environ['BOARD_DIR'] = bdir
                res = tb.apply(op, by='user')
            except tb.Refused as ex:
                return self.send_json(409, {'ok': False, 'error': str(ex)})
            except Exception as ex:
                return self.send_json(500, {'ok': False, 'error': f'{type(ex).__name__}: {ex}'})
            WAKE.set()
            self.send_json(200, {'ok': True, 'rev': res['rev'], 'changes': res['changes']})

    return Handler


class ExclusiveServer(ThreadingHTTPServer):
    """Refuse to share the port. On Windows SO_REUSEADDR (the http.server default) lets a second process bind a
    port that is already serving and silently take over its requests; SO_EXCLUSIVEADDRUSE makes the bind fail."""
    allow_reuse_address = os.name != 'nt'

    def server_bind(self):
        import socket
        if os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def start_server(cfg: dict) -> ThreadingHTTPServer | None:
    try:
        srv = ExclusiveServer(('127.0.0.1', cfg['port']), make_handler(cfg))
    except OSError as ex:                     # port taken: keep collecting, page stays read-only
        print(f'page server not started on {cfg["port"]}: {ex!r}', file=sys.stderr)
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name='board-http', daemon=True).start()
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Collect agent / job status and serve the local board page.')
    ap.add_argument('--once', action='store_true')
    ap.add_argument('--no-server', action='store_true')
    ap.add_argument('--every', type=int, default=None)
    a = ap.parse_args(argv)
    cfg = load_config()
    os.environ.setdefault('BOARD_DIR', str(path_of('board_dir', cfg)))
    if a.once:
        d = write_once(cfg)
        print(f"items={len(d['items'])} running={d['counts']['running']} warn={d['counts']['warn']} "
              f"fail={d['counts']['fail']} alerts={len(d['alerts'])}")
        return 0
    if not a.no_server and start_server(cfg):
        print(f'board: http://127.0.0.1:{cfg["port"]}/', flush=True)
    every = a.every or cfg['every_s']
    err_log = os.path.join(str(path_of('board_dir', cfg)), '_error.log')
    while True:
        try:
            write_once(cfg)
        except Exception as ex:               # keep the board alive; show nothing new this round
            with open(err_log, 'a', encoding='utf-8') as f:
                f.write(f'{now().isoformat()} {ex!r}\n')
        WAKE.wait(every)
        WAKE.clear()


if __name__ == '__main__':
    sys.exit(main())
