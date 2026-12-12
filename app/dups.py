"""同じ写真・動画（中身がまったく同じファイル）を探す。
大きさが同じものだけ、先頭と末尾で見当をつけてから、全部を読んで確かめる（答えはライブラリに覚えておく）。"""
import hashlib
import os
import threading
from collections import defaultdict

STATE = {'running': False, 'done': 0, 'total': 0, 'groups': [], 'error': '', 'ran': False}


def _quick(path, size):
    h = hashlib.sha1(str(size).encode())
    with open(path, 'rb') as f:
        h.update(f.read(65536))
        if size > 131072:
            f.seek(-65536, os.SEEK_END)
            h.update(f.read(65536))
    return h.hexdigest()


def _full(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def start(lib):
    if STATE['running']:
        return False
    STATE.update(running=True, done=0, total=0, groups=[], error='')

    def run():
        try:
            by_size = defaultdict(list)
            for m in lib.all():
                if m['size']:
                    by_size[m['size']].append(m)
            cands = [ms for ms in by_size.values() if len(ms) > 1]
            STATE['total'] = sum(len(ms) for ms in cands)
            groups = []
            for ms in cands:
                by_quick = defaultdict(list)
                for m in ms:
                    try:
                        by_quick[_quick(m['path'], m['size'])].append(m)
                    except OSError:
                        pass
                    STATE['done'] += 1
                for qs in by_quick.values():
                    if len(qs) < 2:
                        continue
                    by_full = defaultdict(list)
                    for m in qs:
                        key = f"{m['size']}:{int(m['mtime'] or 0)}"
                        h = m.get('hash') if m.get('hash_key') == key else None
                        if not h:
                            try:
                                h = _full(m['path'])
                            except OSError:
                                continue
                            lib.set_hash(m['id'], key, h)
                        by_full[h].append(m)
                    for fs in by_full.values():
                        if len(fs) > 1:
                            # 残すおすすめ：撮った日の情報があるもの → 古いもの → 名前の短いもの
                            fs.sort(key=lambda m: (m['taken_src'] == 'file', m['mtime'] or 0, len(m['name']), m['path']))
                            groups.append([m['id'] for m in fs])
            groups.sort(key=lambda g: -len(g))
            STATE['groups'] = groups
        except Exception as e:
            import traceback
            traceback.print_exc()
            STATE['error'] = str(e)
        finally:
            STATE.update(running=False, ran=True)
    threading.Thread(target=run, daemon=True, name='dups').start()
    return True
