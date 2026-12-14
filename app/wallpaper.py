"""デスクトップの背景を、Kasane の写真で決めた間隔ごとに替える（Kasane を開いているあいだだけ）。
画面の大きさに合わせた JPEG を data\\wallpaper に作って、Windows の背景にする。オフにしたら、始める前の背景に戻す。
隠すフォルダ・非表示にしたもの・動画は使わない（選ぶのは server から渡される候補だけ）。

確かめ用：KASANE_WALLPAPER_FAKE=1 なら本物の背景は変えず、変えたことにしてログに出すだけ。"""
import ctypes
import os
import random
import threading
import time

SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF = 0x01 | 0x02   # ユーザーの設定に書く・ほかのアプリに知らせる
FAKE = bool(os.environ.get('KASANE_WALLPAPER_FAKE'))
EVERY = (5, 15, 30, 60, 180, 1440)   # 分
DEFAULT = {'on': False, 'every': 30, 'source': 'all', 'album': None, 'fit': 'fill', 'caps': False, 'saved': '', 'last': 0.0}
_fake = {'cur': 'C:\\Windows\\Web\\Wallpaper\\Windows\\img0.jpg'}


def current():
    """今の背景のファイル"""
    if FAKE:
        return _fake['cur']
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, len(buf), buf, 0)
    return buf.value


def apply(path):
    if FAKE:
        _fake['cur'] = path
        print('WALLPAPER_FAKE', path, flush=True)
        return True
    return bool(ctypes.windll.user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, path, SPIF))


def screen_size():
    """いちばん大きい画面の大きさ（拡大の設定にかかわらず本当の画素で）"""
    try:
        u = ctypes.windll.user32
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # この間だけ画素で数える
        try:
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        finally:
            if old:
                u.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
        if w >= 640 and h >= 480:
            return w, h
    except Exception:
        pass
    return 1920, 1080


def compose(im, size, fit):
    """fill：画面いっぱい（はみ出しは切る）。fit：全体を入れて、余白は同じ写真をぼかして埋める"""
    from PIL import Image, ImageFilter, ImageOps, ImageEnhance
    W, H = size
    if fit != 'fit':
        return ImageOps.fit(im, (W, H), Image.LANCZOS)
    bg = ImageOps.fit(im, (max(1, W // 8), max(1, H // 8)), Image.BILINEAR).filter(ImageFilter.GaussianBlur(6))
    bg = ImageEnhance.Brightness(bg.resize((W, H), Image.BICUBIC)).enhance(0.55)
    fg = im.copy()
    fg.thumbnail((W, H), Image.LANCZOS)
    if fg.width < W and fg.height < H:   # 小さい写真は画面に合わせて広げる
        r = min(W / fg.width, H / fg.height)
        fg = im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return bg


class Wallpaper:
    def __init__(self, data_dir, get_conf, set_conf, candidates, render):
        """candidates(conf)：使ってよい写真の一覧。render(m, size)：向きを直した Pillow の絵"""
        self.dir = os.path.join(data_dir, 'wallpaper')
        self.get_conf, self.set_conf, self.candidates, self.render = get_conf, set_conf, candidates, render
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None
        self.cur = None       # 今の背景にしている写真（{id, name}）
        self.error = ''
        self.bag = []         # まだ出していない写真（一巡するまで同じものを出さない）

    def conf(self):
        return {**DEFAULT, **(self.get_conf() or {})}

    def mine(self, path):
        return bool(path) and os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(self.dir)) + os.sep)

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, daemon=True, name='wallpaper')
            self.thread.start()
        self.wake.set()

    def status(self):
        c = self.conf()
        left = max(0, int(c['last'] + c['every'] * 60 - time.time())) if c['on'] and c['last'] else None
        return {**{k: c[k] for k in ('on', 'every', 'source', 'album', 'fit', 'caps')}, 'current': self.cur, 'next_in': left,
                'error': self.error, 'count': len(self.candidates(c)) if c['on'] else None}

    def set(self, body):
        with self.lock:
            c = self.conf()
            was = c['on']
            for k in ('every', 'source', 'album', 'fit', 'caps'):
                if k in body:
                    c[k] = body[k]
            c['every'] = int(c['every']) if int(c['every']) in EVERY else 30
            if c['source'] not in ('all', 'fav', 'rating', 'album'):
                c['source'] = 'all'
            if c['fit'] not in ('fill', 'fit'):
                c['fit'] = 'fill'
            c['caps'] = bool(c['caps'])
            changed_src = any(k in body for k in ('source', 'album', 'caps'))
            if changed_src:
                self.bag = []
            if 'on' in body:
                c['on'] = bool(body['on'])
            if c['on'] and not was:   # 始める：今の背景を覚えておく（Kasane が作ったものでなければ）
                cur = current()
                if not self.mine(cur):
                    c['saved'] = cur
                c['last'] = 0.0   # すぐ 1 枚目に
            if not c['on'] and was:   # やめる：元の背景に戻す
                if c['saved'] and os.path.isfile(c['saved']):
                    apply(c['saved'])
                elif not c['saved']:
                    apply('')   # 単色の背景だった
                self.cur = None
            if c['on'] and (body.get('now') or changed_src or 'fit' in body):
                c['last'] = 0.0
            self.set_conf(c)
        if c['on']:
            self.start()
        return self.status()

    def _loop(self):
        checked = 0.0
        while True:
            woke = self.wake.wait(5)
            self.wake.clear()
            try:
                c = self.conf()
                if not c['on']:
                    continue
                due = time.time() - c['last'] >= c['every'] * 60
                gone = False
                if self.cur is not None and (woke or time.time() - checked > 60):   # 今の写真を隠した・非表示にした（ときどき見る）
                    checked = time.time()
                    gone = not any(m['id'] == self.cur['id'] for m in self.candidates(c))
                if due or gone:
                    self.change(c)
            except Exception as e:
                self.error = f'背景を替えられませんでした：{e}'
                print(self.error, flush=True)

    def change(self, c):
        ms = self.candidates(c)
        if not ms:
            self.error = '使える写真がありません（選んだ範囲を確かめてください）'
            with self.lock:
                c2 = self.conf(); c2['last'] = time.time(); self.set_conf(c2)
            return
        ids = {m['id'] for m in ms}
        self.bag = [i for i in self.bag if i in ids]
        if not self.bag:
            self.bag = list(ids)
            random.shuffle(self.bag)
            if self.cur and len(self.bag) > 1 and self.bag[-1] == self.cur['id']:
                self.bag.insert(0, self.bag.pop())
        by = {m['id']: m for m in ms}
        for _ in range(min(5, len(self.bag))):   # 読めないものは飛ばす
            m = by[self.bag.pop()]
            im = self.render(m, max(screen_size()))
            if im is None:
                continue
            out = compose(im.convert('RGB'), screen_size(), c['fit'])
            os.makedirs(self.dir, exist_ok=True)
            p = os.path.join(self.dir, f'kasane_{int(time.time() * 1000)}.jpg')   # 毎回ちがう名前（同じ名前だと Windows が替えないことがある）
            out.save(p, 'JPEG', quality=92)
            if not apply(p):
                raise RuntimeError('Windows が受け付けませんでした')
            for f in os.listdir(self.dir):   # 前のは消す
                fp = os.path.join(self.dir, f)
                if fp != p and f.startswith('kasane_'):
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
            self.cur = {'id': m['id'], 'name': m['name']}
            self.error = ''
            break
        with self.lock:
            c2 = self.conf()
            c2['last'] = time.time()
            self.set_conf(c2)
