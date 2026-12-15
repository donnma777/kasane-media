"""デスクトップの背景を、Kasane の写真で決めた間隔ごとに替える（Kasane を開いているあいだだけ）。

やり方は 2 つ：
- system：Windows の背景の設定を替える（画面ごとに IDesktopWallpaper）。オフにしたら、始める前の背景に戻す。
- behind：アイコンの後ろに Kasane の窓（desk.py、別のプロセス）を置いて出す。Windows の設定は変えない。動画も使える。
画面ごとに設定を分けられる（per）。タスクバーの色を写真に合わせられる（accent.py）。
隠すフォルダ・非表示にしたものは使わない（選ぶのは server から渡される候補だけ）。

カクつかないように：
- OS への書き込み・写真づくりは、優先度を下げた裏の 1 本のスレッドだけでする（COM もこのスレッド）。
- 次の写真は前もって作っておき（nxt）、替える時は置くだけにする。
- 全画面のゲーム・動画のあいだは替えない（pause_full）。

確かめ用：KASANE_WALLPAPER_FAKE=1 なら本物の背景・レジストリは変えず、desk.py も動かさない（ログに出すだけ）。"""
import ctypes
import hashlib
import os
import random
import re
import subprocess
import sys
import threading
import time

import accent
import monitors

SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF = 0x01 | 0x02   # ユーザーの設定に書く・ほかのアプリに知らせる
FAKE = bool(os.environ.get('KASANE_WALLPAPER_FAKE'))
EVERY = (1, 5, 15, 30, 60, 180, 1440)   # 分
OPT_KEYS = ('every', 'source', 'album', 'fit', 'caps', 'video')
DEFAULT = {'on': False, 'mode': 'system', 'every': 30, 'source': 'all', 'album': None, 'fit': 'fill', 'caps': False, 'video': False,
           'per': False, 'same': False, 'mons': {}, 'accent': False, 'pause_full': True,
           'saved': '', 'saved_mons': {}, 'saved_pos': None, 'accent_saved': None, 'last': {}}
_fake = {'cur': 'C:\\Windows\\Web\\Wallpaper\\Windows\\img0.jpg'}


def current():
    """今の背景のファイル（全部の画面ぶんの古いやり方）"""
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


def _low_priority():
    """このスレッドの CPU とディスクの優先度を下げる（ほかのアプリ・ゲームの邪魔をしない）"""
    try:
        k = ctypes.windll.kernel32
        k.SetThreadPriority(k.GetCurrentThread(), 0x00010000)   # THREAD_MODE_BACKGROUND_BEGIN
    except (OSError, AttributeError):
        pass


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


def _short(mid):
    return hashlib.sha1(mid.encode('utf-8')).hexdigest()[:8]


class _FakeProc:
    """確かめ用：desk.py を動かしたことにする"""
    def poll(self):
        return None

    def terminate(self):
        print('DESK_FAKE stop', flush=True)

    def wait(self, t=None):
        return 0


class Wallpaper:
    def __init__(self, data_dir, get_conf, set_conf, candidates, render):
        """candidates(opts)：使ってよい写真・動画の一覧。render(m, size)：向きを直した Pillow の絵"""
        self.dir = os.path.join(data_dir, 'wallpaper')
        self.get_conf, self.set_conf, self.candidates, self.render = get_conf, set_conf, candidates, render
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.ready = threading.Event()   # 画面の一覧を一度調べた
        self.thread = None
        self.mons = []        # 最後に見た画面
        self.cur = {}         # 画面 id → いま出しているもの {id, name, kind, file, fit, color, seq}
        self.nxt = {}         # 組 → {画面 id: 次に出すもの}（前もって作っておく）
        self.bags = {}        # 組 → まだ出していない id（一巡するまで同じものを出さない）
        self.applied = {'on': False, 'mode': None, 'accent': False}   # OS に反映してある状態
        self.error = ''
        self.busy = ''
        self.seq = 0
        self.base = ''        # desk.py が見に来る Kasane の URL（server が入れる）
        self.desk = None      # desk.py のプロセス
        self.desk_sig = None
        self.desk_fails = []
        self.desk_seen = {}   # 画面 id → desk.html が最後に知らせてきた {t, w, h, dpr, vis}

    # ---------- 設定 ----------
    def conf(self):
        c = {**DEFAULT, **(self.get_conf() or {})}
        if not isinstance(c['last'], dict):   # 前の版（全部の画面でひとつ）
            c['last'] = {}
        if c['mode'] not in ('system', 'behind'):
            c['mode'] = 'system'
        return c

    def mine(self, path):
        return bool(path) and os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(self.dir)) + os.sep)

    def opts(self, c, mid):
        """この画面で使う設定（画面ごとにしていれば、その画面の分）"""
        o = {k: c[k] for k in OPT_KEYS}
        if c['per']:
            o.update({k: v for k, v in (c['mons'].get(mid) or {}).items() if k in OPT_KEYS})
        if c['mode'] != 'behind':
            o['video'] = False   # Windows の背景に動画は置けない
        return o

    def is_off(self, c, mid):
        return bool(c['per'] and (c['mons'].get(mid) or {}).get('off'))

    def active(self, c):
        return [m for m in self.mons if not self.is_off(c, m['id'])]

    def groups(self, c):
        """いっしょに替える画面の組。画面ごとなら 1 つずつ、そうでなければ全部で 1 組"""
        act = [m['id'] for m in self.active(c)]
        if c['per']:
            return {mid: [mid] for mid in act}
        return {'*': act} if act else {}

    # ---------- 画面から ----------
    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._loop, daemon=True, name='wallpaper')
            self.thread.start()
        self.wake.set()

    def status(self):
        if self.thread is None:   # 画面の一覧は裏のスレッドで調べる（COM はそこだけ）
            self.start()
        self.ready.wait(3)
        c = self.conf()
        now = time.time()
        gs = self.groups(c) if c['on'] else {}
        mons = []
        for m in self.mons:
            g = m['id'] if c['per'] else '*'
            o = self.opts(c, m['id'])
            left = None
            if c['on'] and g in gs and m['id'] in self.cur:
                left = max(0, int(c['last'].get(g, 0) + o['every'] * 60 - now))
            cur = self.cur.get(m['id'])
            mons.append({**{k: m[k] for k in ('id', 'n', 'w', 'h', 'primary', 'rect')}, 'opts': o, 'off': self.is_off(c, m['id']),
                         'current': {k: cur[k] for k in ('id', 'name', 'kind')} if cur else None, 'next_in': left,
                         'count': len(self.candidates(o)) if c['on'] and c['per'] else None})
        base = {k: c[k] for k in OPT_KEYS}
        if c['mode'] != 'behind':
            base['video'] = False
        return {**{k: c[k] for k in ('on', 'mode', 'per', 'same', 'accent', 'pause_full')}, **base,
                'monitors': mons, 'error': self.error, 'busy': self.busy if c['on'] else '',
                'count': len(self.candidates(base)) if c['on'] and not c['per'] else None,
                'light': accent.light_mode() if c['accent'] else False,
                'desk': {'running': bool(self.desk and self.desk.poll() is None),
                         'seen': len([1 for v in self.desk_seen.values() if now - v['t'] < 40]),
                         'screens': {k: {x: v.get(x) for x in ('w', 'h', 'dpr')} for k, v in self.desk_seen.items()}}
                if c['on'] and c['mode'] == 'behind' else None}

    def set(self, body):
        with self.lock:
            c = self.conf()
            reset = False
            mid = body.get('mon')
            if mid is not None:   # 画面ごとの設定
                if mid not in {m['id'] for m in self.mons}:
                    raise ValueError('その画面は見つかりません')
                got = body.get('opts') or {}
                mo = {**{k: c[k] for k in OPT_KEYS}, **(c['mons'].get(mid) or {})}
                for k, v in got.items():
                    if k in OPT_KEYS or k == 'off':
                        mo[k] = v
                mo.update(self._clean(mo))
                mo['off'] = bool(mo.get('off'))
                c['mons'] = {**c['mons'], mid: mo}
                if got:
                    self.bags.pop(mid, None)
                    self.nxt.pop(mid, None)
                if got or body.get('now'):
                    c['last'] = {**c['last'], mid: 0}
            else:
                for k in OPT_KEYS:
                    if k in body:
                        c[k] = body[k]
                c.update(self._clean(c))
                for k in ('per', 'same', 'accent', 'pause_full'):
                    if k in body:
                        c[k] = bool(body[k])
                if body.get('mode') in ('system', 'behind'):
                    c['mode'] = body['mode']
                if 'on' in body:
                    c['on'] = bool(body['on'])
                if any(k in body for k in ('source', 'album', 'caps', 'video', 'fit', 'per', 'same', 'mode')):
                    reset = True
                elif body.get('now'):   # 作っておいた次の写真はそのまま使う
                    c['last'] = {}
            if reset:
                c['last'] = {}
                self.bags, self.nxt = {}, {}
            self.set_conf(c)
        self.start()
        return self.status()

    @staticmethod
    def _clean(o):
        out = {}
        try:
            out['every'] = int(o['every']) if int(o['every']) in EVERY else 30
        except (TypeError, ValueError):
            out['every'] = 30
        out['source'] = o['source'] if o['source'] in ('all', 'fav', 'rating', 'album') else 'all'
        out['album'] = o.get('album')
        out['fit'] = o['fit'] if o['fit'] in ('fill', 'fit') else 'fill'
        out['caps'] = bool(o['caps'])
        out['video'] = bool(o.get('video'))
        return out

    # ---------- desk.html から ----------
    def desk_mons(self):
        c = self.conf()
        on = c['on'] and c['mode'] == 'behind'
        return {'mons': [{'id': m['id'], 'rect': m['rect'], 'n': m['n']} for m in self.active(c)] if on else [], 'sig': self.desk_sig}

    def desk_now(self, mid):
        c = self.conf()
        it = self.cur.get(mid) if c['on'] and c['mode'] == 'behind' else None
        out = {'seq': it['seq'] if it else 0, 'paused': bool(self.busy), 'kind': None}
        if it:
            out.update(kind=it['kind'], fit=it['fit'], name=it['name'],
                       src=f"/file/{it['id']}" if it['kind'] == 'video' else f"/api/desk/img/{os.path.basename(it['file'])}",
                       poster=f"/preview/{it['id']}")
        return out

    def desk_file(self, name):
        if not re.fullmatch(r'kasane_[0-9a-f]{8}_\d+\.jpg', name or ''):
            return None
        p = os.path.join(self.dir, name)
        return p if os.path.isfile(p) else None

    def desk_skip(self, mid):
        """動画を流せなかった：その画面をすぐ次へ"""
        with self.lock:
            c = self.conf()
            g = mid if c['per'] else '*'
            c['last'] = {**c['last'], g: 0}
            self.set_conf(c)
        self.nxt.pop(g, None)
        self.wake.set()

    def desk_hello(self, mid, info):
        self.desk_seen[mid] = {**{k: info.get(k) for k in ('w', 'h', 'dpr', 'vis')}, 't': time.time()}

    def shutdown(self):
        """Kasane を閉じるとき：後ろの窓を止める。後ろに出していたなら、タスクバーの色も戻す（元の背景が見えるので）"""
        self._desk_stop()
        try:
            c = self.conf()
            if c['mode'] == 'behind' and c['accent_saved']:
                accent.restore(c['accent_saved'])
                c['accent_saved'] = None
                self.set_conf(c)
        except Exception:
            pass

    # ---------- 裏のスレッド ----------
    def _loop(self):
        _low_priority()
        self._refresh_mons()
        self.ready.set()
        seen_mons = time.time()
        checked = 0.0
        while True:
            woke = self.wake.wait(2)
            self.wake.clear()
            try:
                now = time.time()
                if woke or now - seen_mons > 15:
                    seen_mons = now
                    self._refresh_mons()
                c = self.conf()
                self._reconcile(c)
                c = self.conf()
                if not c['on']:
                    self.busy = ''
                    continue
                self.busy = monitors.busy() if c['pause_full'] else ''
                if c['mode'] == 'behind':
                    self._desk_watch(c)
                elif self.mons:   # 画面ごとで「使わない」にした画面は元の背景に戻す
                    for m in self.mons:
                        if self.is_off(c, m['id']) and m['id'] in self.cur:
                            self._restore_one(c, m['id'])
                            del self.cur[m['id']]
                gs = self.groups(c)
                gone = set()
                if self.cur and (woke or now - checked > 60):   # 出している写真を隠した・非表示にした
                    checked = now
                    for g, mids in gs.items():
                        for mid in mids:
                            it = self.cur.get(mid)
                            if it and not any(m['id'] == it['id'] for m in self.candidates(self.opts(c, mid))):
                                gone.add(g)
                for g, mids in gs.items():
                    every = self.opts(c, mids[0])['every'] * 60
                    empty = any(mid not in self.cur for mid in mids)
                    due = now - c['last'].get(g, 0) >= every
                    if empty and c['last'].get(g, 0) and now - c['last'][g] < 30:
                        empty = False   # 作れなかったばかり：少し待つ
                    if (due and not self.busy) or empty or g in gone:
                        self._change(c, g, mids)
                        c = self.conf()
                if not self.busy:
                    for g, mids in gs.items():   # 次の写真を前もって作る（1 回に 1 組だけ）
                        if g not in self.nxt:
                            self.nxt[g] = self._prepare(c, g, mids)
                            break
                self._cleanup()
            except Exception as e:
                self.error = f'背景を替えられませんでした：{e}'
                print(self.error, flush=True)
                time.sleep(3)

    def _refresh_mons(self):
        try:
            ms = monitors.list_monitors()
        except OSError as e:
            self.error = str(e)
            return
        sig = [(m['id'], tuple(m['rect'])) for m in ms]
        if sig != [(m['id'], tuple(m['rect'])) for m in self.mons]:
            first = not self.mons
            self.mons = ms
            ids = {m['id'] for m in ms}
            self.cur = {k: v for k, v in self.cur.items() if k in ids}
            if not first:
                self.nxt = {}   # 大きさが変わったので作り直す
                if self.applied['on']:
                    with self.lock:
                        c = self.conf()
                        c['last'] = {}
                        self.set_conf(c)

    def _reconcile(self, c):
        """設定（on・mode・accent）と、OS に反映してある状態をそろえる"""
        a = self.applied
        if a['on'] and (not c['on'] or a['mode'] != c['mode']):
            if a['mode'] == 'system':
                self._restore_walls()
            else:
                self._desk_stop()
            a['on'], a['mode'] = False, None
            self.cur, self.nxt = {}, {}
        if c['on'] and not a['on']:
            if c['mode'] == 'system':
                self._save_walls()
            a['on'], a['mode'] = True, c['mode']
            self.cur, self.nxt = {}, {}
        want = c['on'] and c['accent']
        c = self.conf()
        if want and not a['accent']:
            if not c['accent_saved']:   # 前に閉じたときのが残っていれば、それが元の色
                with self.lock:
                    c = self.conf()
                    c['accent_saved'] = accent.save()
                    self.set_conf(c)
            a['accent'] = True
            p = next((m['id'] for m in self.mons if m['primary']), None)
            if p in self.cur and self.cur[p].get('color'):
                accent.apply(self.cur[p]['color'])
        elif not want and (a['accent'] or c['accent_saved']):
            if c['accent_saved']:
                accent.restore(c['accent_saved'])
            with self.lock:
                c = self.conf()
                c['accent_saved'] = None
                self.set_conf(c)
            a['accent'] = False

    def _save_walls(self):
        """Windows の背景を替え始める前に、画面ごとの今の背景を覚える（Kasane が作ったものは覚えない）"""
        with self.lock:
            c = self.conf()
            sm = dict(c['saved_mons'])
            for m in self.mons:
                try:
                    p = monitors.get_wall(m['id'])
                except OSError:
                    continue
                if not self.mine(p) and m['id'] not in sm:
                    sm[m['id']] = p
            c['saved_mons'] = sm
            cur = current()
            if not self.mine(cur) and not c['saved']:
                c['saved'] = cur
            if c['saved_pos'] is None:
                try:
                    c['saved_pos'] = monitors.get_pos()
                except OSError:
                    pass
            self.set_conf(c)
        try:
            monitors.set_pos(monitors.DWPOS_FILL)   # 画面の大きさに作るので「塗りつぶし」で置く
        except OSError:
            pass

    def _restore_one(self, c, mid):
        p = c['saved_mons'].get(mid)
        if p is None or (p and not os.path.isfile(p)):
            p = c['saved'] if c['saved'] and os.path.isfile(c['saved']) else p
        try:
            monitors.set_wall(mid, p or '')
        except OSError:
            pass

    def _restore_walls(self):
        with self.lock:
            c = self.conf()
            try:
                if not c['saved_mons'] and not c['saved']:
                    apply('')   # 単色の背景だった
                else:
                    for m in self.mons:
                        self._restore_one(c, m['id'])
                if c['saved_pos'] is not None:
                    monitors.set_pos(c['saved_pos'])
            except OSError:
                pass
            finally:
                c['saved_mons'], c['saved'], c['saved_pos'] = {}, '', None
                self.set_conf(c)

    def _pick(self, g, ms, avoid):
        ids = {m['id'] for m in ms}
        bag = [i for i in self.bags.get(g, []) if i in ids]
        if not bag:
            bag = list(ids)
            random.shuffle(bag)
            if len(bag) > 1 and bag[-1] in avoid:
                bag.insert(0, bag.pop())
        i = bag.pop() if bag else None
        self.bags[g] = bag
        return i

    def _prepare(self, c, g, mids):
        """組の画面ぶん、次に出すものを作る。{画面 id: もの}（作れなければ {}）"""
        o = self.opts(c, mids[0])
        ms = self.candidates(o)
        if not ms:
            return {}
        by = {m['id']: m for m in ms}
        size = {m['id']: (m['w'], m['h']) for m in self.mons}
        avoid = {self.cur[mid]['id'] for mid in mids if mid in self.cur}
        out = {}
        shared = None
        for mid in mids:
            if mid not in size:
                continue
            for _ in range(5):   # 読めないものは飛ばす
                if c['same'] and shared is not None:
                    m = shared
                else:
                    i = self._pick(g, ms, avoid)
                    if i is None:
                        break
                    m = by[i]
                it = self._make(m, size[mid], o['fit'], mid)
                if it:
                    out[mid] = it
                    shared = m
                    avoid.add(m['id'])
                    break
        return out

    def _make(self, m, size, fit, mid):
        if m['kind'] == 'video':
            im = self.render(m, 160)
            return {'id': m['id'], 'name': m['name'], 'kind': 'video', 'fit': fit, 'file': '',
                    'color': accent.pick(im) if im is not None else None}
        im = self.render(m, max(size))
        if im is None:
            return None
        out = compose(im.convert('RGB'), size, fit)
        os.makedirs(self.dir, exist_ok=True)
        # 毎回ちがう名前（同じ名前だと Windows が替えないことがある）
        p = os.path.join(self.dir, f'kasane_{_short(mid)}_{int(time.time() * 1000)}.jpg')
        out.save(p, 'JPEG', quality=92)
        return {'id': m['id'], 'name': m['name'], 'kind': 'photo', 'fit': fit, 'file': p, 'color': accent.pick(out)}

    def _change(self, c, g, mids):
        nxt = self.nxt.pop(g, None) or {}
        if nxt:   # 作ってから隠した・非表示にしたものは使わない
            ok_ids = {m['id'] for m in self.candidates(self.opts(c, mids[0]))}
            if set(nxt) != set(mids) or any(it['id'] not in ok_ids for it in nxt.values()) \
                    or any(it['file'] and not os.path.isfile(it['file']) for it in nxt.values()):
                nxt = {}
        if not nxt:
            nxt = self._prepare(c, g, mids)
        if not nxt:
            self.error = '使える写真がありません（選んだ範囲を確かめてください）'
        else:
            self.error = ''
            for mid, it in nxt.items():
                if c['mode'] == 'system':
                    monitors.set_wall(mid, it['file'])
                self.seq += 1
                self.cur[mid] = {**it, 'seq': self.seq}
            p = next((m['id'] for m in self.mons if m['primary']), None)
            if self.applied['accent'] and p in nxt and nxt[p].get('color'):
                accent.apply(nxt[p]['color'])
        with self.lock:
            c2 = self.conf()
            c2['last'] = {**c2['last'], g: time.time()}
            self.set_conf(c2)

    def _cleanup(self):
        keep = {it['file'] for it in self.cur.values()} | {it['file'] for n in self.nxt.values() for it in n.values()}
        try:
            names = os.listdir(self.dir)
        except OSError:
            return
        for f in names:
            fp = os.path.join(self.dir, f)
            try:
                if f.startswith('kasane_') and fp not in keep and time.time() - os.path.getmtime(fp) > 30:
                    os.remove(fp)
            except OSError:
                pass

    # ---------- アイコンの後ろの窓（desk.py） ----------
    def _desk_watch(self, c):
        sig = hashlib.sha1(repr([(m['id'], tuple(m['rect'])) for m in self.active(c)]).encode()).hexdigest()[:10]
        if sig != self.desk_sig:
            self._desk_stop()
            self.desk_sig = sig
        if self.desk is not None and self.desk.poll() is None:
            return
        if self.desk is not None:   # 落ちた（エクスプローラーが作り直されたときなど）
            self.desk = None
            self.desk_fails = [t for t in self.desk_fails if time.time() - t < 600] + [time.time()]
        if len(self.desk_fails) >= 5:
            self.error = 'アイコンの後ろに出せませんでした（10 分に 5 回止まりました）。「Windows の背景を替える」に切り替えてください'
            return
        if self.active(c) and self.base:
            self._desk_start()

    def _desk_start(self):
        here = os.path.dirname(os.path.abspath(__file__))
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), 'pythonw.exe')
        if os.path.basename(exe).lower() == 'python.exe' and os.path.isfile(w):
            exe = w
        cmd = [exe, os.path.join(here, 'desk.py'), self.base]
        if FAKE and not os.environ.get('KASANE_DESK_REAL'):
            print('DESK_FAKE start', self.base, flush=True)
            self.desk = _FakeProc()
            return
        self.desk = subprocess.Popen(cmd, cwd=here, creationflags=0x08000000 | 0x00004000)   # 窓なし・優先度を下げて

    def _desk_stop(self):
        p, self.desk = self.desk, None
        self.desk_seen = {}
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(5)
            except Exception:
                pass
