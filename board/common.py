"""Config and small helpers shared by the board tools.

Config is read from (first that exists): $BOARD_CONFIG, <repo>/config.json, <repo>/config.example.json.
Relative paths in the config are resolved against the config file's folder.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
NO_WINDOW = getattr(__import__('subprocess'), 'CREATE_NO_WINDOW', 0)

DEFAULTS = {
    'data_dir': './var', 'board_dir': './var/board', 'registry_file': './var/agent_registry.jsonl',
    'jobs_dirs': ['./var/jobs'], 'heartbeat_file': './var/last_selfcheck.txt', 'port': 8787, 'every_s': 5,
    'thresholds': {'job_quiet_warn_min': 15, 'job_quiet_fail_min': 45, 'agent_long_warn_min': 90,
                   'agent_long_fail_min': 240, 'heartbeat_late_min': 40, 'finished_keep_h': 24},
    'daemons': [{'match': 'status_board.py', 'name': 'board collector'}],
}


def config_path() -> Path:
    if os.environ.get('BOARD_CONFIG'):
        return Path(os.environ['BOARD_CONFIG']).resolve()
    local = REPO / 'config.json'
    return local if local.exists() else REPO / 'config.example.json'


def load_config() -> dict:
    p = config_path()
    try:
        with open(p, encoding='utf-8-sig') as f:
            cfg = json.load(f)
    except FileNotFoundError:
        cfg = {}
    out = {**DEFAULTS, **cfg}
    out['thresholds'] = {**DEFAULTS['thresholds'], **(cfg.get('thresholds') or {})}
    out['_base'] = str(p.parent)
    return out


def resolve(value, cfg: dict) -> Path:
    p = Path(os.path.expanduser(str(value)))
    return p if p.is_absolute() else (Path(cfg['_base']) / p).resolve()


def path_of(key: str, cfg: dict | None = None) -> Path:
    cfg = cfg or load_config()
    return resolve(cfg[key], cfg)


def now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def now_iso() -> str:
    return now().isoformat(timespec='seconds')


def parse_time(s) -> dt.datetime | None:
    if not s:
        return None
    try:
        t = dt.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def replace_retry(tmp: str, path: str) -> None:
    """os.replace with retries: on Windows a reader holding the file open makes it fail for a moment."""
    import time
    for i in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    os.replace(tmp, path)


def read_text(path, errors: str = 'strict') -> str:
    with open(path, encoding='utf-8', errors=errors) as f:
        return f.read()


def read_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def write_atomic(path, text: str) -> None:
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    replace_retry(tmp, path)
