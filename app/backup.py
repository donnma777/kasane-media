"""バックアップ：読み込んでいるフォルダの写真・動画を、別のフォルダ（外付け HDD・USB メモリ・NAS など）へフォルダの形のままコピーする。
2 回目からは増えた・変わったものだけ。★・アルバムなど Kasane のデータも「_Kasane のデータ」（写真のコピー先）に入れる。

- コピー先は写真・動画・その他（写真・動画以外のファイルと、足したほかのフォルダ）で分けられる。空なら写真と同じところ。
- 元で消したファイル（removed）：keep＝先に残す・trash＝「_消したもの\\日付」へ移す・delete＝先からも消す。
  先にあって、元の同じ場所にもうないものだけを片付ける（入れ方を変えただけでは消さない）。
  自動のときは、一度にたくさん（20 件より多く、かつ先の 3 割より多く）片付けることになったら、そのフォルダは片付けない
  （ドライブがつながっていない・中が空に見えるなどで、まとめて消してしまわないように）。
- 隠すフォルダは、選んだときだけ入れる（コピー先では隠れずに見えるため）。
- 裏のスレッドで、優先度を下げて動かす。途中でやめられる（書きかけは .part のまま残さない）。"""
import ctypes
import json
import os
import shutil
import sqlite3
import threading
import time

import media

DATA_DIR = '_Kasane のデータ'
TRASH_DIR = '_消したもの'
SKIP_NAMES = {'thumbs.db', 'desktop.ini', '.ds_store'}
CHUNK = 4 * 1024 * 1024
DEFAULT = {'dest': '', 'dest_video': '', 'dest_other': '', 'removed': 'keep', 'priv': False, 'when': 'off', 'at': '03:00', 'last': None,
           'skip': [], 'extra': [], 'others': True}
PHOTO_EXTS = media.PHOTO_EXTS | {'.dng', '.cr2', '.cr3', '.nef', '.arw', '.orf', '.rw2', '.raf', '.srw', '.pef', '.aae', '.xmp'}
VIDEO_EXTS = media.VIDEO_EXTS | {'.lrv', '.thm'}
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


def check_dests(dests):
    """写真・動画・その他のコピー先は、同じか、重ならない場所に（中に入れ子だと片付けで取り違えるため）"""
    ds = sorted({_norm(d) for d in dests if d})
    for a in ds:
        for b in ds:
            if a != b and b.startswith(a):
                raise ValueError('コピー先どうしを、片方の中にしないでください（同じフォルダか、別々のフォルダに）')


def category(path, extra):
    """photo・video・other（足したほかのフォルダは、中身に関係なく other）"""
    if extra:
        return 'other'
    e = os.path.splitext(path)[1].lower()
    return 'photo' if e in PHOTO_EXTS else 'video' if e in VIDEO_EXTS else 'other'


GUARD_MIN, GUARD_RATE = 20, 0.3


def mode_of(removed):
    """keep・trash・delete（前の mirror の True／False も受ける）"""
    if removed is True:
        return 'trash'
    return removed if removed in ('keep', 'trash', 'delete') else 'keep'


def plan(jobs, dests, exclude_dirs, removed='keep', others=True, guard=False):
    """コピーするもの・先から片付けるもの。jobs は (元のフォルダ, コピー先での名前, ほかのフォルダか)、
    dests は {'photo','video','other'} → コピー先（空は埋めてから渡す）"""
    ex = [_norm(p) for p in exclude_dirs]
    copy, remove = [], []
    scanned = 0
    for root, name, extra in jobs:
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            STATE['errors'].append(f'{root}: 見つかりません（つないでいないドライブ？）。このフォルダは飛ばしました')
            continue
        if any(_norm(root).startswith(e) for e in ex):
            continue
        for d, dirs, files in os.walk(root):
            if STATE['cancel']:
                raise Cancelled()
            dirs[:] = [x for x in dirs if not any(_norm(os.path.join(d, x)).startswith(e) for e in ex)]
            for f in files:
                if f.endswith('.part') or f.lower() in SKIP_NAMES:
                    continue
                src = os.path.join(d, f)
                cat = category(f, extra)
                if cat == 'other' and not extra and not others:
                    continue
                dst = os.path.join(dests[cat], name, os.path.relpath(src, root))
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
        if mode_of(removed) == 'keep':
            continue
        rm, total = [], 0
        for dest in sorted(set(dests.values())):
            base = os.path.join(dest, name)
            if not os.path.isdir(base):
                continue
            for d, _, files in os.walk(base):
                if STATE['cancel']:
                    raise Cancelled()
                for f in files:
                    p = os.path.join(d, f)
                    rel = os.path.relpath(p, base)
                    total += 1
                    if not f.endswith('.part') and not os.path.exists(os.path.join(root, rel)):
                        rm.append((p, dest, os.path.join(name, rel)))
        if guard and len(rm) > GUARD_MIN and len(rm) > total * GUARD_RATE:
            STATE['errors'].append(f'{name}: 消すものが {len(rm)} 件と多いので、自動のときは片付けませんでした（「今すぐバックアップ」なら片付けます）')
            continue
        remove += rm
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


def start(lib, jobs, dests, exclude_dirs, removed, data_dir, others=True, auto=False, on_done=None):
    """裏で始める。もう動いていれば False"""
    with _lock:
        if STATE['running']:
            return False
        roots = [j[0] for j in jobs]
        for d in set(dests.values()):
            check_dest(d, roots, data_dir)
        check_dests(dests.values())
        STATE.update(running=True, phase='plan', done=0, total=0, bytes_done=0, bytes_total=0, current='',
                     errors=[], error='', cancel=False, result=None, auto=auto)
    threading.Thread(target=_run, args=(lib, list(jobs), dict(dests), list(exclude_dirs), mode_of(removed), others, on_done),
                     daemon=True, name='backup').start()
    return True


def _prune(base, start):
    """消したあとで空になったフォルダを、base の手前まで消す"""
    d, b = os.path.dirname(start), _norm(base)
    while _norm(d) != b and _norm(d).startswith(b):
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)


def _run(lib, jobs, dests, exclude_dirs, removed_mode, others, on_done):
    _low_priority()
    removed = 0
    dest = dests['photo']
    try:
        p = plan(jobs, dests, exclude_dirs, removed_mode, others, guard=STATE['auto'])
        # 空き：同じドライブのコピー先はまとめて見る
        need, where = {}, {}
        for c in p['copy']:
            d = next(v for v in set(dests.values()) if os.path.normcase(c['dst']).startswith(_norm(v)))
            dev = os.stat(d).st_dev
            need[dev] = need.get(dev, 0) + c['size']
            where[dev] = d
        for dev, n in need.items():
            free = shutil.disk_usage(where[dev]).free
            if n > free - 64 * 1024 * 1024:
                raise ValueError(f'コピー先（{where[dev]}）の空きが足りません（コピーするのは {_fmt(n)}、空きは {_fmt(free)}）')
        STATE.update(phase='copy', done=0, total=len(p['copy']), bytes_total=p['bytes'])
        e0 = len(STATE['errors'])
        for c in p['copy']:
            STATE['current'] = c['src']
            try:
                copy_file(c['src'], c['dst'])
            except Cancelled:
                raise
            except OSError as e:
                STATE['errors'].append(f'{os.path.basename(c["src"])}: {e}')
            STATE['done'] += 1
        copy_err = len(STATE['errors']) - e0
        if p['remove']:   # 元で消したもの：「_消したもの\日付」へ移す（trash）か、消す（delete）
            STATE.update(phase='remove', done=0, total=len(p['remove']))
            day = time.strftime('%Y-%m-%d')
            for path, base, rel in p['remove']:
                if STATE['cancel']:
                    raise Cancelled()
                top = os.path.join(base, rel.split(os.sep)[0])
                if removed_mode == 'delete':
                    try:
                        os.remove(path)
                        removed += 1
                        _prune(top, path)
                    except OSError as e:
                        STATE['errors'].append(f'{os.path.basename(path)}: {e}')
                    STATE['done'] += 1
                    continue
                to = os.path.join(base, TRASH_DIR, day, rel)
                try:
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                    if os.path.exists(to):
                        b, e = os.path.splitext(to)
                        to = f'{b} ({int(time.time())}){e}'
                    os.replace(path, to)
                    removed += 1
                    _prune(top, path)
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
        done = [(n, r, x) for r, n, x in jobs if not any(_norm(r).startswith(e) for e in ex)]
        with open(os.path.join(dd, 'もとの場所.txt'), 'w', encoding='utf-8') as f:
            f.write('このバックアップの中のフォルダと、もとの場所（戻すときは、もとの場所へコピーしてから Kasane で読み込みます）\n\n')
            for name, r, x in done:
                f.write(f'{name}\t{r}{"（ほかのフォルダ）" if x else ""}\n')
            f.write('\nコピー先\n')
            for k, lbl in (('photo', '写真'), ('video', '動画'), ('other', 'その他')):
                f.write(f'{lbl}\t{dests[k]}\n')
        with open(os.path.join(dd, 'backup.json'), 'w', encoding='utf-8') as f:
            json.dump({'at': time.time(), 'roots': {n: r for n, r, _ in done}, 'extra': [n for n, _, x in done if x], 'dests': dests},
                      f, ensure_ascii=False, indent=1)
        res = {'at': time.time(), 'dest': dest, 'copied': len(p['copy']) - copy_err, 'new': p['new'],
               'changed': p['changed'], 'removed': removed, 'removed_mode': removed_mode, 'bytes': p['bytes'], 'errors': len(STATE['errors']), 'auto': STATE['auto']}
        STATE['result'] = res
        c = dict(lib.get_setting('backup') or {})   # 前回の結果だけ書き足す（ほかの設定はそのまま）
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
