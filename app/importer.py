"""スマホ・SD カードから取り込む：写真・動画を「撮った日のフォルダ」（2025\\2025-03 など）へコピーする。
スマホの中は変えない（コピーするだけ）。一度取り込んだもの（場所と大きさで覚える）と、ライブラリにもうあるもの（名前と大きさ）は飛ばす。

確かめるとき：環境変数 KASANE_TEST_DEVICE にフォルダを入れると、そのフォルダだけを「確かめ用のスマホ」として出し、
本物のスマホ・ドライブは探さない（テストで本物の機械に触らないように）。"""
import ctypes
import hashlib
import os
import shutil
import string
import threading
import time
from datetime import datetime

import media

PATTERNS = {'month': ('%Y', '%Y-%m'), 'day': ('%Y', '%Y-%m-%d'), 'flat': ('%Y-%m',)}
STATE = {'running': False, 'phase': '', 'done': 0, 'total': 0, 'copied': 0, 'skipped': 0, 'errors': [], 'error': '',
         'cancel': False, 'plan': None, 'dest': '', 'finished': 0}
_lock = threading.Lock()
_plan = {'source': None, 'items': []}
EXTS = media.PHOTO_EXTS | media.VIDEO_EXTS


def _test_dir():
    return os.environ.get('KASANE_TEST_DEVICE') or ''


def _volume_serial(root):
    serial = ctypes.c_ulong(0)
    ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, ctypes.byref(serial), None, None, None, 0)
    return f'{serial.value:08X}'


def sources():
    """取り込める場所：スマホ（USB）と、DCIM のあるドライブ（SD カード・カメラ）"""
    t = _test_dir()
    if t:
        return {'list': [{'id': 'TEST', 'label': '確かめ用のスマホ', 'kind': 'folder', 'root': t}], 'waiting': []}
    out = []
    import wpd
    devs, waiting = wpd.devices()
    out += devs
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << i):
            continue
        root = f'{letter}:\\'
        if ctypes.windll.kernel32.GetDriveTypeW(root) != 2:   # DRIVE_REMOVABLE だけ
            continue
        dcim = os.path.join(root, 'DCIM')
        if os.path.isdir(dcim):
            out.append({'id': 'D' + _volume_serial(root), 'label': f'{letter}: のカメラの写真（DCIM）', 'kind': 'folder', 'root': dcim})
    return {'list': out, 'waiting': waiting}


def _find(sid):
    for s in sources()['list']:
        if s['id'] == sid:
            return s
    return None


def _list(src):
    if src['kind'] == 'wpd':
        import wpd
        return wpd.list_media(src, EXTS)
    out = []
    base = src['root']
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        for fn in files:
            if os.path.splitext(fn)[1].lower() in EXTS:
                p = os.path.join(root, fn)
                try:
                    out.append({'rel': os.path.relpath(p, base), 'name': fn, 'size': os.path.getsize(p), 'path': p})
                except OSError:
                    pass
    return out


def _key(src, it):
    return hashlib.sha1(f"{src['id']}|{it['rel'].lower()}|{it['size']}".encode()).hexdigest()


def scan(lib, sid):
    """取り込む前に調べる：新しいもの・取り込み済みの数（裏で）"""
    with _lock:
        if STATE['running']:
            return False
        STATE.update(running=True, phase='スマホの中を見ています', done=0, total=0, copied=0, skipped=0, errors=[], error='', cancel=False, plan=None)

    def run():
        try:
            src = _find(sid)
            if not src:
                raise OSError('見つかりません（つなぎ直してください）')
            items = _list(src)
            have = {(m['name'].lower(), m['size']) for m in lib.all()}
            new = [it for it in items if not lib.was_imported(_key(src, it)) and (it['name'].lower(), it['size']) not in have]
            _plan.update(source=src, items=new)
            nv = sum(1 for it in new if os.path.splitext(it['name'])[1].lower() in media.VIDEO_EXTS)
            STATE['plan'] = {'source': src['label'], 'all': len(items), 'new': len(new), 'videos': nv,
                             'bytes': sum(it['size'] for it in new), 'old': len(items) - len(new)}
        except Exception as e:
            STATE['error'] = str(e)
        finally:
            STATE.update(running=False, phase='')
    threading.Thread(target=run, daemon=True, name='import-scan').start()
    return True


def _unique(path):
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        n += 1
        path = f'{base} ({n}){ext}'
    return path


def start(lib, dest, pattern='month', on_done=None):
    """調べた分をコピーする（裏で）"""
    with _lock:
        if STATE['running'] or not _plan['source']:
            return False
        items, src = list(_plan['items']), _plan['source']
        STATE.update(running=True, phase='取り込んでいます', done=0, total=len(items), copied=0, skipped=0, errors=[], error='', cancel=False, dest=dest)
    fmt = PATTERNS.get(pattern, PATTERNS['month'])

    def run():
        tmpdir = os.path.join(dest, '.kasane-import')
        try:
            os.makedirs(tmpdir, exist_ok=True)
            for it in items:
                if STATE['cancel']:
                    break
                tmp = os.path.join(tmpdir, it['name'])
                try:
                    if src['kind'] == 'wpd':
                        import wpd
                        wpd.copy(src, it['oid'], tmp)
                    else:
                        shutil.copy2(it['path'], tmp)
                    meta = media.read_meta(tmp, os.stat(tmp))
                    ts = meta['taken']
                    d = datetime.fromtimestamp(ts)
                    folder = os.path.join(dest, *(d.strftime(f) for f in fmt))
                    os.makedirs(folder, exist_ok=True)
                    final = os.path.join(folder, it['name'])
                    if os.path.exists(final) and os.path.getsize(final) == it['size']:
                        os.remove(tmp)   # もう同じものがある
                        STATE['skipped'] += 1
                    else:
                        final = _unique(final)
                        os.replace(tmp, final)
                        if src['kind'] == 'wpd' or meta['taken_src'] == 'name':
                            os.utime(final, (ts, ts))   # ファイルの日付も撮った日に（スマホから読むと「今」になるため）
                        STATE['copied'] += 1
                    lib.mark_imported(_key(src, it), final)
                except Exception as e:
                    STATE['errors'].append(f"{it['name']}：{e}")
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                STATE['done'] += 1
        except Exception as e:
            STATE['error'] = str(e)
        finally:
            try:
                os.rmdir(tmpdir)
            except OSError:
                pass
            _plan.update(source=None, items=[])
            STATE.update(running=False, phase='', plan=None, finished=time.time())
            if on_done:
                on_done()
    threading.Thread(target=run, daemon=True, name='import').start()
    return True
