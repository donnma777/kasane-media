"""写真・動画を探して読み込む：撮った日・大きさ・長さ・カメラ・位置。
写真は先に写真の情報（Exif）を読み、なければ Windows の情報、それもなければファイルの日付を使う。"""
import os
import re
import threading
import time
from datetime import datetime

PHOTO_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic', '.heif', '.avif', '.tif', '.tiff', '.jfif'}
VIDEO_EXTS = {'.mp4', '.m4v', '.mov', '.webm', '.mkv', '.avi', '.wmv', '.3gp', '.mts', '.m2ts', '.mpg', '.mpeg'}
# ブラウザ（画面）でそのまま出せない写真：大きく見るときは JPEG に直して出す
NEEDS_PREVIEW = {'.heic', '.heif', '.tif', '.tiff'}
# 画面でそのまま流せる動画（ほかは「ほかのアプリで開く」）
PLAYABLE = {'.mp4', '.m4v', '.mov', '.webm'}
SKIP_DIRS = {'$recycle.bin', 'system volume information', '.thumbnails', '@eadir', '.trashed', '.git', 'node_modules'}

STATE = {'running': False, 'phase': '', 'found': 0, 'done': 0, 'total': 0, 'added': 0, 'removed': 0, 'at': 0, 'error': ''}
_lock = threading.Lock()


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    return 'photo' if ext in PHOTO_EXTS else 'video' if ext in VIDEO_EXTS else None


def walk(folders, skip=()):
    skip = {os.path.normcase(os.path.abspath(s)) for s in skip}
    for top in folders:
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith('.')
                       and os.path.normcase(os.path.join(root, d)) not in skip]
            for fn in files:
                if kind_of(fn):
                    yield os.path.join(root, fn)


def _exif_time(s):
    try:
        s = str(s).strip().replace('\x00', '')
        return time.mktime(datetime.strptime(s[:19], '%Y:%m:%d %H:%M:%S').timetuple())
    except (ValueError, OverflowError):
        return None


def _gps(gps):
    def deg(v, ref):
        try:
            d, m, s = (float(x) for x in v)
            r = d + m / 60 + s / 3600
            return -r if ref in ('S', 'W') else r
        except (TypeError, ValueError, ZeroDivisionError):
            return None
    if not gps:
        return None, None
    lat, lon = deg(gps.get(2), gps.get(1)), deg(gps.get(4), gps.get(3))
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None, None
    return lat, lon


def read_photo(path):
    """Pillow で読めるもの（JPEG・PNG・WebP など）。中身は全部読まない（速い）"""
    from PIL import Image
    out = {}
    with Image.open(path) as im:
        w, h = im.size
        ex = im.getexif()
        if ex:
            if ex.get(274) in (5, 6, 7, 8):   # 横向きに撮った写真
                w, h = h, w
            sub = ex.get_ifd(0x8769)
            t = _exif_time(sub.get(36867) or sub.get(36868) or ex.get(306) or '')
            if t:
                out['taken'], out['taken_src'] = t, 'exif'
            if ex.get(272):
                out['camera'] = str(ex.get(272)).strip().replace('\x00', '')
            lat, lon = _gps(ex.get_ifd(0x8825))
            if lat is not None:
                out['lat'], out['lon'] = lat, lon
        out['width'], out['height'] = w, h
    return out


_NAME_DATE = re.compile(r'(?<!\d)(20\d{2}|19\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?:[-_ T]?([01]\d|2[0-3])[-_.]?([0-5]\d)[-_.]?([0-5]\d))?')


def date_from_name(name):
    """ファイル名の日付（なければ None）"""
    m = _NAME_DATE.search(name)
    if not m:
        return None
    try:
        return datetime(*(int(x) for x in m.groups(default='0'))).timestamp()
    except (ValueError, OSError):
        return None


def read_meta(path, st):
    kind = kind_of(path)
    ext = os.path.splitext(path)[1].lower()
    meta = {}
    if kind == 'photo' and ext not in ('.heic', '.heif', '.avif'):
        try:
            meta = read_photo(path)
        except Exception:
            meta = {}
    if kind == 'video' or not meta.get('width') or not meta.get('taken'):
        try:
            import winshell
            p = winshell.props(path)
        except Exception:
            p = {}
        for k in ('width', 'height', 'duration', 'camera'):
            if p.get(k) and not meta.get(k):
                meta[k] = p[k]
        if p.get('taken') and not meta.get('taken'):
            meta['taken'], meta['taken_src'] = p['taken'], 'shell'
    if not meta.get('taken'):
        nd = date_from_name(os.path.basename(path))   # VID_20250720_101500.mp4・Screenshot_20250101-… など
        if nd:
            meta['taken'], meta['taken_src'] = nd, 'name'
        else:
            meta['taken'], meta['taken_src'] = st.st_mtime, 'file'
    return {
        'path': path, 'folder': os.path.dirname(path), 'name': os.path.basename(path), 'ext': ext.lstrip('.'), 'kind': kind,
        'size': st.st_size, 'mtime': st.st_mtime, 'taken': meta['taken'], 'taken_src': meta.get('taken_src', 'file'),
        'width': meta.get('width') or 0, 'height': meta.get('height') or 0, 'duration': meta.get('duration') or 0,
        'camera': meta.get('camera') or '', 'lat': meta.get('lat'), 'lon': meta.get('lon'),
    }


def scan(lib, skip=(), on_done=None):
    """読み込むフォルダを見て、増えた・変わった・なくなったものをライブラリに入れる（裏で動く）"""
    with _lock:
        if STATE['running']:
            return False
        STATE.update(running=True, phase='探しています', found=0, done=0, total=0, added=0, removed=0, at=time.time(), error='')

    def run():
        try:
            folders = lib.folders()
            known = lib.known()
            seen, todo = set(), []
            for p in walk(folders, skip):
                seen.add(p)
                STATE['found'] = len(seen)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                k = known.get(p)
                if not k or k[1] != st.st_size or abs((k[2] or 0) - st.st_mtime) > 1:
                    todo.append((p, st))
            # なくなったもの（読み込むフォルダを外したときも）。
            # ただし読み込むフォルダそのものが見つからないとき（外付けをつないでいない・別の PC に移した）は消さない
            # （★・ラベル・アルバムを残す。つなげば戻る。場所が変わったなら「場所を付け替える」）
            offline = [os.path.normcase(os.path.join(f, '')) for f in folders if not os.path.isdir(f)]
            STATE['offline'] = [f for f in folders if not os.path.isdir(f)]
            away = [p for p in known if p not in seen and any(os.path.normcase(p).startswith(o) for o in offline)]
            lib.set_missing(away)   # 一覧には出さない（つなげば戻る）
            gone = [p for p in known if p not in seen and not any(os.path.normcase(p).startswith(o) for o in offline)]
            if gone:
                lib.remove_paths(gone)
            STATE.update(phase='読み込んでいます', total=len(todo), removed=len(gone))
            batch = []
            for i, (p, st) in enumerate(todo):
                try:
                    batch.append(read_meta(p, st))
                except Exception as e:
                    print('読めませんでした:', p, e)
                STATE['done'] = i + 1
                if len(batch) >= 200:
                    lib.upsert(batch)
                    STATE['added'] += len(batch)
                    batch = []
            lib.upsert(batch)
            STATE['added'] += len(batch)
        except Exception as e:
            import traceback
            traceback.print_exc()
            STATE['error'] = str(e)
        finally:
            STATE.update(running=False, phase='', at=time.time())
            if on_done:
                on_done()
    threading.Thread(target=run, daemon=True).start()
    return True
