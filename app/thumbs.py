"""サムネイルを作って data\\thumbs に溜めておく（一覧を速く出すため）。
写真は Pillow で（向きも直す）、動画・HEIC などは Windows のしくみで作る。読み込んだあと、裏で先に作っておく。"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

SIZE = 400        # 一覧のサムネイル（長いほう）
PREVIEW = 2560    # 画面でそのまま出せない写真（HEIC・TIFF）を大きく見るとき
_pool = ThreadPoolExecutor(4, thread_name_prefix='thumb')   # 画面から頼まれた分
_busy = {'last': 0.0}
_bg = {'running': False, 'done': 0, 'total': 0}


def path_for(root, m, kind='t'):
    sub = f"{m['id'] % 256:02x}"
    rot = int(m.get('rotate') or 0) % 360
    return os.path.join(root, sub, f"{m['id']}_{int(m['mtime'] or 0)}_{kind}{rot or ''}.jpg")   # 回したら別のファイル


def _render(m, size):
    im = _render_raw(m, size)
    rot = int(m.get('rotate') or 0) % 360
    if im is not None and rot:
        from PIL import Image
        im = im.transpose({90: Image.ROTATE_270, 180: Image.ROTATE_180, 270: Image.ROTATE_90}[rot])   # 時計回り
    return im


def render(m, size):
    """書き出し用：向きを直して回した、長いほうが size の絵（size=0 なら元の大きさ。Pillow で読めないものは Windows で）"""
    return _render(m, size or 100000)


def _render_raw(m, size):
    from PIL import Image, ImageOps
    ext = '.' + (m.get('ext') or '')
    im = None
    if m['kind'] == 'photo' and ext not in ('.heic', '.heif', '.avif'):
        try:
            with Image.open(m['path']) as src:
                if src.format == 'JPEG' and size <= PREVIEW:
                    src.draft('RGB', (size, size))   # JPEG は小さく読む（とても速い）
                im = ImageOps.exif_transpose(src)
                im.thumbnail((size, size), Image.LANCZOS if size <= SIZE else Image.BICUBIC)
                if im.mode in ('RGBA', 'LA', 'P'):
                    im = im.convert('RGBA')
                    bg = Image.new('RGB', im.size, (32, 34, 40))
                    bg.paste(im, mask=im.split()[-1])
                    im = bg
                else:
                    im = im.convert('RGB')
        except Exception:
            im = None
    if im is None:
        import winshell
        im = winshell.thumbnail(m['path'], min(size, 4096))
        if im is not None and max(im.size) > size:
            im.thumbnail((size, size))
    return im


def make(root, m, kind='t'):
    """作って場所を返す（作れなければ None）。もうあればそのまま"""
    p = path_for(root, m, kind)
    if os.path.isfile(p):
        return p
    im = _render(m, SIZE if kind == 't' else PREVIEW)
    if im is None:
        return None
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    im.save(tmp, 'JPEG', quality=82 if kind == 't' else 90)
    os.replace(tmp, p)
    return p


def jpeg(m, kind='t'):
    """ファイルに残さずに作る（隠すフォルダの中のもの）。JPEG のバイト列（作れなければ None）"""
    import io
    _busy['last'] = time.time()

    def run():
        im = _render(m, SIZE if kind == 't' else PREVIEW)
        if im is None:
            return None
        b = io.BytesIO()
        im.save(b, 'JPEG', quality=82 if kind == 't' else 90)
        return b.getvalue()
    return _pool.submit(run).result(timeout=60)


def image(m):
    """ファイルに残さずに一覧の大きさの絵を作る（似た写真の指紋用）"""
    return _pool.submit(_render, m, SIZE).result(timeout=60)


def purge(root, ids):
    """この写真・動画のサムネイルを消す（隠すフォルダに入れたとき）"""
    n = 0
    for i in ids:
        d = os.path.join(root, f'{i % 256:02x}')
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if fn.startswith(f'{i}_'):
                try:
                    os.remove(os.path.join(d, fn))
                    n += 1
                except OSError:
                    pass
    return n


def get(root, m, kind='t'):
    """画面から：別の糸で作って待つ（Windows のしくみは糸ごとに準備が要るので、決まった糸で）"""
    _busy['last'] = time.time()
    p = path_for(root, m, kind)
    if os.path.isfile(p):
        return p
    return _pool.submit(make, root, m, kind).result(timeout=60)


def background(root, items):
    """読み込んだあと、まだないサムネイルを裏で作る。画面が頼んでいるあいだは少し待つ"""
    if _bg['running']:
        return
    todo = [m for m in items if not os.path.isfile(path_for(root, m))]
    if not todo:
        return
    _bg.update(running=True, done=0, total=len(todo))

    def run():
        try:
            for m in todo:
                while time.time() - _busy['last'] < 1.5:
                    time.sleep(0.3)
                try:
                    make(root, m)
                except Exception as e:
                    print('サムネイルを作れませんでした:', m.get('path'), e)
                _bg['done'] += 1
        finally:
            _bg['running'] = False
    threading.Thread(target=run, daemon=True, name='thumb-bg').start()


def status():
    return dict(_bg)


def clean(root, live_ids):
    """消えた写真・動画のサムネイルを片付ける"""
    n = 0
    if not os.path.isdir(root):
        return 0
    for sub in os.listdir(root):
        d = os.path.join(root, sub)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            try:
                mid = int(fn.split('_', 1)[0])
            except ValueError:
                continue
            if mid not in live_ids:
                try:
                    os.remove(os.path.join(d, fn))
                    n += 1
                except OSError:
                    pass
    return n
