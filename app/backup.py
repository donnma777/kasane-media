"""バックアップ：読み込んでいるフォルダの写真・動画を、別のフォルダ（外付け HDD・USB メモリ・NAS など）へフォルダの形のままコピーする。
2 回目からは増えた・変わったものだけ。★・アルバムなど Kasane のデータも「_Kasane のデータ」に入れる。

- 元で消したファイルを先からも消す（mirror）ときは、すぐは消さず「_消したもの\\日付」へ移す。
- 隠すフォルダは、選んだときだけ入れる（コピー先では隠れずに見えるため）。
- 裏のスレッドで、優先度を下げて動かす。途中でやめられる（書きかけは .part のまま残さない）。"""
import ctypes
import json
import os
import shutil
import sqlite3
import threading
import time

DATA_DIR = '_Kasane のデータ'
TRASH_DIR = '_消したもの'
SKIP_NAMES = {'thumbs.db', 'desktop.ini', '.ds_store'}
CHUNK = 4 * 1024 * 1024
DEFAULT = {'dest': '', 'mirror': False, 'priv': False, 'auto': False, 'last': None, 'skip': []}
STATE = {'running': False, 'phase': '', 'done': 0, 'total': 0, 'bytes_done': 0, 'bytes_total': 0, 'current': '',
         'errors': [], 'error': '', 'cancel': False, 'result': None, 'auto': False}
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def root_names(roots):
    """読み込むフォルダごとの、コピー先でのフォルダ名（同じ名前は番号を付けて分ける）"""
    names, used = [], set()
    for r in roots:
        base = os.path.basename(os.path.abspath(r).rstrip('\\/')) or os.path.abspath(r)[0]
        name, n = base, 2
        while name.casefold() in used or name.casefold() in (DATA_DIR.casefold(), TRASH_DIR.casefold()):
            name = f'{base} ({n})'
            n += 1
        used.add(name.casefold())
        names.append(name)
    return names


def _norm(p):
    return os.path.normcase(os.path.abspath(p)).rstrip('\\/') + os.sep


def check_dest(dest, roots, data_dir):
    """コピー先が使えるか。読み込むフォルダの中・それを含む場所・Kasane のデータの中は断る"""
    if not dest or not os.path.isdir(dest):
        raise ValueError('コピー先のフォルダが見つかりません（外付けのドライブならつないでください）')
    d = _norm(dest)
    for r in list(roots) + [data_dir]:
        rn = _norm(r)
        if d.startswith(rn) or rn.startswith(d):
            raise ValueError('コピー先は、読み込むフォルダや Kasane のフォルダの外にしてください（中や、それを含むフォルダは使えません）')


def plan(roots, dest, exclude_dirs, mirror):
    """コピーするもの・先から片付けるもの"""
    ex = [_norm(p) for p in exclude_dirs]
    copy, remove = [], []
    scanned = 0
    for root, name in zip(roots, root_names(roots)):
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            STATE['errors'].append(f'{root}: 見つかりません（つないでいないドライブ？）。このフォルダは飛ばしました')
            continue
        if any(_norm(root).startswith(e) for e in ex):
            continue
        base = os.path.join(dest, name)
        keep = set()
        for d, dirs, files in os.walk(root):
            if STATE['cancel']:
                raise Cancelled()
            dirs[:] = [x for x in dirs if not any(_norm(os.path.join(d, x)).startswith(e) for e in ex)]
            for f in files:
                if f.endswith('.part') or f.lower() in SKIP_NAMES:
                    continue
                src = os.path.join(d, f)
                dst = os.path.join(base, os.path.relpath(src, root))
                keep.add(os.path.normcase(dst))
                scanned += 1
                if scanned % 500 == 0:
                    STATE['done'] = scanned
                try:
                    st = os.stat(src)
                except OSError:
                    continue
                reason = 'new'
                try:
                    ds = os.stat(dst)
                    # 大きさと更新日時が同じなら同じもの（FAT などは 2 秒単位なので少し余裕を見る）
                    if ds.st_size == st.st_size and abs(ds.st_mtime - st.st_mtime) < 2.5:
                        continue
                    reason = 'changed'
                except OSError:
                    pass
                copy.append({'src': src, 'dst': dst, 'size': st.st_size, 'reason': reason})
        if mirror and os.path.isdir(base):
            for d, _, files in os.walk(base):
                for f in files:
                    p = os.path.join(d, f)
                    if os.path.normcase(p) not in keep and not f.endswith('.part'):
                        remove.append((p, os.path.join(name, os.path.relpath(p, base))))
    return {'copy': copy, 'remove': remove, 'bytes': sum(c['size'] for c in copy),
            'new': sum(1 for c in copy if c['reason'] == 'new'), 'changed': sum(1 for c in copy if c['reason'] == 'changed')}


def copy_file(src, dst):
    """書きかけ（.part）に書いてから名前を変える。やめたら .part を消す。更新日時もそろえる"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + '.part'
    try:
        with open(src, 'rb') as fi, open(tmp, 'wb') as fo:
            while True:
                if STATE['cancel']:
                    raise Cancelled()
                b = fi.read(CHUNK)
                if not b:
                    break
                fo.write(b)
                STATE['bytes_done'] += len(b)
        shutil.copystat(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _low_priority():
    try:
        k = ctypes.windll.kernel32
        k.SetThreadPriority(k.GetCurrentThread(), 0x00010000)   # THREAD_MODE_BACKGROUND_BEGIN（CPU・ディスクとも控えめに）
    except (OSError, AttributeError):
        pass


def _fmt(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f'{n:.0f} {u}' if u == 'B' else f'{n:.1f} {u}'
        n /= 1024
    return f'{n:.1f} TB'


def start(lib, roots, dest, exclude_dirs, mirror, data_dir, auto=False, on_done=None):
    """裏で始める。もう動いていれば False"""
    with _lock:
        if STATE['running']:
            return False
        check_dest(dest, roots, data_dir)
        STATE.update(running=True, phase='plan', done=0, total=0, bytes_done=0, bytes_total=0, current='',
                     errors=[], error='', cancel=False, result=None, auto=auto)
    threading.Thread(target=_run, args=(lib, list(roots), dest, list(exclude_dirs), mirror, on_done),
                     daemon=True, name='backup').start()
    return True


def _run(lib, roots, dest, exclude_dirs, mirror, on_done):
    _low_priority()
    removed = 0
    try:
        p = plan(roots, dest, exclude_dirs, mirror)
        free = shutil.disk_usage(dest).free
        if p['bytes'] > free - 64 * 1024 * 1024:
            raise ValueError(f'コピー先の空きが足りません（コピーするのは {_fmt(p["bytes"])}、空きは {_fmt(free)}）')
        STATE.update(phase='copy', done=0, total=len(p['copy']), bytes_total=p['bytes'])
        for c in p['copy']:
            STATE['current'] = c['src']
            try:
                copy_file(c['src'], c['dst'])
            except Cancelled:
                raise
            except OSError as e:
                STATE['errors'].append(f'{os.path.basename(c["src"])}: {e}')
            STATE['done'] += 1
        if p['remove']:   # 元で消したもの：すぐは消さず「_消したもの\日付」へ
            STATE.update(phase='remove', done=0, total=len(p['remove']))
            day = time.strftime('%Y-%m-%d')
            for path, rel in p['remove']:
                if STATE['cancel']:
                    raise Cancelled()
                to = os.path.join(dest, TRASH_DIR, day, rel)
                try:
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                    if os.path.exists(to):
                        b, e = os.path.splitext(to)
                        to = f'{b} ({int(time.time())}){e}'
                    os.replace(path, to)
                    removed += 1
                except OSError as e:
                    STATE['errors'].append(f'{os.path.basename(path)}: {e}')
                STATE['done'] += 1
        # ★・お気に入り・ラベル・アルバムなど、Kasane のデータ
        STATE.update(phase='data', current='Kasane のデータ（★・アルバムなど）')
        dd = os.path.join(dest, DATA_DIR)
        os.makedirs(dd, exist_ok=True)
        tmp = os.path.join(dd, 'library.db.part')
        out = sqlite3.connect(tmp)
        try:
            with lib.lock:
                lib.conn.backup(out)
        finally:
            out.close()
        os.replace(tmp, os.path.join(dd, 'library.db'))
        ex = [_norm(e) for e in exclude_dirs]
        done = [(n, r) for n, r in zip(root_names(roots), roots) if not any(_norm(r).startswith(e) for e in ex)]
        with open(os.path.join(dd, 'もとの場所.txt'), 'w', encoding='utf-8') as f:
            f.write('このバックアップの中のフォルダと、もとの場所（戻すときは、もとの場所へコピーしてから Kasane で読み込みます）\n\n')
            for name, r in done:
                f.write(f'{name}\t{r}\n')
        with open(os.path.join(dd, 'backup.json'), 'w', encoding='utf-8') as f:
            json.dump({'at': time.time(), 'roots': dict(done)}, f, ensure_ascii=False, indent=1)
        res = {'at': time.time(), 'dest': dest, 'copied': len(p['copy']) - len(STATE['errors']), 'new': p['new'],
               'changed': p['changed'], 'removed': removed, 'bytes': p['bytes'], 'errors': len(STATE['errors']), 'auto': STATE['auto']}
        STATE['result'] = res
        c = {**DEFAULT, **(lib.get_setting('backup') or {})}
        c['last'] = res
        lib.set_setting('backup', c)
    except Cancelled:
        STATE['error'] = 'やめました（ここまでにコピーしたものは残っています。次は続きからコピーします）'
    except Exception as e:
        STATE['error'] = str(e)
    finally:
        STATE.update(running=False, phase='', current='', cancel=False)
        if on_done:
            try:
                on_done()
            except Exception:
                pass
