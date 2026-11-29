"""Incremental folder backup with a restore that is verified, e.g. for AI coding-agent session logs
(Claude Code keeps them under ~/.claude/projects and prunes old ones).

Each run writes <dest_root>/<date>/ containing only files that are new or changed since the previous backup, plus
  _manifest.tsv   the whole source at this moment (path, size, mtime_ns); deleted files are simply absent
  _info.json      kind (full / incremental), previous backup, counts of new / changed / deleted files
Only copies (timestamps kept); never deletes or edits the source or older backups. Does not read file contents,
except to byte-compare a file whose size is the same and only its modification time moved (unchanged content is
not copied again).
Change test: relative path + size + mtime (<= 2 s difference = unchanged).

Restore to a given date: follow "previous" back to a full backup, copy the full one, lay each incremental over it
in date order (later wins), keep only what the target manifest lists, then check every size. Older backups must be
kept: files deleted at the source live only in them.

  python backup.py [DATE] --src <folder> --dest-root <folder> [--full] [--include PREFIX ...] [--exclude PREFIX ...]
  python backup.py --restore DATE --dest-root <folder> --to <empty folder>
  python backup.py --restore DATE --dest-root <folder> --check-only
--include / --exclude filter the top-level folders of --src by name prefix (default: all). Defaults for --src,
--dest-root and the filters come from config "backup".
"""
from __future__ import annotations

import argparse
import filecmp
import json
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_config, resolve  # noqa: E402

MANIFEST, INFO = '_manifest.tsv', '_info.json'
TOL_NS = 2 * 10**9


def lp(p) -> str:
    """Windows long-path prefix (> 260 chars), needed when restoring into deep folders."""
    p = os.path.abspath(p)
    return '\\\\?\\' + p if os.name == 'nt' and not p.startswith('\\\\?\\') else p


def copy(a, b) -> int:
    os.makedirs(lp(os.path.dirname(b)), exist_ok=True)
    shutil.copy2(lp(a), lp(b))
    return os.path.getsize(lp(b))


def scan(root, include=(), exclude=()) -> dict:
    """{relative path: (size, mtime_ns)} for every file under the selected top-level folders of root."""
    out, base = {}, lp(root)
    for d in sorted(Path(root).iterdir()):
        if not d.is_dir() or (include and not d.name.startswith(tuple(include))) or (exclude and d.name.startswith(tuple(exclude))):
            continue
        for r, _, fs in os.walk(lp(d)):
            for f in fs:
                p = os.path.join(r, f)
                st = os.stat(p)
                out[os.path.relpath(p, base).replace('\\', '/')] = (st.st_size, st.st_mtime_ns)
    return out


def read_manifest(bdir: Path) -> dict:
    m = {}
    with open(bdir / MANIFEST, encoding='utf-8') as fh:
        next(fh)
        for line in fh:
            rel, size, mt = line.rstrip('\n').split('\t')
            m[rel] = (int(size), int(mt))
    return m


def state_of(bdir: Path) -> dict:
    return read_manifest(bdir) if (bdir / MANIFEST).exists() else scan(bdir)


def info_of(bdir: Path) -> dict:
    f = bdir / INFO
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else {'kind': 'full', 'previous': None}


def chain_of(bdir: Path, root: Path) -> list[Path]:
    """[full, incremental 1, ..., this one]."""
    chain, b = [], Path(bdir)
    while True:
        chain.append(b)
        i = info_of(b)
        if i['kind'] == 'full':
            break
        b = Path(i['previous'])
        if not b.exists():                               # the backup root moved: look it up by name
            b = Path(root) / b.name
    return chain[::-1]


def holders(chain: list[Path]) -> dict:
    """relative path -> the last backup in the chain that holds a copy."""
    where = {}
    for b in chain:
        for rel in scan(b):
            where[rel] = b
    return where


def write_meta(dest: Path, state: dict, info: dict) -> None:
    with open(dest / MANIFEST, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('path\tsize\tmtime_ns\n')
        for rel in sorted(state):
            fh.write(f'{rel}\t{state[rel][0]}\t{state[rel][1]}\n')
    (dest / INFO).write_text(json.dumps(info, indent=1), encoding='utf-8')


def backup(day: str, src: Path, dest_root: Path, prev: Path | None, full: bool, include=(), exclude=()) -> dict:
    t0 = time.time()
    dest = dest_root / day
    if prev is None and not full and dest_root.exists():
        older = sorted(p for p in dest_root.iterdir() if p.is_dir() and p.name < day)
        prev = older[-1] if older else None
    cur = scan(src, include, exclude)
    if prev is None or full:
        todo, new, changed, gone, only_time = sorted(cur), len(cur), 0, 0, 0
    else:
        old = state_of(prev)
        new_l = [r for r in cur if r not in old]
        changed_l = [r for r in cur if r in old and cur[r][0] != old[r][0]]
        touched = [r for r in cur if r in old and cur[r][0] == old[r][0] and abs(cur[r][1] - old[r][1]) > TOL_NS]
        where = holders(chain_of(prev, dest_root)) if touched else {}
        same = [r for r in touched if r in where and filecmp.cmp(lp(src / r), lp(where[r] / r), shallow=False)]
        changed_l += [r for r in touched if r not in same]
        todo, gone = sorted(new_l + changed_l), len([r for r in old if r not in cur])
        new, changed, only_time = len(new_l), len(changed_l), len(same)
    dest.mkdir(parents=True, exist_ok=True)
    size = 0
    for rel in todo:
        size += copy(src / rel, dest / rel)
        st = os.stat(lp(dest / rel))                     # a file still being written: the manifest follows the copy
        cur[rel] = (st.st_size, st.st_mtime_ns)
    kind = 'full' if prev is None or full else 'incremental'
    info = {'kind': kind, 'date': day, 'previous': None if kind == 'full' else str(prev).replace('\\', '/'),
            'source_files': len(cur), 'new': new, 'changed': changed, 'touched_unchanged': only_time,
            'deleted_at_source': gone, 'copied': len(todo), 'bytes': size}
    write_meta(dest, cur, info)
    print(f'{kind}, previous {prev.name if prev and kind == "incremental" else "none"}: new {new}, changed {changed}, '
          f'touched but unchanged {only_time}, deleted at source {gone}')
    print(f'SUMMARY {day}: {kind} {len(todo)} files, {size / 1e6:.1f} MB, {time.time() - t0:.0f} s; source has {len(cur)}')
    return info


def restore(day: str, dest_root: Path, out: Path | None, check_only: bool) -> dict:
    chain = chain_of(dest_root / day, dest_root)
    want = state_of(chain[-1])
    where = holders(chain)
    miss = [r for r in want if r not in where]
    bad = [r for r in want if r in where and os.path.getsize(lp(where[r] / r)) != want[r][0]]
    print('chain: ' + ' -> '.join(b.name for b in chain))
    print(f'target {len(want)} files; restorable {len(want) - len(miss)}; missing {len(miss)}; size mismatch {len(bad)}')
    for r in (miss + bad)[:10]:
        print('  problem:', r)
    res = {'chain': [b.name for b in chain], 'target': len(want), 'missing': len(miss), 'mismatch': len(bad)}
    if check_only or out is None:
        return res
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        sys.exit(f'restore folder {out} is not empty; stopping')
    for rel in want:
        if rel in where:
            copy(where[rel] / rel, out / rel)
    print(f'restored to {out}')
    return res


def main(argv=None) -> int:
    b = load_config().get('backup') or {}
    cfg = load_config()
    ap = argparse.ArgumentParser(description='Incremental backup with verified restore.')
    ap.add_argument('day', nargs='?', default=date.today().isoformat())
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--src', default=str(resolve(b['src'], cfg)) if b.get('src') else None)
    ap.add_argument('--dest-root', default=str(resolve(b['dest_root'], cfg)) if b.get('dest_root') else None)
    ap.add_argument('--previous')
    ap.add_argument('--include', nargs='*', default=b.get('include_prefixes') or [])
    ap.add_argument('--exclude', nargs='*', default=b.get('exclude_prefixes') or [])
    ap.add_argument('--restore')
    ap.add_argument('--to')
    ap.add_argument('--check-only', action='store_true')
    a = ap.parse_args(argv)
    if not a.dest_root:
        ap.error('--dest-root is required (or set backup.dest_root in config)')
    if a.restore:
        r = restore(a.restore, Path(a.dest_root), Path(a.to) if a.to else None, a.check_only or not a.to)
        return 0 if not (r['missing'] or r['mismatch']) else 1
    if not a.src:
        ap.error('--src is required (or set backup.src in config)')
    backup(a.day, Path(a.src), Path(a.dest_root), Path(a.previous) if a.previous else None, a.full, a.include, a.exclude)
    return 0


if __name__ == '__main__':
    sys.exit(main())
