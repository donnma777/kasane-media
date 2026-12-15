"""スマホ・SD カードから取り込む：写真・動画を「撮った日のフォルダ」（2025\\2025-03 など）へコピーする。
スマホの中は変えない（コピーするだけ）。一度取り込んだもの（場所と大きさで覚える）と、ライブラリにもうあるもの（名前と大きさ）は飛ばす。
名前が違っても、ライブラリに同じ大きさのものがあれば中身を比べて、同じなら飛ばす（「重複を探す」と同じ比べ方）。
動画だけ別の場所に入れることもできる（video_dest）。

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
STATE = {'running': False, 'phase': '', 'done': 0, 'total': 0, 'copied': 0, 'skipped': 0, 'same': 0, 'errors': [], 'error': '',
         'cancel': False, 'plan': None, 'dest': '', 'finished': 0}
_lock = threading.Lock()
_plan = {'source': None, 'items': []}
DROP = {'paths': [], 'at': 0.0}   # エクスプローラーから窓に落としたもの（取り込み元「落としたファイル」）
EXTS = media.PHOTO_EXTS | media.VIDEO_EXTS


def _test_dir():
    return os.environ.get('KASANE_TEST_DEVICE') or ''


def _volume_serial(root):
    serial = ctypes.c_ulong(0)
    ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, ctypes.byref(serial), None, None, None, 0)
    return f'{serial.value:08X}'


def set_drop(paths):
    """窓に落とされたファイル・フォルダ（写真・動画とフォルダだけ）。取り込めるものがあれば True"""
    keep = []
    for p in paths:
        p = os.path.abspath(p)
        if os.path.isdir(p) or (os.path.isfile(p) and os.path.splitext(p)[1].lower() in EXTS):
            keep.append(p)
    DROP.update(paths=keep, at=time.time())
    return bool(keep)


def _drop_source():
    if not DROP['paths']:
        return []
    ps = DROP['paths']
    label = f'落としたもの：{os.path.basename(ps[0].rstrip(chr(92))) or ps[0]}' + (f' ほか {len(ps) - 1} 個' if len(ps) > 1 else '')
    return [{'id': 'DROP', 'label': label, 'kind': 'paths', 'paths': list(ps),
             'dirs': [p for p in ps if os.path.isdir(p)]}]


def sources():
    """取り込める場所：落としたファイル・スマホ（USB）と、DCIM のあるドライブ（SD カード・カメラ）"""
    t = _test_dir()
    if t:
        return {'list': _drop_source() + [{'id': 'TEST', 'label': '確かめ用のスマホ', 'kind': 'folder', 'root': t}], 'waiting': []}
    out = _drop_source()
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
    if src['kind'] == 'paths':   # 落としたもの：ファイルはそのまま、フォルダは中を全部（場所で覚える）
        def one(p):
            try:
                out.append({'rel': p, 'name': os.path.basename(p), 'size': os.path.getsize(p), 'path': p})
            except OSError:
                pass
        for top in src['paths']:
            if os.path.isfile(top):
                one(top)
                continue
            for root, dirs, files in os.walk(top):
                dirs[:] = [d for d in dirs if not d.startswith('.') and d.lower() not in media.SKIP_DIRS]
                for fn in files:
                    if os.path.splitext(fn)[1].lower() in EXTS:
                        one(os.path.join(root, fn))
        return out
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
        STATE.update(running=True, phase='中を見ています', done=0, total=0, copied=0, skipped=0, errors=[], error='', cancel=False, plan=None)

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


def planned_source():
    """いま調べてある取り込み元（id・label）"""
    s = _plan['source']
    return {'id': s['id'], 'label': s['label']} if s else None


class SameIndex:
    """ライブラリの中身と比べる（大きさが同じものだけ。先頭と末尾で見当をつけて、全部を読んで確かめる）"""
    def __init__(self, lib):
        import dups
        self.lib, self.dups = lib, dups
        self.by_size = {}
        for m in lib.all():
            if m['size']:
                self.by_size.setdefault(m['size'], []).append(m)

    def find(self, path, size):
        cands = self.by_size.get(size) or []
        if not cands:
            return None
        q = self.dups._quick(path, size)
        full = None
        for m in cands:
            try:
                if self.dups._quick(m['path'], size) != q:
                    continue
                key = f"{m['size']}:{int(m.get('mtime') or 0)}"
                h = m.get('hash') if m.get('hash_key') == key else None
                if not h:
                    h = self.dups._full(m['path'])
                    if m.get('id'):
                        self.lib.set_hash(m['id'], key, h)
                        m['hash'], m['hash_key'] = h, key
                full = full or self.dups._full(path)
                if h == full:
                    return m
            except OSError:
                continue
        return None

    def add(self, path, size):
        """今回取り込んだもの（同じ写真が 2 回入っていても 1 つだけに）"""
        self.by_size.setdefault(size, []).append({'path': path, 'size': size, 'mtime': os.path.getmtime(path)})


def start(lib, dest, pattern='month', on_done=None, video_dest=''):
    """調べた分をコピーする（裏で）。video_dest があれば動画はそちらへ"""
    with _lock:
        if STATE['running'] or not _plan['source']:
            return False
        items, src = list(_plan['items']), _plan['source']
        STATE.update(running=True, phase='取り込んでいます', done=0, total=len(items), copied=0, skipped=0, same=0, errors=[], error='', cancel=False, dest=dest)
    fmt = PATTERNS.get(pattern, PATTERNS['month'])

    def run():
        try:
            same = SameIndex(lib)
        except Exception as e:
            print('中身を比べる準備ができませんでした:', e, flush=True)
            same = None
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
                    size = os.path.getsize(tmp)
                    hit = same.find(tmp, size) if same else None
                    if hit:   # 名前が違っても、中身が同じものがもうある
                        os.remove(tmp)
                        STATE['same'] += 1
                        lib.mark_imported(_key(src, it), hit['path'])
                        STATE['done'] += 1
                        continue
                    meta = media.read_meta(tmp, os.stat(tmp))
                    ts = meta['taken']
                    d = datetime.fromtimestamp(ts)
                    is_video = os.path.splitext(it['name'])[1].lower() in media.VIDEO_EXTS
                    base = video_dest if is_video and video_dest else dest
                    folder = os.path.join(base, *(d.strftime(f) for f in fmt))
                    os.makedirs(folder, exist_ok=True)
                    final = os.path.join(folder, it['name'])
                    if os.path.exists(final) and os.path.getsize(final) == it['size']:
                        os.remove(tmp)   # もう同じものがある
                        STATE['skipped'] += 1
                    else:
                        final = _unique(final)
                        if os.path.splitdrive(final)[0].lower() == os.path.splitdrive(tmp)[0].lower():
                            os.replace(tmp, final)
                        else:   # 動画の場所が別のドライブ
                            shutil.move(tmp, final)
                        if src['kind'] == 'wpd' or meta['taken_src'] == 'name':
                            os.utime(final, (ts, ts))   # ファイルの日付も撮った日に（スマホから読むと「今」になるため）
                        STATE['copied'] += 1
                        if same:
                            same.add(final, size)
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
