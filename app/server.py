"""Kasane（重）の中身：写真・動画のライブラリと、画面（ブラウザの画面）に返す API。
この PC の中だけ（127.0.0.1）で待つ。ほかのサイトから書き換えられないように、Host と X-MP を確かめる。"""
import hashlib
from datetime import datetime
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import backup
import dlna
import dups
import export
import geo
import hello
import importer
import media
import portconf
import similar
import thumbs
import videocut
import wallpaper
import captures
import search
from library import Library
from version import VERSION

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)   # 一番上のフォルダ（data はここ）
DATA = os.path.join(ROOT, 'data')
STATIC = os.path.join(BASE, 'static')
THUMBS = os.path.join(DATA, 'thumbs')
HOST = '127.0.0.1'
PORT = portconf.read()
URL = f'http://{HOST}:{PORT}/'
OPENED = []   # 確かめ用（KASANE_OPEN_FAKE）：ブラウザで開いたことにした URL
ALLOWED_HOSTS = {f'{HOST}:{PORT}', f'localhost:{PORT}'}
VIDEO_TYPES = {'mp4': 'video/mp4', 'm4v': 'video/mp4', 'mov': 'video/quicktime', 'webm': 'video/webm', 'mkv': 'video/x-matroska',
               'avi': 'video/x-msvideo', 'wmv': 'video/x-ms-wmv', '3gp': 'video/3gpp', 'mts': 'video/mp2t', 'm2ts': 'video/mp2t',
               'mpg': 'video/mpeg', 'mpeg': 'video/mpeg'}
IMAGE_TYPES = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'jfif': 'image/jpeg', 'png': 'image/png', 'gif': 'image/gif',
               'webp': 'image/webp', 'bmp': 'image/bmp', 'avif': 'image/avif', 'heic': 'image/heic', 'heif': 'image/heif',
               'tif': 'image/tiff', 'tiff': 'image/tiff'}

lib = Library(os.path.join(DATA, 'library.db'))
# アプリ（app.py）から差し替える：フォルダを選ぶ、ウィンドウを前に出す
hooks = {'pick_folder': None, 'focus': None, 'save_file': None, 'minimize': None, 'clear_cache': None, 'fullscreen': None,
         'drag_files': None, 'clipboard_files': None}
DROPPED = {'n': 0}   # 窓に落とされた回数（画面はこれが増えたら取り込みの画面を開く）


def dropped(paths):
    """アプリの窓にエクスプローラーから落とされた（app.py から）"""
    if importer.set_drop(paths):
        DROPPED['n'] += 1
        if hooks['focus']:
            hooks['focus']()
        return True
    return False


class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def after_scan():
    """読み込みが終わったら：サムネイルを裏で作る・消えたもののサムネイルを片付ける"""
    items = lib.all()
    thumbs.background(THUMBS, [m for m in items if not is_priv(m)])   # 隠すフォルダの中のものは作り置きしない
    threading.Thread(target=thumbs.clean, args=(THUMBS, {m['id'] for m in items}), daemon=True).start()


def start_scan():
    return media.scan(lib, skip=[DATA], on_done=after_scan)


WATCH = None   # フォルダの見張り（create_server で始める）


def watch_on():
    return bool(lib.get_setting('watch', True))


def watch_want(p, action=0):
    """見張りの知らせのうち、読み込み直すもの：写真・動画か、フォルダ（名前を変えた・消した）。data の中は気にしない"""
    n = os.path.normcase(p)
    if n.startswith(os.path.normcase(os.path.join(DATA, ''))) or n == os.path.normcase(DATA):
        return False
    parts = n.split(os.sep)
    if any(x.startswith('.') or x in media.SKIP_DIRS for x in parts[:-1]):
        return False
    ext = os.path.splitext(n)[1]
    if media.kind_of(n):
        return True
    if ext in ('.part', '.tmp', '.ini', '.db', '.db-wal', '.db-shm', '.db-journal', '.log', '.json', '.txt', '.xmp', '.aae', '.lnk', '.crdownload'):
        return False
    if action == 3:   # 中のファイルが変わるとフォルダの更新日時も変わる（それは中のファイルの知らせで分かる）
        return False
    return os.path.isdir(p) or not os.path.exists(p)   # フォルダができた・消えた・名前を変えた（消えたものはどちらか分からないので念のため）


def rescan_from_watch():
    """見張りから：読み込み直す（取り込み・ほかの読み込みのあいだは、あとでもう一度）。画面は ver が変われば読み直す"""
    if importer.STATE.get('running') or media.STATE.get('running'):
        return False
    return start_scan() is not False


def start_watch():
    global WATCH
    try:
        import watcher
        WATCH = watcher.Watcher(rescan_from_watch, watch_want)
        WATCH.on = watch_on()
        WATCH.set_roots(lib.folders())
    except Exception as e:
        print('フォルダを見張れません:', e)


def watch_refresh():
    if WATCH:
        WATCH.on = watch_on()
        WATCH.set_roots(lib.folders())


def taken(m):
    return m['taken_user'] or m['taken'] or 0


def dims(m):
    """回したあとの幅・高さ"""
    w, h = m['width'] or 0, m['height'] or 0
    return (h, w) if int(m['rotate'] or 0) % 180 == 90 else (w, h)


# ---------- 隠すフォルダ（フォルダごと。いまだけ見せる／また隠す。1 枚ずつの「非表示」とは別） ----------
# 隠しているあいだは、中の写真・動画を画面にもサムネイルにも出さない。見せている状態はアプリを開き直すと隠すに戻る。
# スマホで見る画面には、見せているときも出さない。
PRIV = {'shown': False}
DLNA_OPEN = {'until': 0.0}   # テレビ（DLNA）にも隠したもの・非表示を見せる時間（メモリだけ。アプリを閉じれば消える）
HWND = {'h': None}   # アプリの窓（Windows Hello の確認画面をその上に出す。app.py が入れる）


AUTO = {'idle': 10, 'minimize': True, 'blur': False}   # 自動で隠す：さわらない分数（0 で切る）・最小化したら・ほかのアプリに切り替えたら


def priv_conf():
    c = lib.get_setting('private') or {}
    return {'folders': c.get('folders') or [], 'pin': c.get('pin') or '', 'salt': c.get('salt') or '',
            'hello': bool(c.get('hello')) and bool(c.get('pin')),   # Windows Hello は暗証番号の代わり（使えないときは暗証番号で）
            'auto': {**AUTO, **(c.get('auto') or {})}}


def is_priv(m, fs=None):
    """隠すフォルダの中か（見せている・いないに関係なく。サムネイルを残さない・スマホで見るに出さない、の判断）"""
    fs = priv_conf()['folders'] if fs is None else fs
    return bool(fs) and _under(m['folder'], fs)


def priv_hide(reason=''):
    if PRIV['shown']:
        PRIV['shown'] = False
        lib.bump(data=False)
        try:
            CAST.on_hide()   # テレビに隠すフォルダのものを出していたら消す
        except Exception as e:
            print('テレビの写真を消せませんでした:', e)
        return True
    return False


# スマホで隠したものを開いている間の合言葉（メモリだけ。PC のアプリを閉じれば消える）
MSESS = {}            # sid → 最後に使った時刻
MSESS_TTL = 600       # 10 分さわらなければまた隠す
MFAIL = {'n': 0, 'until': 0}


def m_unlocked(sid):
    if not sid or not LAN.conf()['priv'] or not priv_conf()['pin']:
        return False
    t = MSESS.get(sid)
    if not t or time.time() - t > MSESS_TTL:
        MSESS.pop(sid, None)
        return False
    MSESS[sid] = time.time()
    return True


def on_minimized():
    """窓を最小化したとき（app.py から）"""
    if priv_conf()['auto']['minimize']:
        priv_hide('minimize')


def _under(folder, fs):
    n = os.path.normcase(os.path.join(folder or '', ''))
    return any(n.startswith(os.path.normcase(os.path.join(f, ''))) for f in fs)


def private_folders(always=False):
    """いま隠しているフォルダ（always：見せていても隠すもの＝スマホで見る画面用）"""
    return priv_conf()['folders'] if always or not PRIV['shown'] else []


def shown_roots():
    """画面に出す「読み込むフォルダ」：隠しているあいだは、隠すフォルダ（とその中）を出さない。(出すもの, 出さない数)"""
    fs = lib.folders()
    pf = private_folders()
    keep = [f for f in fs if not _under(f, pf)] if pf else fs
    return keep, len(fs) - len(keep)


def visible(ms, always=False):
    fs = private_folders(always)
    return [m for m in ms if not _under(m['folder'], fs)] if fs else list(ms)


def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac('sha256', str(pin).encode('utf-8'), bytes.fromhex(salt), 200000).hex()


def dlna_open():
    return DLNA_OPEN['until'] > time.time()


def priv_status():
    c = priv_conf()
    return {'shown': PRIV['shown'], 'count': len(c['folders']), 'pin': bool(c['pin']), 'hello': c['hello'], 'auto': c['auto'], 'dlna_left': max(0, int(DLNA_OPEN['until'] - time.time())),
            'folders': c['folders'] if PRIV['shown'] or not c['pin'] else []}   # 暗証番号があるときは、見せるまで名前も出さない


def compact():
    """画面に渡す一覧（数万件でも軽いように、決まった順の並びで）"""
    ms = visible(lib.all())
    pfs = priv_conf()['folders']
    folders = sorted({m['folder'] for m in ms})
    fi = {f: i for i, f in enumerate(folders)}
    places, pi = [''], {'': 0}
    games, gi = [''], {'': 0}
    rows = []
    for m in ms:
        pl = geo.label(m['lat'], m['lon']) if m['lat'] is not None else ''
        if pl not in pi:
            pi[pl] = len(places)
            places.append(pl)
        cap, game = cap_of(m)
        if game not in gi:
            gi[game] = len(games)
            games.append(game)
        w, h = dims(m)
        rows.append([m['id'], 1 if m['kind'] == 'video' else 0, round(taken(m)), w, h,
                     round(m['duration'] or 0, 1), m['rating'] or 0, m['fav'] or 0, fi[m['folder']], m['name'], m['ext'], m['size'] or 0,
                     m['labels'] or 0, int(m['mtime'] or 0), m['camera'] or '', 1 if m['lat'] is not None else 0,
                     int(m['rotate'] or 0) % 360, pi[pl], 1 if m['taken_user'] else 0, 1 if m['hidden'] else 0,
                     1 if pfs and _under(m['folder'], pfs) else 0, cap, gi[game]])
    return {'fields': ['id', 'video', 'taken', 'w', 'h', 'dur', 'rating', 'fav', 'fi', 'name', 'ext', 'size', 'labels', 'mtime', 'camera', 'gps',
                       'rot', 'pl', 'fixed', 'hid', 'pv', 'cap', 'gm'],
            'folders': folders, 'places': places, 'games': games, 'rows': rows, 'ver': lib.version, 'roots': shown_roots()[0], 'roots_hidden': shown_roots()[1], 'albums': lib.albums(),
            'smart': smart_albums(), 'priv': priv_status()}


_cap_cache = {}


def cap_of(m):
    """スクショ・録画の見分け（名前・フォルダ・大きさが同じなら覚えておく）"""
    w, h = dims(m)
    k = (m['id'], m['name'], m['folder'], w, h, m['camera'])
    r = _cap_cache.get(k)
    if r is None:
        r = _cap_cache[k] = captures.classify({**m, 'width': w, 'height': h})
    return r


# ---------- バックアップ（別のフォルダへ丸ごとコピー） ----------
def backup_conf():
    raw = lib.get_setting('backup') or {}
    c = {**backup.DEFAULT, **raw}
    # 前の設定（auto：1 日 1 回・mirror：「_消したもの」へ）から引き継ぐ
    if 'when' not in raw:
        c['when'] = 'daily' if raw.get('auto') else 'off'
    if 'removed' not in raw:
        c['removed'] = 'trash' if raw.get('mirror') else 'keep'
    c.pop('auto', None)
    c.pop('mirror', None)
    return c


BK_WHEN = ('off', 'daily', 'time', 'change')
BK_CHG = {'ver': None, 'at': 0.0}   # 「変わったらすぐ」：最後に見た lib.changes と、変わった時刻（0＝変わっていない）


def _nc(p):
    return os.path.normcase(os.path.abspath(p))


def backup_dests(c):
    """写真・動画・その他のコピー先（空なら写真と同じところ）"""
    ph = c['dest']
    return {'photo': ph, 'video': c.get('dest_video') or ph, 'other': c.get('dest_other') or ph}


def backup_dest_ok(c):
    return bool(c['dest']) and all(os.path.isdir(d) for d in set(backup_dests(c).values()))


def backup_jobs(c):
    """(元のフォルダ, コピー先での名前, ほかのフォルダか)。名前は読み込むフォルダ→ほかのフォルダの順で決める（外しても名前がずれない）"""
    libs, extra = lib.folders(), list(c.get('extra') or [])
    roots = libs + extra
    return [(r, n, i >= len(libs)) for i, (r, n) in enumerate(zip(roots, backup.root_names(roots)))]


def backup_status():
    c = backup_conf()
    st = {k: v for k, v in backup.STATE.items() if k != 'cancel'}
    st['errors'] = st['errors'][-20:]
    skip = backup_skip(c)
    shown, _ = shown_roots()   # 隠しているあいだは、隠すフォルダ（とその中）を一覧に出さない
    folders = [{'path': r, 'on': _nc(r) not in skip, 'ok': os.path.isdir(r)} for r in shown]
    extra = [{'path': r, 'ok': os.path.isdir(r)} for r in (c.get('extra') or [])]
    on = sum(1 for r in lib.folders() if _nc(r) not in skip) + len(extra)
    priv_ok = PRIV['shown'] and bool(priv_conf()['folders'])   # 「隠すフォルダも入れる」は見せているときだけ
    miss = [k for k, d in (('photo', c['dest']), ('video', c.get('dest_video')), ('other', c.get('dest_other'))) if d and not os.path.isdir(d)]
    out = {k: v for k, v in c.items() if k not in ('skip', 'extra', 'priv')}
    return {**out, 'priv': c['priv'] if priv_ok else False, 'priv_show': priv_ok, 'state': st,
            'dest_ok': backup_dest_ok(c), 'dest_missing': miss, 'roots': on, 'folders': folders, 'extra': extra}


def backup_skip(c):
    """バックアップに入れない、読み込むフォルダ（normcase した絶対パス）"""
    return {_nc(p) for p in (c.get('skip') or [])}


def backup_start(auto=False):
    c = backup_conf()
    ex = [] if c['priv'] else list(priv_conf()['folders'])
    jobs = backup_jobs(c)
    if not jobs:
        raise ValueError('読み込むフォルダがまだありません')
    skip = backup_skip(c)
    if all(not x and _nc(r) in skip for r, _, x in jobs):
        raise ValueError('バックアップするフォルダを 1 つ以上選んでください')
    # 外したフォルダは、コピー先での名前がずれないよう、全部のフォルダを渡したうえで「入れない」にする
    ex += [r for r, _, x in jobs if not x and _nc(r) in skip]
    return backup.start(lib, jobs, backup_dests(c), ex, c['removed'], DATA, others=c['others'], auto=auto)


def backup_set_dest(c, key, val):
    """コピー先を入れる（空は「写真と同じところ」。写真は空にできる＝まだ決めていない）"""
    d = os.path.abspath(str(val).strip().strip('"')) if str(val or '').strip() else ''
    if d:
        roots = lib.folders() + list(c.get('extra') or [])
        backup.check_dest(d, roots, DATA)
        nc = {**c, key: d}
        backup.check_dests([nc['dest'], nc.get('dest_video'), nc.get('dest_other')])
    c[key] = d


def backup_add_extra(c, val):
    """ほかのフォルダ（書類など）を足す：読み込むフォルダ・コピー先・Kasane のデータと重ならないこと"""
    d = os.path.abspath(str(val).strip().strip('"')) if str(val or '').strip() else ''
    if not d or not os.path.isdir(d):
        raise ValueError('フォルダが見つかりません')
    n = backup._norm(d)
    for r in lib.folders():
        if n.startswith(backup._norm(r)) or backup._norm(r).startswith(n):
            raise ValueError('読み込むフォルダ（やその中・それを含むフォルダ）は、上の一覧で選んでください')
    for r in c.get('extra') or []:
        if n.startswith(backup._norm(r)) or backup._norm(r).startswith(n):
            raise ValueError('もう入っているフォルダ（やその中・それを含むフォルダ）です')
    for x in [DATA] + [v for v in (c['dest'], c.get('dest_video'), c.get('dest_other')) if v]:
        xn = backup._norm(x)
        if n.startswith(xn) or xn.startswith(n):
            raise ValueError('コピー先や Kasane のフォルダと重なるフォルダは入れられません')
    c['extra'] = list(c.get('extra') or []) + [d]


def backup_due(c, now=None):
    """いま自動で始めるか（off・daily＝前から 20 時間・time＝毎日決めた時刻を過ぎて、その時刻からまだしていない・change＝変わって少したった）"""
    now = time.time() if now is None else now
    last = (c['last'] or {}).get('at') or 0
    w = c['when']
    if w == 'daily':
        return now - last > 20 * 3600
    if w == 'time':
        try:
            hh, mm = (int(x) for x in str(c['at']).split(':'))
        except ValueError:
            hh, mm = 3, 0
        t = time.localtime(now)
        target = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, hh, mm, 0, 0, 0, -1))
        if target > now:
            target -= 86400   # まだ今日の時刻になっていなければ、きのうの分
        return last < target
    if w == 'change':
        if not last:
            return True
        return bool(BK_CHG['at']) and now - BK_CHG['at'] >= int(os.environ.get('KASANE_BACKUP_QUIET', '90'))
    return False


def backup_auto_loop():
    """自動のバックアップ：コピー先がつながっていて、決めたときになったら（取り込み・読み込み・バックアップ中は待つ）"""
    time.sleep(int(os.environ.get('KASANE_BACKUP_FIRST', '120')))
    while True:
        try:
            c = backup_conf()
            v = lib.changes   # 見せ方だけの変わり（隠すフォルダを見せる・隠す）は数えない
            if BK_CHG['ver'] is None:
                BK_CHG['ver'] = v
            elif v != BK_CHG['ver']:   # 写真・動画が増えた・消えた、★・アルバムなどが変わった
                BK_CHG['ver'] = v
                BK_CHG['at'] = time.time()
            if c['when'] != 'off' and backup_dest_ok(c) and backup_due(c) \
                    and not backup.STATE['running'] and not importer.STATE['running'] and not media.STATE['running'] and lib.folders():
                print('自動のバックアップを始めます', flush=True)
                BK_CHG['at'] = 0.0
                backup_start(auto=True)
        except Exception as e:
            print('自動のバックアップ:', e, flush=True)
        time.sleep(int(os.environ.get('KASANE_BACKUP_EVERY', '30')))


# ---------- デスクトップの背景（Kasane の写真で、決めた間隔ごとに替える） ----------
def wall_candidates(c):
    """背景に使ってよい写真：隠すフォルダ・非表示は使わない。動画（アイコンの後ろに出すときだけ）・スクショは選んだときだけ"""
    kinds = ('photo', 'video') if c.get('video') else ('photo',)
    ms = [m for m in visible(lib.all(), always=True) if not m['hidden'] and m['kind'] in kinds]
    if not c.get('caps'):
        ms = [m for m in ms if not cap_of(m)[0]]
    src = c.get('source')
    if src == 'fav':
        ms = [m for m in ms if m['fav']]
    elif src == 'rating':
        ms = [m for m in ms if (m['rating'] or 0) >= 3]
    elif src == 'album':
        a = next((a for a in lib.albums() if a['id'] == c.get('album')), None)
        keep = set(a['items']) if a else set()
        ms = [m for m in ms if m['id'] in keep]
    return ms


def obs_items(q):
    """配信（OBS）のスライドショーに出すもの。隠すフォルダ・非表示は、見せているときでも出さない（配信に映るので）"""
    try:
        album = int(q.get('album') or 0)
    except ValueError:
        album = 0
    src = q.get('src') if q.get('src') in ('all', 'fav', 'rating', 'album', 'label') else 'all'
    ms = wall_candidates({'video': q.get('video') == '1', 'caps': q.get('caps') == '1', 'source': src, 'album': album})
    if src == 'label':
        name = q.get('label') or ''
        ms = [m for m in ms if name in (m['labels'] or [])]
    if src == 'album':   # アルバムは決めた順
        a = next((a for a in lib.albums() if a['id'] == album), None)
        pos = {mid: i for i, mid in enumerate(a['items'])} if a else {}
        ms.sort(key=lambda m: pos.get(m['id'], 0))
    else:
        ms.sort(key=lambda m: taken(m) or 0)
    out = []
    for m in ms:
        out.append({'id': m['id'], 'v': 1 if m['kind'] == 'video' else 0, 't': taken(m), 'ext': m['ext'], 'rot': m.get('rotate') or 0,
                    'mt': m['mtime'], 'dur': m.get('duration') or 0,
                    'place': geo.label(m['lat'], m['lon']) if q.get('place') == '1' and m.get('lat') is not None else ''})
    return out


WALL = wallpaper.Wallpaper(DATA, lambda: lib.get_setting('wallpaper'), lambda c: lib.set_setting('wallpaper', c), wall_candidates, thumbs.render)
WALL.base = f'http://{HOST}:{PORT}'   # アイコンの後ろの窓（desk.py）が見に来る


# ---------- 条件で自動のアルバム（探す条件を覚えておく。中身はそのつど探す） ----------
def smart_albums():
    return lib.get_setting('smart_albums') or []


def smart_act(b):
    xs = smart_albums()
    a = b.get('action')
    name = str(b.get('name') or '').strip()[:80]
    q = str(b.get('q') or '').strip()[:500]
    if a == 'create':
        if not q:
            raise ApiError(400, '条件を入れてください')
        sid = max([x['id'] for x in xs] + [0]) + 1
        xs.append({'id': sid, 'name': name or q, 'q': q, 'created': time.time()})
    elif a == 'update':
        x = next((x for x in xs if x['id'] == b.get('id')), None)
        if not x:
            raise ApiError(404, 'その自動のアルバムはありません')
        if name:
            x['name'] = name
        if q:
            x['q'] = q
        sid = x['id']
    elif a == 'delete':
        xs = [x for x in xs if x['id'] != b.get('id')]
        sid = None
    else:
        raise ApiError(400, 'action が違います')
    lib.set_setting('smart_albums', xs)
    lib.bump()
    return {'smart': xs, 'id': sid}


# ---------- Claude から（MCP）：見せるのは、非表示・隠すフォルダのものを除いた分だけ ----------
def agent_items():
    roots = lib.folders()
    out = []
    for m in visible(lib.all(), always=True):
        if m['hidden']:
            continue
        cap, game = cap_of(m)
        w, h = dims(m)
        root = next((r for r in roots if _under(m['folder'], [r])), '')
        out.append({'id': m['id'], 'name': m['name'], 'video': m['kind'] == 'video', 'taken': taken(m), 'w': w, 'h': h,
                    'dur': round(m['duration'] or 0, 1), 'rating': m['rating'] or 0, 'fav': bool(m['fav']), 'labels': m['labels'],
                    'place': geo.label(m['lat'], m['lon']) if m['lat'] is not None else '', 'gps': m['lat'] is not None,
                    'folder': os.path.relpath(m['folder'], os.path.dirname(root)) if root else os.path.basename(m['folder']),
                    'camera': m['camera'] or '', 'ext': m['ext'], 'size': m['size'] or 0, 'cap': cap, 'game': game,
                    'sharp': m['sharp'], 'fixed': bool(m['taken_user'])})
    return out


def agent_public(x, albums=None):
    from datetime import datetime
    d = {k: x[k] for k in ('id', 'name', 'rating', 'fav', 'labels', 'place', 'folder', 'camera', 'ext')}
    d['kind'] = 'video' if x['video'] else ('screenshot' if x['cap'] == 1 else 'photo')
    if x['cap'] == 2:
        d['kind'] = 'game_clip'
    d['taken'] = datetime.fromtimestamp(x['taken']).isoformat(timespec='minutes')
    d['size_px'] = f"{x['w']}x{x['h']}" if x['w'] else ''
    if x['video']:
        d['duration_s'] = x['dur']
    if x['game']:
        d['game'] = x['game']
    if x['sharp'] is not None:
        d['sharpness'] = x['sharp']   # 大きいほどくっきり（ぶれ・ピンぼけは小さい）
    if albums is not None:
        d['albums'] = [a['name'] for a in albums if x['id'] in a['items']]
    return {k: v for k, v in d.items() if v not in ('', [], None)}


PROPOSALS = []   # Claude からの変更案（アプリで承認したものだけ反映）


def propose(b):
    changes = b.get('changes') or []
    if not isinstance(changes, list) or not changes:
        raise ApiError(400, 'changes が空です')
    ok_ids = {x['id'] for x in agent_items()}
    clean = []
    for ch in changes[:200]:
        op = ch.get('op')
        ids = [int(i) for i in (ch.get('ids') or []) if str(i).isdigit() and int(i) in ok_ids][:5000]
        if op == 'labels':
            add = [str(x).strip()[:40] for x in ch.get('add') or [] if str(x).strip()]
            rm = [str(x).strip()[:40] for x in ch.get('remove') or [] if str(x).strip()]
            if ids and (add or rm):
                clean.append({'op': op, 'ids': ids, 'add': add, 'remove': rm})
        elif op == 'rating':
            if ids:
                clean.append({'op': op, 'ids': ids, 'rating': max(0, min(5, int(ch.get('rating') or 0)))})
        elif op == 'fav':
            if ids:
                clean.append({'op': op, 'ids': ids, 'fav': bool(ch.get('fav'))})
        elif op == 'album':
            name = str(ch.get('name') or '').strip()[:80]
            if ids and name:
                clean.append({'op': op, 'ids': ids, 'name': name})
        elif op == 'smart':
            name, q = str(ch.get('name') or '').strip()[:80], str(ch.get('q') or '').strip()[:500]
            if q:
                clean.append({'op': op, 'name': name or q, 'q': q})
        else:
            raise ApiError(400, f'op が違います: {op}（labels・rating・fav・album・smart）')
    if not clean:
        raise ApiError(400, '反映できる変更がありません（id が見つからない・中身が空）')
    pid = (max([p['id'] for p in PROPOSALS] + [0]) + 1)
    PROPOSALS.append({'id': pid, 'at': time.time(), 'title': str(b.get('title') or 'Claude からの変更案')[:120],
                      'note': str(b.get('note') or '')[:1000], 'changes': clean, 'status': 'pending'})
    del PROPOSALS[:-50]
    lib.bump()
    return {'id': pid, 'status': 'pending', 'changes': len(clean),
            'message': 'Kasane の画面に変更案を出しました。ユーザーが承認すると反映されます（proposal_status で確かめられます）'}


def decide(b):
    p = next((p for p in PROPOSALS if p['id'] == b.get('id')), None)
    if not p or p['status'] != 'pending':
        raise ApiError(404, 'その変更案はありません')
    if not b.get('accept'):
        p['status'] = 'rejected'
        lib.bump()
        return p
    skip = set(b.get('skip') or [])
    ok_ids = {x['id'] for x in agent_items()}
    done = []
    for i, ch in enumerate(p['changes']):
        if i in skip:
            continue
        ids = [x for x in ch.get('ids', []) if x in ok_ids]
        if ch['op'] == 'labels':
            lib.edit_labels(ids, add=ch['add'], remove=ch['remove'])
        elif ch['op'] == 'rating':
            lib.set_user(ids, {'rating': ch['rating']})
        elif ch['op'] == 'fav':
            lib.set_user(ids, {'fav': 1 if ch['fav'] else 0})
        elif ch['op'] == 'album':
            a = next((a for a in lib.albums() if a['name'] == ch['name']), None)
            aid = a['id'] if a else lib.album_create(ch['name'])
            lib.album_add(aid, ids)
        elif ch['op'] == 'smart':
            smart_act({'action': 'create', 'name': ch['name'], 'q': ch['q']})
        done.append(i)
    p['status'] = 'accepted' if len(done) == len(p['changes']) else 'partly'
    p['applied'] = done
    lib.bump()
    return p


# ---------- エクスプローラーから開く（「プログラムから開く」・右クリック） ----------
# ライブラリの外のファイルは、マイナスの番号で一時的に見せる（ライブラリには入れない。アプリを閉じれば消える）
EXT = {}          # id（マイナス）→ 行
EXT_BY_PATH = {}
OPEN = {'queue': [], 'last': 0.0}
EXT_LIMIT = 3000


def _ext_row(path, full=False):
    key = os.path.normcase(path)
    mid = EXT_BY_PATH.get(key)
    if mid is None:
        mid = EXT_BY_PATH[key] = -(len(EXT_BY_PATH) + 1)
    old = EXT.get(mid)
    if old and (not full or old.get('_full')):
        return old
    st = os.stat(path)
    if full:
        meta = media.read_meta(path, st)
    else:   # 同じフォルダのほかのもの：開くまで中は読まない（何千あっても待たせない）
        ext = os.path.splitext(path)[1].lower()
        meta = {'path': path, 'folder': os.path.dirname(path), 'name': os.path.basename(path), 'ext': ext.lstrip('.'),
                'kind': media.kind_of(path), 'size': st.st_size, 'mtime': st.st_mtime, 'taken': st.st_mtime, 'taken_src': 'file',
                'width': 0, 'height': 0, 'duration': 0, 'camera': '', 'lat': None, 'lon': None}
    row = {'added': None, 'fav': 0, 'hash': None, 'hash_key': None, 'hidden': 0, 'labels': [], 'missing': 0, 'phash': None,
           'phash_key': None, 'rating': 0, 'rotate': 0, 'sharp': None, 'taken_user': None, **meta, 'id': mid, '_full': full}
    EXT[mid] = row
    return row


def _ext_item(m):
    """画面に渡す形（compact の 1 行を名前つきにしたもの）"""
    w, h = dims(m)
    return {'id': m['id'], 'video': m['kind'] == 'video', 'taken': round(taken(m)), 'w': w, 'h': h, 'dur': round(m['duration'] or 0, 1),
            'rating': 0, 'fav': False, 'folder': m['folder'], 'name': m['name'], 'ext': m['ext'], 'size': m['size'] or 0, 'labels': [],
            'mtime': int(m['mtime'] or 0), 'camera': m['camera'] or '', 'gps': m['lat'] is not None, 'rot': 0, 'place': '',
            'fixed': False, 'hidden': False, 'priv': False, 'cap': 0, 'game': '', 'outside': True}


def open_paths(paths):
    """エクスプローラーから開かれた：最初のファイルを大きく見る。同じ時に選んで開いた 2 つ目からは数えない
    （エクスプローラーはファイルごとに別々にアプリを起動するため）"""
    paths = [os.path.abspath(p) for p in paths if os.path.isdir(p) or (os.path.isfile(p) and media.kind_of(p))]
    if not paths:
        return {'ok': False, 'error': '写真・動画のファイルではありません'}
    now = time.time()
    if now - OPEN['last'] < 2:
        OPEN['last'] = now
        return {'ok': True, 'skipped': True}
    OPEN['last'] = now
    p = paths[0]
    if os.path.isdir(p):
        req = _open_dir(p)
        if 'file' not in req:
            OPEN['queue'].append(req)
            if hooks['focus']:
                hooks['focus']()
            return {'ok': True}
        p = req['file']
    k = lib.known().get(p)
    m = lib.get(k[0]) if k else None
    if m and not m['missing']:
        if not visible([m]):
            req = {'error': '隠すフォルダの中のファイルです。「いまだけ見せる」にしてから開いてください'}
        else:
            req = {'id': m['id']}
    else:
        folder = os.path.dirname(p)
        try:
            names = sorted((n for n in os.listdir(folder) if media.kind_of(n)), key=lambda n: n.lower())
        except OSError:
            names = [os.path.basename(p)]
        i = next((j for j, n in enumerate(names) if os.path.normcase(os.path.join(folder, n)) == os.path.normcase(p)), 0)
        lo = max(0, i - EXT_LIMIT // 2)
        items = []
        for n in names[lo:lo + EXT_LIMIT]:
            fp = os.path.join(folder, n)
            try:
                items.append(_ext_item(_ext_row(fp, full=os.path.normcase(fp) == os.path.normcase(p))))
            except OSError:
                pass
        me = EXT_BY_PATH.get(os.path.normcase(p))
        req = {'id': me, 'items': items, 'folder': folder}
    OPEN['queue'].append(req)
    if hooks['focus']:
        hooks['focus']()
    return {'ok': True}


def _open_dir(d):
    """フォルダを開いた：ライブラリの中ならそのフォルダへ移る（{'dir'}）。外なら中の最初の写真を大きく見る（{'file'}）"""
    n = os.path.normcase(os.path.join(d, ''))
    if any(n.startswith(os.path.normcase(os.path.join(f, ''))) for f in lib.folders()):
        fs = private_folders()
        if fs and _under(d, fs):
            return {'error': '隠すフォルダの中です。「いまだけ見せる」にしてから開いてください'}
        return {'dir': os.path.normpath(d)}
    try:
        names = sorted((x for x in os.listdir(d) if media.kind_of(x) and os.path.isfile(os.path.join(d, x))), key=lambda x: x.lower())
    except OSError:
        names = []
    if not names:
        return {'error': 'このフォルダには写真・動画がありません（中のフォルダは見ません）'}
    return {'file': os.path.join(d, names[0])}


def filereg_conf():
    import filereg
    exts = sorted(media.PHOTO_EXTS | media.VIDEO_EXTS)
    return filereg.FileReg('Kasane', 'Kasane.Media', 'Kasane の写真・動画', os.path.join(STATIC, 'icon.ico'),
                           filereg.launch_command(ROOT, BASE, 'Kasane.exe'), exts, [('open', 'Kasane で開く', 'open')],
                           folder_verbs=[('open', 'Kasane で開く', 'open')])


def filereg_refresh():
    """前の版の形で登録してあれば、起動したときに今の形へ直す（フォルダを動かしたときは触らない）"""
    try:
        fr = filereg_conf()
        st = fr.status()
        if st['registered'] and st['old'] and not st['moved']:
            fr.register()
    except Exception as e:
        print('エクスプローラーの登録を直せませんでした:', e)


def ensure_library_folder(p):
    """p（取り込み先）が読み込むフォルダに入っていなければ足す"""
    n = os.path.normcase(os.path.join(os.path.abspath(p), ''))
    fs = lib.folders()
    if any(n.startswith(os.path.normcase(os.path.join(f, ''))) for f in fs):
        return
    fs = [f for f in fs if not os.path.normcase(os.path.join(f, '')).startswith(n)] + [os.path.abspath(p)]
    lib.set_setting('folders', fs)
    watch_refresh()


def default_import_dest():
    return lib.get_setting('import_dest') or os.path.join(os.path.expanduser('~'), 'Pictures', 'Kasane')


def import_conf(sid):
    """取り込み元（スマホ・SD カード）ごとに覚えた入れ方。初めての機器は、最後に使った入れ方"""
    c = (lib.get_setting('import_dests') or {}).get(sid) or {}
    return {'dest': c.get('dest') or default_import_dest(), 'video_dest': c.get('video_dest') or '',
            'pattern': c.get('pattern') or lib.get_setting('import_pattern') or 'month', 'saved': bool(c)}


def labels_all():
    out = {}
    for m in lib.all():
        for x in m['labels']:
            out[x] = out.get(x, 0) + 1
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body=b'', ctype='application/json; charset=utf-8', headers=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, obj, status=200):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 10 * 1024 * 1024:
            raise ApiError(413, '送る内容が大きすぎます')
        raw = self.rfile.read(n) if n else b''
        return json.loads(raw.decode('utf-8')) if raw else {}

    def _check(self, write):
        # DNS リバインディングと、ほかのサイトからの書き換えを防ぐ
        if self.headers.get('Host') not in ALLOWED_HOSTS:
            raise ApiError(403, 'forbidden')
        if write:
            origin = self.headers.get('Origin')
            if self.headers.get('X-MP') != '1' or (origin and origin.split('//', 1)[-1] not in ALLOWED_HOSTS):
                raise ApiError(403, 'forbidden')

    def _dispatch(self, write):
        try:
            self._check(write)
            url = urlparse(self.path)
            (self.route_post if write else self.route_get)(url.path, parse_qs(url.query))
        except ApiError as e:
            # 書き込みの失敗は、送られた中身を読み残しているかもしれないので、つなぎ直してもらう
            self._send(e.status, json.dumps({'error': str(e)}, ensure_ascii=False).encode('utf-8'), headers={'Connection': 'close'} if write else None)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            import traceback
            traceback.print_exc()
            try:
                self._json({'error': f'{type(e).__name__}: {e}'}, 500)
            except Exception:
                pass

    def do_GET(self):
        self._dispatch(False)

    def do_HEAD(self):
        self._dispatch(False)

    def do_POST(self):
        self._dispatch(True)

    def _private(self, b):
        """隠すフォルダ：add（足す）・remove（外す）・show（いまだけ見せる）・hide（また隠す）・pin（暗証番号を決める・消す）・hello（Windows Hello を使う・やめる）"""
        a = b.get('action')
        c = priv_conf()
        locked = c['pin'] and not PRIV['shown']
        if a == 'add':
            p = (b.get('path') or '').strip()
            if not p and hooks['pick_folder']:
                p = hooks['pick_folder']() or ''
            if not p:
                return priv_status()
            p = os.path.abspath(p)
            if not _under(p, c['folders']):
                c['folders'] = [f for f in c['folders'] if not _under(f, [p])] + [p]   # 中のフォルダは外側にまとめる
                lib.set_setting('private', c)
                lib.bump(data=False)
                # 前に作ったサムネイルを消す（ファイルと、画面のキャッシュ）
                thumbs.purge(THUMBS, [m['id'] for m in lib.all() if _under(m['folder'], [p])])
                if hooks['clear_cache']:
                    try:
                        hooks['clear_cache']()
                    except Exception as e:
                        print('キャッシュを消せませんでした:', e)
        elif a == 'remove':
            if locked:
                raise ApiError(403, '先に「見せる」で暗証番号を入れてください')
            c['folders'] = [f for f in c['folders'] if f != b.get('path')]
            lib.set_setting('private', c)
            lib.bump(data=False)
        elif a == 'show' and b.get('hello'):   # Windows Hello で確かめて見せる（だめなら画面のほうで暗証番号を聞く）
            if not c['hello']:
                raise ApiError(400, 'Windows Hello は使わない設定です')
            ok, why = hello.verify('Kasane：隠したフォルダを見せます', HWND['h'])
            if not ok:
                raise ApiError(403, why or '確かめられませんでした')
            PRIV['shown'] = True
            lib.bump(data=False)
        elif a == 'show':
            if c['pin'] and not hmac.compare_digest(_pin_hash(b.get('pin') or '', c['salt']), c['pin']):
                time.sleep(1)
                raise ApiError(403, '暗証番号が違います')
            PRIV['shown'] = True
            lib.bump(data=False)
        elif a == 'hide':
            priv_hide()
        elif a == 'panic':   # あわてて隠す：隠して、最小化（スマホで開いているのも閉じる）
            priv_hide()
            MSESS.clear()
            if b.get('minimize', True):   # 自分で押したとき（Esc 2 回・Pause）はテレビもやめる。さわらない・切り替えの自動では止めない
                DLNA_OPEN['until'] = 0.0
            if b.get('minimize', True) and hooks['minimize']:
                try:
                    hooks['minimize']()
                except Exception as e:
                    print('最小化できませんでした:', e)
        elif a == 'dlna_open':   # テレビ（DLNA）にも、決めた時間だけ隠したもの・非表示を見せる。PC で確かめてから
            if c['pin'] and not PRIV['shown'] and not hmac.compare_digest(_pin_hash(str(b.get('pin') or ''), c['salt']), c['pin']):
                time.sleep(1)
                raise ApiError(403, '先に「いまだけ見せる」で確かめてください' if not b.get('pin') else '暗証番号が違います')
            if not LAN.conf().get('dlna'):
                raise ApiError(400, '先に「スマホで見る」で DLNA をオンにしてください')
            mins = int(b.get('minutes') or 30)
            if mins not in (30, 60, 120):
                raise ApiError(400, '時間が違います')
            DLNA_OPEN['until'] = time.time() + mins * 60
        elif a == 'dlna_close':
            DLNA_OPEN['until'] = 0.0
        elif a == 'hello':
            if locked:
                raise ApiError(403, '先に「見せる」で確かめてください')
            on = bool(b.get('on'))
            if on:
                if not c['pin']:
                    raise ApiError(400, '先に暗証番号を決めてください（Windows Hello が使えないときに使います）')
                can, why = hello.available()
                if not can:
                    raise ApiError(400, why)
                ok, why = hello.verify('Kasane：隠すフォルダで Windows Hello を使います', HWND['h'])
                if not ok:
                    raise ApiError(403, why or '確かめられませんでした')
            c['hello'] = on
            lib.set_setting('private', c)
        elif a == 'auto':
            if locked:
                raise ApiError(403, '先に「見せる」で確かめてください')
            au = b.get('auto') or {}
            c['auto'] = {'idle': max(0, min(240, int(au.get('idle', c['auto']['idle']) or 0))),
                         'minimize': bool(au.get('minimize', c['auto']['minimize'])), 'blur': bool(au.get('blur', c['auto']['blur']))}
            lib.set_setting('private', c)
        elif a == 'pin':
            if locked:
                raise ApiError(403, '先に「見せる」で暗証番号を入れてください')
            if c['pin'] and not hmac.compare_digest(_pin_hash(str(b.get('old') or ''), c['salt']), c['pin']):   # 変える・消すのは、いまの暗証番号を知っている人だけ
                time.sleep(1)
                raise ApiError(403, 'いまの暗証番号が違います')
            pin = str(b.get('pin') or '').strip()
            if pin and not (4 <= len(pin) <= 32):
                raise ApiError(400, '暗証番号は 4〜32 文字にしてください')
            c['salt'] = secrets.token_hex(16) if pin else ''
            c['pin'] = _pin_hash(pin, c['salt']) if pin else ''
            if not pin:
                c['hello'] = False
                if LAN.conf()['priv']:
                    LAN.set({'priv': False})
            lib.set_setting('private', c)
        else:
            raise ApiError(400, 'action が違います')
        return priv_status()

    def _media(self, mid):
        if int(mid) < 0:   # エクスプローラーから開いた、ライブラリの外のファイル
            m = EXT.get(int(mid))
            if not m:
                raise ApiError(404, '見つかりません')
            if not m['_full']:
                m = _ext_row(m['path'], full=True)
            return m
        m = lib.get(mid)
        if not m or not visible([m]):   # 隠しているフォルダの中のものは出さない
            raise ApiError(404, '見つかりません')
        return m

    def _file(self, path, ctype, cache=None, extra=None):
        """ファイルを返す（動画の途中から読めるように Range にも答える）"""
        if not os.path.isfile(path):
            raise ApiError(404, 'ファイルが見つかりません')
        size = os.path.getsize(path)
        start, end, status = 0, size - 1, 200
        rng = self.headers.get('Range')
        if rng:
            m = re.fullmatch(r'bytes=(\d*)-(\d*)', rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                return self._send(416, headers={'Content-Range': f'bytes */{size}'})
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                return self._send(416, headers={'Content-Range': f'bytes */{size}'})
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(length))
        if cache:
            self.send_header('Cache-Control', cache)
        if status == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(path, 'rb') as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---------- 見る ----------
    def route_get(self, path, q):
        arg = lambda k, d='': (q.get(k) or [d])[0]
        if path == '/':
            path = '/static/index.html'
        if path.startswith('/static/'):
            fn = os.path.normpath(os.path.join(STATIC, path[len('/static/'):]))
            if not fn.startswith(STATIC + os.sep):
                raise ApiError(404, 'not found')
            ctype = mimetypes.guess_type(fn)[0] or 'application/octet-stream'
            if ctype.startswith('text/') or ctype.endswith('javascript'):
                ctype += '; charset=utf-8'
            return self._file(fn, ctype, 'no-cache')
        if path == '/api/status':
            return self._json({'version': VERSION, 'watch': {'on': watch_on(), 'watching': WATCH.watching() if WATCH else 0}, 'drop': DROPPED['n'], 'app': bool(hooks['drag_files']), 'folders': shown_roots()[0], 'folders_hidden': shown_roots()[1], 'scan': media.STATE, 'thumbs': thumbs.status(),
                               'ver': lib.version, 'pick': bool(hooks['pick_folder']), 'export': export.STATE,
                               'import': {k: v for k, v in importer.STATE.items()}, 'similar': similar.STATE,
                               'cut': videocut.STATE, 'proposals': sum(p['status'] == 'pending' for p in PROPOSALS),
                               'priv': PRIV['shown'], 'open': bool(OPEN['queue']), 'data': DATA})
        if path == '/api/media':
            return self._json(compact())
        if path == '/api/wallpaper':
            return self._json(WALL.status())
        if path == '/api/cast':
            return self._json(CAST.status())
        if path == '/obs':   # 配信（OBS）のブラウザソース用のスライドショー
            return self._file(os.path.join(STATIC, 'obs.html'), 'text/html; charset=utf-8', 'no-cache')
        if path == '/api/obs/list':
            return self._json({'items': obs_items({k: v[-1] for k, v in q.items()}), 'ver': lib.version})
        if path == '/api/desk/mons':   # アイコンの後ろの窓（desk.py・desk.html）
            return self._json(WALL.desk_mons())
        if path == '/api/desk/now':
            return self._json(WALL.desk_now(arg('mon', '')))
        m = re.fullmatch(r'/api/desk/img/([\w.]+)', path)
        if m:
            p = WALL.desk_file(m.group(1))
            if not p:
                raise ApiError(404, 'ありません')
            return self._file(p, 'image/jpeg', 'max-age=86400, immutable')
        if path == '/api/backup':
            return self._json(backup_status())
        if path == '/api/tray':
            return self._json({'close': bool(lib.get_setting('tray_close', True))})
        if path == '/api/autostart':
            import autostart
            return self._json({**autostart.status(), 'minimized': bool(lib.get_setting('autostart_minimized', False))})
        if path == '/api/filereg':
            return self._json(filereg_conf().status())
        m = re.fullmatch(r'/api/media/(-?\d+)', path)
        if m:
            d = {**self._media(m.group(1))}
            d.pop('_full', None)
            d['playable'] = ('.' + d['ext']) in media.PLAYABLE
            d['preview'] = ('.' + d['ext']) in media.NEEDS_PREVIEW
            d['place'] = geo.label(d['lat'], d['lon']) if d['lat'] is not None else ''
            d['width'], d['height'] = dims(d)
            d.pop('phash', None)
            return self._json(d)
        m = re.fullmatch(r'/(thumb|preview)/(-?\d+)', path)
        if m:
            d = self._media(m.group(2))
            kind = 't' if m.group(1) == 'thumb' else 'p'
            if is_priv(d) or d['id'] < 0:   # ライブラリの外のものも、作り置きしない   # 隠すフォルダの中：ファイルにもブラウザのキャッシュにも残さない
                b = thumbs.jpeg(d, kind)
                if not b:
                    raise ApiError(404, 'サムネイルを作れませんでした')
                return self._send(200, b, 'image/jpeg', {'Cache-Control': 'no-store'})
            p = thumbs.get(THUMBS, d, kind)
            if not p:
                raise ApiError(404, 'サムネイルを作れませんでした')
            return self._file(p, 'image/jpeg', 'max-age=31536000, immutable')
        m = re.fullmatch(r'/file/(-?\d+)', path)
        if m:
            d = self._media(m.group(1))
            ctype = (VIDEO_TYPES if d['kind'] == 'video' else IMAGE_TYPES).get(d['ext'], 'application/octet-stream')
            return self._file(d['path'], ctype, 'no-store' if is_priv(d) else 'max-age=3600')
        if path == '/api/labels':
            return self._json({'labels': labels_all()})
        if path == '/api/dups':
            return self._json(dups.STATE)
        if path == '/api/similar':
            # 前に調べたことがあれば（指紋が DB にあれば）、増えた分だけ裏で調べ足す
            if not similar.STATE['running'] and similar.pending(lib) and (similar.STATE['ran'] or similar.has_any(lib)):
                similar.start(lib, THUMBS, is_priv)
            st = dict(similar.STATE)
            st['ran'] = st['ran'] or similar.has_any(lib)
            st['groups'] = similar.groups(lib, arg('level', '2')) if not st['running'] else []
            return self._json(st)
        if path == '/api/export':
            return self._json(export.STATE)
        if path == '/api/import/sources':
            r = importer.sources()
            for x in r['list']:
                x['conf'] = import_conf(x['id'])
            return self._json({**r, 'dest': default_import_dest(), 'pattern': lib.get_setting('import_pattern') or 'month'})
        if path == '/api/import':
            return self._json(importer.STATE)
        if path == '/api/lan':
            return self._json(LAN.status())
        if path == '/api/private':
            return self._json(priv_status())
        if path == '/api/hello':   # Windows Hello が使えるか（確認画面は出さない）
            can, why = hello.available()
            return self._json({'available': can, 'why': why})
        if path == '/api/cut':
            return self._json({**videocut.STATE, 'available': videocut.available()})
        if path == '/api/proposals':
            return self._json({'proposals': [p for p in PROPOSALS if p['status'] == 'pending']})
        if path == '/api/mcp/http':
            return self._json(MCP_HTTP.status())
        if path == '/api/mcp':
            import mcp_setup
            return self._json({**mcp_setup.status(), 'images': bool((lib.get_setting('agent') or {}).get('images'))})
        if path.startswith('/api/agent/'):
            return self._agent_get(path[len('/api/agent/'):], arg)
        raise ApiError(404, 'not found')

    def _agent_get(self, what, arg):
        """Claude（MCP）から読むところ。非表示・隠すフォルダのものは、見せているときも出さない"""
        items = agent_items()
        if what == 'overview':
            from collections import Counter
            from datetime import datetime
            years = Counter(datetime.fromtimestamp(x['taken']).year for x in items)
            labels = Counter(l for x in items for l in x['labels'])
            places = Counter(x['place'] for x in items if x['place'])
            games = Counter(x['game'] for x in items if x['game'])
            vis = {x['id'] for x in items}
            return self._json({'total': len(items), 'photos': sum(not x['video'] for x in items), 'videos': sum(x['video'] for x in items),
                               'screenshots': sum(x['cap'] == 1 for x in items), 'game_clips': sum(x['cap'] == 2 for x in items),
                               'favorites': sum(x['fav'] for x in items), 'years': dict(sorted(years.items())),
                               'labels': dict(labels.most_common(100)), 'places': dict(places.most_common(50)), 'games': dict(games.most_common(50)),
                               'albums': [{'name': a['name'], 'count': len([i for i in a['items'] if i in vis])} for a in lib.albums()],
                               'smart_albums': [{'name': x['name'], 'condition': x['q']} for x in smart_albums()]})
        if what == 'search':
            f = search.make_filter(arg('q'))
            hit = [x for x in items if f(x)]
            sort = arg('sort', 'new')
            key = {'new': lambda x: -x['taken'], 'old': lambda x: x['taken'], 'rating': lambda x: (-x['rating'], -x['taken']),
                   'blurry': lambda x: (x['sharp'] if x['sharp'] is not None else 1e9), 'sharp': lambda x: -(x['sharp'] or 0),
                   'size': lambda x: -x['size']}.get(sort, lambda x: -x['taken'])
            hit.sort(key=key)
            off, lim = max(0, int(arg('offset', '0') or 0)), max(1, min(500, int(arg('limit', '50') or 50)))
            albums = lib.albums()
            return self._json({'total': len(hit), 'offset': off, 'items': [agent_public(x, albums) for x in hit[off:off + lim]]})
        if what == 'media':
            want = [int(i) for i in arg('ids').split(',') if i.strip().isdigit()][:500]
            by = {x['id']: x for x in items}
            albums = lib.albums()
            return self._json({'items': [agent_public(by[i], albums) for i in want if i in by], 'missing': [i for i in want if i not in by]})
        m = re.fullmatch(r'thumb/(\d+)', what)
        if m:
            if not (lib.get_setting('agent') or {}).get('images'):
                raise ApiError(403, '写真を見せる設定がオフです（Kasane の設定 →「Claude から操作」でオンにできます）')
            mid = int(m.group(1))
            if mid not in {x['id'] for x in items}:
                raise ApiError(404, '見つかりません')
            b = thumbs.jpeg(lib.get(mid), 't')   # ファイルには残さない
            if not b:
                raise ApiError(404, 'サムネイルを作れませんでした')
            return self._send(200, b, 'image/jpeg', {'Cache-Control': 'no-store'})
        m = re.fullmatch(r'proposal/(\d+)', what)
        if m:
            p = next((p for p in PROPOSALS if p['id'] == int(m.group(1))), None)
            if not p:
                raise ApiError(404, 'その変更案はありません')
            return self._json({'id': p['id'], 'status': p['status'], 'applied': p.get('applied')})
        raise ApiError(404, 'not found')

    # ---------- 変える ----------
    def route_post(self, path, q):
        b = self._body()
        ids = lambda: list(dict.fromkeys(int(i) for i in (b.get('ids') or []) if str(i).isdigit()))[:100000]   # 同じものは 1 つに
        if path == '/api/focus':
            if hooks['focus']:
                hooks['focus']()
            return self._json({'ok': True})
        if path == '/api/relocate':   # 場所を付け替える（別の PC に移した・ドライブの文字が変わった）
            old = str(b.get('old') or '').strip()
            if not old or not any(os.path.normcase(old) == os.path.normcase(f) for f in lib.folders()):
                raise ApiError(400, '付け替える前の場所は、読み込むフォルダから選んでください')
            new = str(b.get('new') or '').strip()
            if not new:
                if not hooks['pick_folder']:
                    raise ApiError(400, '新しい場所を入れてください')
                new = hooks['pick_folder']() or ''
                if not new:
                    return self._json({'ok': False})
            new = os.path.abspath(new)
            if not os.path.isdir(new):
                raise ApiError(400, '新しい場所のフォルダが見つかりません')
            if os.path.normcase(new) == os.path.normcase(old):
                raise ApiError(400, '前と同じ場所です')
            if media.STATE.get('running'):
                raise ApiError(409, 'いま読み込んでいるところです。終わってからもう一度押してください')
            r = lib.relocate(old, new, dry=bool(b.get('dry')))
            if not b.get('dry'):
                fs, seen = [], set()
                for f in lib.folders():   # 新しい場所をもう足していたら 1 つに
                    if os.path.normcase(f) not in seen:
                        seen.add(os.path.normcase(f))
                        fs.append(f)
                lib.set_setting('folders', fs)
                start_scan()
                watch_refresh()
            return self._json({'ok': True, 'new': new, **r})
        if path == '/api/folders/add':
            p = (b.get('path') or '').strip()
            if not p:
                if not hooks['pick_folder']:
                    raise ApiError(400, 'フォルダの場所を入れてください')
                p = hooks['pick_folder']() or ''
                if not p:
                    return self._json({'ok': False, 'folders': shown_roots()[0]})
            p = os.path.abspath(p)
            if not os.path.isdir(p):
                raise ApiError(400, 'そのフォルダは見つかりません')
            fs = lib.folders()
            n = os.path.normcase(os.path.join(p, ''))
            if any(n.startswith(os.path.normcase(os.path.join(f, ''))) for f in fs):
                raise ApiError(400, 'もう読み込むフォルダに入っています')
            fs = [f for f in fs if not os.path.normcase(os.path.join(f, '')).startswith(n)] + [p]   # 中のフォルダは外側にまとめる
            lib.set_setting('folders', fs)
            start_scan()
            watch_refresh()
            return self._json({'ok': True, 'folders': shown_roots()[0]})
        if path == '/api/folders/remove':
            p = b.get('path') or ''
            lib.set_setting('folders', [f for f in lib.folders() if f != p])
            start_scan()   # 外したフォルダの写真・動画はライブラリから外す（ファイルはそのまま）
            watch_refresh()
            return self._json({'ok': True, 'folders': shown_roots()[0]})
        if path == '/api/watch':
            lib.set_setting('watch', bool(b.get('on')))
            watch_refresh()
            return self._json({'on': watch_on(), 'watching': WATCH.watching() if WATCH else 0})
        if path == '/api/scan':
            return self._json({'ok': start_scan()})
        if path == '/api/rate':
            lib.set_user(ids(), {'rating': max(0, min(5, int(b.get('rating') or 0)))})
            return self._json({'ok': True})
        if path == '/api/private':
            r = self._private(b)
            WALL.wake.set()   # 背景にしている写真を隠したら、すぐ替える
            return self._json(r)
        if path == '/api/wallpaper':
            try:
                return self._json(WALL.set(b))
            except ValueError as e:
                raise ApiError(400, str(e))
        if path == '/api/desk/skip':
            WALL.desk_skip(str(b.get('mon') or ''))
            return self._json({'ok': True})
        if path == '/api/desk/hello':
            WALL.desk_hello(str(b.get('mon') or ''), b)
            return self._json({'ok': True})
        if path == '/api/backup':
            # 設定（dest・dest_video・dest_other・removed・priv・when・at・others・folder/on・extra_add・extra_remove）
            # action：pick（フォルダを選ぶ。key で dest・dest_video・dest_other・extra）・start・cancel
            a = b.get('action')
            if a == 'cancel':
                backup.STATE['cancel'] = True
                return self._json(backup_status())
            c = backup_conf()
            if a == 'pick':
                if not hooks['pick_folder']:
                    raise ApiError(400, 'ブラウザで開いているときは、フォルダの場所を入れてください')
                key = b.get('key') or 'dest'
                if key not in ('dest', 'dest_video', 'dest_other', 'extra'):
                    raise ApiError(400, 'key')
                p = hooks['pick_folder']()
                if not p:
                    return self._json(backup_status())
                b = {**b, ('extra_add' if key == 'extra' else key): p}
            try:
                for k in ('dest', 'dest_video', 'dest_other'):
                    if k in b:
                        backup_set_dest(c, k, b[k])
                if 'extra_add' in b:
                    backup_add_extra(c, b['extra_add'])
            except ValueError as e:
                raise ApiError(400, str(e))
            if 'extra_remove' in b:
                c['extra'] = [p for p in (c.get('extra') or []) if _nc(p) != _nc(str(b['extra_remove']))]
            if 'others' in b:
                c['others'] = bool(b['others'])
            if 'mirror' in b:   # 前の形（True＝「_消したもの」へ）
                c['removed'] = 'trash' if b['mirror'] else 'keep'
            if 'auto' in b:     # 前の形（True＝1 日 1 回）
                c['when'] = 'daily' if b['auto'] else 'off'
            if 'removed' in b:
                if b['removed'] not in ('keep', 'trash', 'delete'):
                    raise ApiError(400, 'removed')
                c['removed'] = b['removed']
            if 'when' in b:
                if b['when'] not in BK_WHEN:
                    raise ApiError(400, 'when')
                c['when'] = b['when']
            if 'at' in b:
                import re as _re
                m = _re.fullmatch(r'(\d{1,2}):(\d{2})', str(b['at']).strip())
                if not m or int(m[1]) > 23 or int(m[2]) > 59:
                    raise ApiError(400, '時刻は 3:00 のように入れてください')
                c['at'] = f'{int(m[1]):02d}:{m[2]}'
            if 'priv' in b:
                if not PRIV['shown']:
                    raise ApiError(403, '隠すフォルダを見せているときに変えてください')
                c['priv'] = bool(b['priv'])
            if 'folder' in b:   # {folder, on}：読み込むフォルダをバックアップに入れる・外す（隠しているフォルダは変えられない）
                f = _nc(str(b['folder']))
                if f not in {_nc(r) for r in shown_roots()[0]}:
                    raise ApiError(400, '読み込んでいるフォルダではありません')
                sk = [p for p in (c.get('skip') or []) if _nc(p) != f]
                if not b.get('on'):
                    sk.append(str(b['folder']))
                c['skip'] = sk
            lib.set_setting('backup', c)
            if a == 'start':
                try:
                    if not backup_start():
                        raise ApiError(409, 'もうバックアップしています')
                except ValueError as e:
                    raise ApiError(400, str(e))
            return self._json(backup_status())
        if path == '/api/tray':   # ✕ で閉じたらタスクトレイにしまう
            if 'close' in b:
                lib.set_setting('tray_close', bool(b['close']))
            return self._json({'close': bool(lib.get_setting('tray_close', True))})
        if path == '/api/autostart':
            import autostart
            if 'minimized' in b:
                lib.set_setting('autostart_minimized', bool(b['minimized']))
            try:
                st = autostart.set_on(bool(b['on'])) if 'on' in b else autostart.status()
            except Exception as e:
                raise ApiError(500, f'スタートアップに登録できませんでした：{e}')
            return self._json({**st, 'minimized': bool(lib.get_setting('autostart_minimized', False))})
        if path == '/api/window':   # 窓の全画面 {full: true・false・null（切り替え）}。アプリの窓がないとき（ブラウザ）は full: null で、画面のほうで全画面にする
            if not hooks['fullscreen']:
                return self._json({'full': None})
            on = b.get('full')
            return self._json({'full': hooks['fullscreen'](None if on is None else bool(on))})
        if path == '/api/smart':
            return self._json(smart_act(b))
        if path == '/api/agent/propose':
            return self._json(propose(b))
        if path == '/api/proposals/decide':
            return self._json(decide(b))
        if path == '/api/agent/settings':
            c = lib.get_setting('agent') or {}
            if 'images' in b:
                c['images'] = bool(b['images'])
            lib.set_setting('agent', c)
            return self._json({'images': bool(c.get('images'))})
        if path == '/api/mcp/http':
            # 設定の「ほかの AI から使う（HTTP）」：開く・閉じる・場所を変える・トークンを作り直す
            return self._json(MCP_HTTP.set(b))
        if path == '/api/mcp/register':
            import mcp_setup
            try:
                if b.get('target') == 'desktop':
                    mcp_setup.desktop_set(bool(b.get('on')))
                elif b.get('target') == 'code':
                    mcp_setup.code_set(bool(b.get('on')))
                else:
                    raise ApiError(400, 'target は desktop か code')
            except RuntimeError as e:
                raise ApiError(400, str(e))
            return self._json(mcp_setup.status())
        if path == '/api/cut':
            m = self._media(b.get('id') or 0)
            if m['id'] < 0:
                raise ApiError(400, 'ライブラリの外のファイルは切り出せません')
            if m['kind'] != 'video':
                raise ApiError(400, '動画ではありません')
            if not videocut.available():
                raise ApiError(400, 'この PC では切り出せません（Windows の動画編集の部品がありません）')
            st, en = float(b.get('start') or 0), float(b.get('end') or 0)
            if not (0 <= st < en):
                raise ApiError(400, '始めと終わりを決めてください')

            def done(dst, src=m, st=st):
                row = media.read_meta(dst, os.stat(dst))
                lib.upsert([row])
                k = lib.known().get(dst)
                if k:
                    lib.set_user([k[0]], {'taken_user': taken(src) + st})   # 撮った日は元の動画の、切り出したところの時刻
                    if src['labels']:
                        lib.edit_labels([k[0]], add=src['labels'])
                    if src['rotate']:
                        lib.set_user([k[0]], {'rotate': src['rotate']})
                    videocut.STATE['new_id'] = k[0]
            try:
                ok = videocut.start(m, st, en, done)
            except ValueError as e:
                raise ApiError(400, str(e))
            if not ok:
                raise ApiError(409, 'ほかの動画を切り出しています')
            return self._json({'ok': True})
        if path == '/api/cut/cancel':
            videocut.cancel()
            return self._json({'ok': True})
        if path == '/api/hide':
            lib.set_user(ids(), {'hidden': 1 if b.get('hidden') else 0})
            WALL.wake.set()
            return self._json({'ok': True})
        if path == '/api/fav':
            lib.set_user(ids(), {'fav': 1 if b.get('fav') else 0})
            return self._json({'ok': True})
        if path == '/api/labels':
            clean = lambda xs: [str(x).strip()[:40] for x in xs or [] if str(x).strip()]
            if b.get('rename'):
                old, new = (str(x).strip()[:40] for x in b['rename'][:2])
                changed = lib.edit_labels(lib.ids_with_label(old), rename={old: new}) if old and new else []
            elif b.get('delete'):
                changed = lib.edit_labels(lib.ids_with_label(str(b['delete'])), remove=[str(b['delete'])])
            else:
                changed = lib.edit_labels(ids(), add=clean(b.get('add')), remove=[str(x) for x in b.get('remove') or []])
            return self._json({'changed': changed, 'labels': labels_all()})
        if path == '/api/trash':
            # ごみ箱へ（ごみ箱から戻せる）。permanent なら完全に消す。
            # ごみ箱がないドライブ（USB メモリ・NAS など）のものは消さずに nobin で返す（画面で聞いてから permanent で）
            import trash
            perm = b.get('permanent') is True
            done, done_ids, nobin, errors = [], [], [], []
            for m in lib.many(ids()):
                try:
                    trash.remove(m['path'], perm)
                    done.append(m['path']); done_ids.append(m['id'])
                except trash.NoBin:
                    nobin.append(m['id'])
                except OSError as e:
                    errors.append(f"{m['name']}：{e}")
            lib.remove_paths(done)
            return self._json({'done': len(done), 'ids': done_ids, 'nobin': nobin, 'errors': errors})
        if path == '/api/reveal':
            if b.get('export'):   # 書き出したもの
                p = export.STATE.get('dest') or ''
                if p and os.path.exists(p):
                    subprocess.Popen(['explorer', '/select,', os.path.normpath(p)] if os.path.isfile(p) else ['explorer', os.path.normpath(p)])
                return self._json({'ok': True})
            m = self._media(b.get('id') or 0)
            subprocess.Popen(['explorer', '/select,', os.path.normpath(m['path'])])
            return self._json({'ok': True})
        if path == '/api/open-files':   # 2 つ目に起動された Kasane から（エクスプローラーで開いたファイル）
            return self._json(open_paths([str(x) for x in (b.get('paths') or [])][:50]))
        if path == '/api/open-files/take':
            q_, OPEN['queue'] = OPEN['queue'], []
            return self._json({'requests': q_})
        if path == '/api/filereg':
            fr = filereg_conf()
            return self._json(fr.register(b.get('folders')) if b.get('on') else fr.unregister())
        if path == '/api/open':
            m = self._media(b.get('id') or 0)
            os.startfile(m['path'])   # 既定のアプリで開く（画面で流せない動画など）
            return self._json({'ok': True})
        if path == '/api/dups/start':
            return self._json({'ok': dups.start(lib)})
        if path == '/api/rotate':
            # Kasane の中だけで回す（元のファイルは変えない）。by：90（右へ）・-90（左へ）
            by = int(b.get('by') or 90)
            for m in lib.many(ids()):
                if m['kind'] == 'photo':
                    lib.set_user([m['id']], {'rotate': (int(m['rotate'] or 0) + by) % 360})
            return self._json({'ok': True})
        if path == '/api/taken':
            # 撮った日を直す（Kasane の中だけ）。mode：set（全部この日時）・shift（1 枚目をこの日時にして、ほかも同じだけずらす）・reset（元に戻す）
            ms = sorted(lib.many(ids()), key=taken)
            mode = b.get('mode')
            if mode == 'reset':
                lib.set_user([m['id'] for m in ms], {'taken_user': None})
            elif ms and mode in ('set', 'shift'):
                ts = float(b.get('ts') or 0)
                if not 0 < ts < 4102444800:
                    raise ApiError(400, '日時が正しくありません')
                diff = ts - taken(ms[0])
                for m in ms:
                    lib.set_user([m['id']], {'taken_user': ts if mode == 'set' else taken(m) + diff})
            return self._json({'ok': True})
        if path == '/api/albums':
            # アルバム：create・rename・delete・add・remove・order・cover
            act, aid = b.get('action'), int(b.get('id') or 0)
            if act == 'create':
                name = str(b.get('name') or '').strip()[:60] or '新しいアルバム'
                aid = lib.album_create(name)
                if ids():
                    lib.album_add(aid, ids())
                return self._json({'id': aid, 'albums': lib.albums()})
            if not any(a['id'] == aid for a in lib.albums()):
                raise ApiError(404, 'アルバムが見つかりません')
            if act == 'rename':
                lib.album_update(aid, name=str(b.get('name') or '').strip()[:60] or '新しいアルバム')
            elif act == 'delete':
                lib.album_delete(aid)
            elif act == 'add':
                return self._json({'added': lib.album_add(aid, ids()), 'albums': lib.albums()})
            elif act == 'remove':
                lib.album_remove(aid, ids())
            elif act == 'order':
                lib.album_order(aid, ids())
            elif act == 'cover':
                lib.album_update(aid, cover=(ids() or [0])[0])
            else:
                raise ApiError(400, 'unknown action')
            return self._json({'albums': lib.albums()})
        if path == '/api/similar/start':
            return self._json({'ok': similar.start(lib, THUMBS, is_priv)})
        if path == '/api/export/start':
            ms = lib.many(ids())
            if not ms:
                raise ApiError(400, '書き出すものを選んでください')
            as_zip = bool(b.get('zip', True))
            dest = (b.get('dest') or '').strip()
            if not dest:
                stamp = time.strftime('%Y%m%d-%H%M')
                if as_zip and hooks['save_file']:
                    dest = hooks['save_file'](f'Kasane-{stamp}.zip') or ''
                elif not as_zip and hooks['pick_folder']:
                    dest = hooks['pick_folder']() or ''
                    dest = os.path.join(dest, f'Kasane-{stamp}') if dest else ''
                elif not hooks['pick_folder']:   # 開発用（ブラウザ）：ダウンロードへ
                    dest = os.path.join(os.path.expanduser('~'), 'Downloads', f'Kasane-{stamp}' + ('.zip' if as_zip else ''))
                if not dest:
                    return self._json({'ok': False})
            if as_zip and not dest.lower().endswith('.zip'):
                dest += '.zip'
            ok = export.start(ms, os.path.abspath(dest), size=max(0, int(b.get('size') or 0)), strip_gps=bool(b.get('strip_gps', True)), as_zip=as_zip)
            return self._json({'ok': ok, 'dest': dest})
        if path == '/api/export/cancel':
            export.STATE['cancel'] = True
            return self._json({'ok': True})
        if path == '/api/import/scan':
            return self._json({'ok': importer.scan(lib, str(b.get('source') or ''))})
        if path == '/api/import/start':
            dest = (b.get('dest') or '').strip() or default_import_dest()
            if b.get('pick') and hooks['pick_folder']:
                dest = hooks['pick_folder']() or ''
                if not dest:
                    return self._json({'ok': False})
            dest = os.path.abspath(dest)
            vdest = os.path.abspath(str(b['video_dest']).strip()) if str(b.get('video_dest') or '').strip() else ''
            if vdest and os.path.normcase(vdest) == os.path.normcase(dest):
                vdest = ''
            pattern = b.get('pattern') if b.get('pattern') in importer.PATTERNS else 'month'
            lib.set_setting('import_dest', dest)
            lib.set_setting('import_pattern', pattern)
            src = importer.planned_source()
            if src:   # この機器の入れ方として覚える
                ds = dict(lib.get_setting('import_dests') or {})
                ds[src['id']] = {'dest': dest, 'video_dest': vdest, 'pattern': pattern, 'label': src['label']}
                lib.set_setting('import_dests', ds)
            ensure_library_folder(dest)
            if vdest:
                ensure_library_folder(vdest)
            return self._json({'ok': importer.start(lib, dest, pattern, on_done=start_scan, video_dest=vdest), 'dest': dest, 'video_dest': vdest})
        if path == '/api/cast/discover':
            try:
                return self._json({'devices': CAST.discover()})
            except Exception as e:
                raise ApiError(502, f'テレビを探せませんでした（{e}）')
        if path == '/api/cast/connect':
            CAST.connect(b.get('device') or {})
            if b.get('id') is not None:
                CAST.show(b['id'])
            return self._json(CAST.status())
        if path == '/api/cast/show':
            CAST.show(b.get('id'))
            return self._json(CAST.status())
        if path == '/api/cast/control':
            CAST.control(str(b.get('action') or '').upper(), b.get('value'))
            return self._json(CAST.status())
        if path == '/api/cast/disconnect':
            CAST.disconnect()
            return self._json(CAST.status())
        if path == '/api/test/drop' and os.environ.get('KASANE_DRAG_FAKE'):
            return self._json({'ok': dropped([str(x) for x in b.get('paths') or []])})
        if path == '/api/import/add-folders':   # 落としたフォルダを、コピーせずに読み込むフォルダに足す
            dirs = [d for d in importer.DROP['paths'] if os.path.isdir(d)]
            if not dirs:
                raise ApiError(400, '足せるフォルダがありません')
            for d in dirs:
                ensure_library_folder(d)
            importer.DROP.update(paths=[])
            start_scan()
            return self._json({'ok': True, 'folders': shown_roots()[0]})
        if path in ('/api/drag-out', '/api/clipboard-files'):
            # 写真・動画のファイルを外へ（ドラッグ・コピー）。ライブラリにあるものだけ
            hook = hooks['drag_files' if path == '/api/drag-out' else 'clipboard_files']
            if not hook:
                return self._json({'ok': False})   # ブラウザで開いているとき
            out = []
            for i in ids()[:5000]:
                m = lib.get(i)
                if m and not m.get('missing') and os.path.isfile(m['path']) and (PRIV['shown'] or not is_priv(m)):
                    out.append(m['path'])
            if out:
                hook(out)
            return self._json({'ok': bool(out), 'n': len(out)})
        if path == '/api/import/pick':
            # 取り込み先を選ぶだけ
            p = hooks['pick_folder']() if hooks['pick_folder'] else ''
            return self._json({'dest': p or ''})
        if path == '/api/import/cancel':
            importer.STATE['cancel'] = True
            return self._json({'ok': True})
        if path == '/api/lan':
            return self._json(LAN.set(b))
        if path == '/api/lan/open':   # スマホで見る画面を PC のブラウザで開く（開くのは今の URL だけ。ほかの URL は受け取らない）
            st = LAN.status()
            if not (st['running'] and st['url']):
                raise ApiError(400, '「スマホで見る」がオンになっていません')
            if os.environ.get('KASANE_OPEN_FAKE'):   # 確かめ用：本物のブラウザは開かない
                OPENED.append(st['url']); print('OPEN_FAKE', st['url'], flush=True)
            else:
                webbrowser.open(st['url'])
            return self._json({'ok': True})
        raise ApiError(404, 'not found')


LAN_PORT = 8790


class LanView:
    """設定でオンにしたときだけ、家のネットの住所でスマホ用の「見るだけ」の画面を出す。設定は lib の lan_view：
    {on, host, port, token, scope（all・fav・albums）, albums（見せるアルバムの id）, download（元のファイルを保存できる）}
    guest：ゲスト用の QR（自分用とは別の合言葉）{on, token, scope, albums, download, until（0＝ずっと）}。
    ゲストは見るだけ（★・ラベルの変更・送る・隠したものを開くはできない）。隠したもの・ラベル・場所の名前は出さない"""
    GUEST = {'on': False, 'token': '', 'scope': 'fav', 'albums': [], 'download': False, 'until': 0}
    def __init__(self):
        self.server = None
        self.error = ''
        self.lock = threading.Lock()
        self.ssdp = None        # DLNA の「見つけてもらう」
        self.dlna_error = ''

    def conf(self):
        c = {'on': False, 'host': '', 'port': LAN_PORT, 'token': '', 'scope': 'all', 'albums': [], 'download': False, 'upload': False, 'priv': False, 'places': False, 'edit': False,
             'dlna': False, 'dlna_uuid': '',
             **(lib.get_setting('lan_view') or {})}
        c['guest'] = {**self.GUEST, **(c.get('guest') or {})}
        return c

    @staticmethod
    def guest_live(g, now=None):
        """ゲスト用の QR がいま使えるか（オン・合言葉あり・期限の前）"""
        return bool(g['on'] and g['token']) and (not g['until'] or (now or time.time()) < g['until'])

    @staticmethod
    def dlna_name():
        return f'Kasane（{socket.gethostname()}）'

    def sync_dlna(self):
        """DLNA の「見つけてもらう」を、設定と窓口に合わせて始める・止める"""
        c = self.conf()
        want = bool(self.server and c.get('dlna') and c.get('dlna_uuid'))
        cur = self.ssdp
        if cur and (not want or (cur.host, cur.port) != (c['host'], int(c['port']))):
            cur.stop()
            self.ssdp = cur = None
        if want and not cur:
            sd = dlna.Ssdp(c['host'], int(c['port']), c['dlna_uuid'])
            self.dlna_error = '' if sd.start() else sd.error
            self.ssdp = sd if sd.alive else None
        if not want:
            self.dlna_error = ''

    @staticmethod
    def addresses():
        """待てる場所：家のネット（192.168.・10.・172.16〜31.）と Tailscale（100.64〜127.）"""
        ips = set()
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ips.add(info[4][0])
        except OSError:
            pass
        out = []
        for ip in sorted(ips):
            a, b = (int(x) for x in ip.split('.')[:2])
            if a == 192 and b == 168 or a == 10 or a == 172 and 16 <= b <= 31:
                out.append({'host': ip, 'label': f'家のネット（{ip}）'})
            elif a == 100 and 64 <= b <= 127:
                out.append({'host': ip, 'label': f'Tailscale（{ip}）'})
        if os.environ.get('KASANE_LAN_LOOPBACK'):   # 確かめ用（ファイアウォールの確認を出さない）
            out.insert(0, {'host': '127.0.0.1', 'label': '確かめ用（127.0.0.1）'})
        return out

    def status(self):
        c = self.conf()
        url = f"http://{c['host']}:{c['port']}/m?k={c['token']}" if c['host'] and c['token'] else ''
        g = c['guest']
        gurl = f"http://{c['host']}:{c['port']}/m?k={g['token']}" if c['host'] and g['token'] and g['on'] else ''
        guest = {**{k: g[k] for k in ('on', 'scope', 'albums', 'download', 'until')}, 'url': gurl,
                 'expired': bool(g['on'] and g['until'] and time.time() >= g['until'])}
        return {**{k: c[k] for k in ('on', 'host', 'port', 'scope', 'albums', 'download', 'upload', 'priv', 'places', 'edit', 'dlna')}, 'url': url, 'guest': guest,
                'running': self.server is not None, 'error': self.error, 'addresses': self.addresses(),
                'dlna_name': self.dlna_name(), 'dlna_running': bool(self.ssdp), 'dlna_error': self.dlna_error}

    def start(self):
        with self.lock:
            self._stop()
            c = self.conf()
            if not c['on']:
                return
            if c['host'] not in [a['host'] for a in self.addresses()]:
                self.error = 'この PC の家のネットの住所が見つかりません（Wi-Fi・有線につないでから、住所を選び直してください）'
                return
            try:
                self.server = Server((c['host'], int(c['port'])), MobileHandler)
            except OSError as e:
                self.error = f"ポート {c['port']} で待てません（{e.strerror or e}）"
                return
            self.error = ''
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.sync_dlna()

    def _stop(self):
        if self.ssdp:
            self.ssdp.stop()
            self.ssdp = None
        if self.server:
            s, self.server = self.server, None
            threading.Thread(target=lambda: (s.shutdown(), s.server_close()), daemon=True).start()

    def set(self, body):
        c = self.conf()
        before = (c['on'], c['host'], c['port'])
        if 'host' in body:
            if body['host'] and body['host'] not in [a['host'] for a in self.addresses()]:
                raise ApiError(400, 'その場所では待てません')
            c['host'] = body['host']
        if 'port' in body:
            p = int(body['port'])
            if not 1024 <= p <= 65535 or p == PORT:
                raise ApiError(400, f'ポートは 1024〜65535（Kasane の {PORT} 以外）')
            if p == int(MCP_HTTP.conf()['port']):
                raise ApiError(400, 'そのポートは「ほかの AI から使う（HTTP）」で使っています')
            c['port'] = p
        if body.get('new_token') or not c['token']:
            c['token'] = secrets.token_urlsafe(18)   # 作り直すと前の QR コードは使えなくなる
        if body.get('scope') in ('all', 'fav', 'albums'):
            c['scope'] = body['scope']
        if isinstance(body.get('albums'), list):
            c['albums'] = [int(x) for x in body['albums'] if str(x).isdigit()]
        if 'download' in body:
            c['download'] = bool(body['download'])
        if 'upload' in body:
            c['upload'] = bool(body['upload'])
        if 'priv' in body:
            if body['priv'] and not priv_conf()['pin']:
                raise ApiError(400, '先に暗証番号を決めてください（設定 →「隠すフォルダ」）')
            if body['priv'] and not c['priv'] and not PRIV['shown']:   # オンにするのは、PC で確かめてから（オフはいつでも）
                raise ApiError(403, '先に「いまだけ見せる」で確かめてください')
            c['priv'] = bool(body['priv'])
            if not c['priv']:
                MSESS.clear()
        if 'edit' in body:   # スマホから ★・お気に入り・ラベルを変えられる
            c['edit'] = bool(body['edit'])
        if 'places' in body:   # 場所（市区町村の名前）もスマホに見せる。緯度・経度そのものは送らない
            c['places'] = bool(body['places'])
        if 'dlna' in body:   # テレビ・ゲーム機などからも見る（DLNA）。合言葉がないので、隠したものは出さない
            c['dlna'] = bool(body['dlna'])
            if c['dlna'] and not c['dlna_uuid']:
                import uuid as uuid_mod
                c['dlna_uuid'] = str(uuid_mod.uuid4())
        if isinstance(body.get('guest'), dict):   # ゲスト用の QR
            gb, g = body['guest'], c['guest']
            if 'on' in gb:
                g['on'] = bool(gb['on'])
            if gb.get('new_token') or (g['on'] and not g['token']):
                g['token'] = secrets.token_urlsafe(18)   # 作り直すと前に渡したゲスト用の QR は使えなくなる
            if gb.get('scope') in ('all', 'fav', 'albums'):
                g['scope'] = gb['scope']
            if isinstance(gb.get('albums'), list):
                g['albums'] = [int(x) for x in gb['albums'] if str(x).isdigit()]
            if 'download' in gb:
                g['download'] = bool(gb['download'])
            if gb.get('period') in ('day', 'week', 'forever'):   # 期限：今日だけ（今日の終わりまで）・1 週間・ずっと
                now = time.time()
                if gb['period'] == 'day':
                    t = time.localtime(now)
                    g['until'] = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 23, 59, 59, 0, 0, -1))
                else:
                    g['until'] = now + 7 * 86400 if gb['period'] == 'week' else 0
            c['guest'] = g
        if 'on' in body:
            c['on'] = bool(body['on'])
        if c['on'] and not c['host']:
            addrs = self.addresses()
            c['host'] = addrs[0]['host'] if addrs else ''
        lib.set_setting('lan_view', c)
        if not c['on']:
            with self.lock:
                self._stop()
        elif (c['on'], c['host'], c['port']) != before or not self.server:
            self.start()
        self.sync_dlna()
        return self.status()

    def shown(self, unlocked=False, guest=False):
        """見せる写真・動画（並べる順）とアルバム。unlocked：暗証番号を入れたあと（隠すフォルダ・非表示のものも出す）。
        guest：ゲスト用の QR から（ゲスト用の見せる範囲。隠したものは出さない）"""
        c = self.conf()
        if guest:
            c = {**c, 'scope': c['guest']['scope'], 'albums': c['guest']['albums']}
            unlocked = False
        everything = lib.all()
        ms = [m for m in visible(everything, always=True) if not m['hidden']]   # 非表示・隠すフォルダのものは見せない
        secret = [m for m in everything if m['hidden'] or is_priv(m)] if unlocked else []
        vis = {m['id'] for m in ms}
        albums = [{**a, 'items': [i for i in a['items'] if i in vis], 'cover': a['cover'] if a['cover'] in vis else None} for a in lib.albums() if c['scope'] != 'albums' or a['id'] in c['albums']]
        if c['scope'] == 'fav':
            ms = [m for m in ms if m['fav']]
        elif c['scope'] == 'albums':
            keep = {i for a in albums for i in a['items']}
            ms = [m for m in ms if m['id'] in keep]
        if c['scope'] == 'fav':
            keep = {m['id'] for m in ms}
            albums = [{**a, 'items': [i for i in a['items'] if i in keep]} for a in albums]
            albums = [a for a in albums if a['items']]
        if secret:   # 隠したものは、見せる範囲（お気に入りだけ等）に関係なく出す
            ms = ms + secret
            vis = {m['id'] for m in ms}
            albums = [{**a, 'items': [i for i in a['items'] if i in vis]} for a in lib.albums() if c['scope'] != 'albums' or a['id'] in c['albums']]
            if c['scope'] == 'fav':
                albums = [a for a in albums if a['items']]
        return ms, albums


LAN = LanView()


class McpHttp:
    """ほかの AI（Muse など、https の URL でつなぐもの）から使う MCP の HTTP の入口（mcp_server.py --http）を、アプリから動かす。
    設定は lib の mcp_http：{on, host, port, token}。トークンはいつも必須（Tailscale Serve などの中継を通すと、
    外からの接続も 127.0.0.1 からに見えるため）。アプリが終われば一緒に終わる（KASANE_PARENT_PID で親を見張る）"""
    PORT = 8787

    def __init__(self):
        self.proc = None
        self.error = ''
        self.lock = threading.Lock()

    @property
    def log(self):
        return os.path.join(DATA, 'mcp_http.log')

    def conf(self):
        c = {'on': False, 'host': '127.0.0.1', 'port': self.PORT, 'token': '', **(lib.get_setting('mcp_http') or {})}
        if not c['token']:
            c['token'] = secrets.token_urlsafe(32)
            lib.set_setting('mcp_http', c)
        return c

    @staticmethod
    def addresses():
        """待てる場所：この PC だけ＋Tailscale の IP（100.64.0.0/10）。家のネット・0.0.0.0 は出さない"""
        ts = [a for a in LanView.addresses() if a['label'].startswith('Tailscale')]
        return [{'host': '127.0.0.1', 'label': 'この PC だけ（127.0.0.1）'}] + ts

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def status(self):
        c = self.conf()
        return {**c, 'running': self.running(), 'error': self.error, 'addresses': self.addresses(),
                'url': f'http://{c["host"]}:{c["port"]}/mcp'}

    def set(self, body):
        c = self.conf()
        if 'host' in body:
            h = str(body['host'])
            if h not in [a['host'] for a in self.addresses()]:
                raise ApiError(400, 'その場所では待てません')
            c['host'] = h
        if 'port' in body:
            try:
                p = int(body['port'])
            except (TypeError, ValueError):
                raise ApiError(400, 'ポートは数字で入れてください')
            if not 1024 <= p <= 65535 or p in (PORT, int(LAN.conf()['port'])):
                raise ApiError(400, f'ポートは 1024〜65535（Kasane の {PORT}・スマホで見るのポート以外）')
            c['port'] = p
        if body.get('new_token'):
            c['token'] = secrets.token_urlsafe(32)
        if 'on' in body:
            c['on'] = body['on'] is True
        lib.set_setting('mcp_http', c)
        if c['on']:
            self.start()   # 場所・トークンが変わったときも開き直す
        else:
            self.stop()
            self.error = ''
        return self.status()

    def stop(self):
        with self.lock:
            p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except Exception:
                p.kill()

    def start(self):
        self.stop()
        c = self.conf()
        self.error = ''
        if c['host'] not in [a['host'] for a in self.addresses()]:
            self.error = f'{c["host"]} がこの PC に見つかりません（Tailscale がつながっていないかも）'
            return False
        env = {**os.environ, 'KASANE_HTTP_HOST': c['host'], 'KASANE_HTTP_TOKEN': c['token'],
               'KASANE_URL': f'http://{HOST}:{PORT}', 'KASANE_PARENT_PID': str(os.getpid())}
        log = open(self.log, 'w', encoding='utf-8')
        try:
            p = subprocess.Popen([sys.executable, os.path.join(BASE, 'mcp_server.py'), '--http', str(int(c['port']))],
                                 env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=BASE,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            log.close()
        try:
            p.wait(1.2)   # すぐ終わったら失敗（ポートが使われているなど）
        except subprocess.TimeoutExpired:
            with self.lock:
                self.proc = p
            return True
        try:
            with open(self.log, encoding='utf-8') as f:
                lines = [ln.strip() for ln in f if ln.strip()]
        except OSError:
            lines = []
        msg = lines[-1] if lines else ''
        if 'WinError 10048' in msg or 'Address already in use' in msg:
            msg = f'ポート {c["port"]} はほかのソフトが使っています。別の番号にしてください'
        self.error = msg or '起動できませんでした'
        return False

    def autostart(self):
        if self.conf()['on']:
            threading.Thread(target=self.start, daemon=True).start()


MCP_HTTP = McpHttp()


class MobileHandler(Handler):
    """家のネットから見る窓口（見るだけ）。出すのはスマホ用の画面・一覧・サムネイル・大きい絵（位置の情報なし）・動画だけ。
    画面のほかは合言葉（k）がないと何も返さない。Kasane のふつうの画面・API は出さない"""
    guest, unlocked, sid = False, False, ''   # 合言葉を確かめる前（画面・DLNA）の決まりの値

    def _check(self, write):
        url = urlparse(self.path)
        c = LAN.conf()
        self._dlna_media = self._dlna_server = False   # 同じつながりで続けて来るので、毎回もどす
        self.guest, self.unlocked, self.sid = False, False, ''
        if url.path.startswith('/dlna/'):
            return   # DLNA：合言葉のしくみがない。オンのときだけ（中で確かめる）。隠したものは出さない・見るだけ
        if write and not (url.path == '/m/upload' and c['upload'] or url.path in ('/m/unlock', '/m/lock') and c['priv'] or url.path == '/m/edit' and c['edit']):
            raise ApiError(403, '見るだけです')   # 書き込めるのは「スマホから送る」の /m/upload・隠したものを開く・閉じる・★やラベルを変える（設定でオンのときだけ）
        if not write and url.path in ('/', '/m', '/static/icon.png', '/m.webmanifest'):
            return
        qs = parse_qs(url.query)
        key = str(self.headers.get('X-Kasane-Key') or (qs.get('k') or [''])[0])
        g = c['guest']
        self.guest = False
        if c['token'] and secrets.compare_digest(key, c['token']):
            pass
        elif g['on'] and g['token'] and secrets.compare_digest(key, g['token']):
            if not LAN.guest_live(g):
                raise ApiError(403, 'ゲスト用の QR コードの期限が切れました（PC の Kasane を使っている人に、新しい QR コードをもらってください）')
            if write:
                raise ApiError(403, '見るだけです')   # ゲストは、送る・★やラベルを変える・隠したものを開くができない
            self.guest = True
        else:
            raise ApiError(403, '合言葉が違います（QR コードを読み直してください）')
        self.sid = '' if self.guest else str(self.headers.get('X-Kasane-Unlock') or (qs.get('u') or [''])[0])
        self.unlocked = False if self.guest else m_unlocked(self.sid)

    # ---------- DLNA（テレビ・ゲーム機など） ----------
    def end_headers(self):
        if getattr(self, '_dlna_media', False):
            self.send_header('transferMode.dlna.org', 'Streaming' if self._dlna_media.startswith('DLNA.ORG_OP=01;DLNA.ORG_CI=0') else 'Interactive')
            self.send_header('contentFeatures.dlna.org', self._dlna_media)
        super().end_headers()

    def version_string(self):   # DLNA の返事の Server: は UPnP の形で（Python の決まりの名前のかわりに）
        return dlna.SERVER_HDR if getattr(self, '_dlna_server', False) else super().version_string()

    def _dlna_conf(self):
        c = LAN.conf()
        if not c.get('dlna') or not c.get('dlna_uuid'):
            raise ApiError(404, 'not found')
        self._dlna_server = True
        return c

    @staticmethod
    def _dlna_ix():
        c = LAN.conf()
        op = dlna_open()
        dlna.SOURCE = lambda: (*LAN.shown(op), lib.folders())   # 隠したもの（隠すフォルダ・非表示）は、PC で「テレビでもいまだけ見せる」にしたときだけ
        dlna.VIDEO_TYPES = VIDEO_TYPES
        return dlna.index((lib.version, c['scope'], tuple(c['albums']), op, int(time.time() // 30)))   # ★・お気に入りの変化は 30 秒以内に

    def dlna_get(self, path):
        c = self._dlna_conf()
        xml = 'text/xml; charset="utf-8"'
        if path == '/dlna/desc.xml':
            return self._send(200, dlna.description(c['dlna_uuid'], LAN.dlna_name(), f"http://{c['host']}:{c['port']}").encode('utf-8'), xml)
        if path == '/dlna/cds.xml':
            return self._send(200, dlna.CDS_XML.encode('utf-8'), xml)
        if path == '/dlna/cm.xml':
            return self._send(200, dlna.CM_XML.encode('utf-8'), xml)
        if path == '/dlna/icon.png':
            return self._file(os.path.join(STATIC, 'icon.png'), 'image/png', 'max-age=86400')
        m = re.fullmatch(r'/dlna/([ptv])/(\d+)\.(\w+)', path)
        if not m:
            raise ApiError(404, 'not found')
        mid = int(m.group(2))
        d = lib.get(mid)
        # 出すのは一覧に入れたものだけ。そのうえで、いま隠したもの・非表示にしたものでないかを確かめ直す
        if not d or mid not in self._dlna_ix()['items'] or (d['hidden'] or is_priv(d)) and not dlna_open():
            raise ApiError(404, 'not found')
        if m.group(1) == 'v':
            if d['kind'] != 'video':
                raise ApiError(404, 'not found')
            self._dlna_media = dlna.FLAGS
            return self._file(d['path'], VIDEO_TYPES.get(d['ext'], 'application/octet-stream'), 'no-store')
        if m.group(1) == 'p' and d['kind'] == 'video':
            raise ApiError(404, 'not found')
        if is_priv(d):   # 隠すフォルダの中：作り置きもテレビのキャッシュにも残さない
            b = thumbs.jpeg(d, 't' if m.group(1) == 't' else 'p')
            if not b:
                raise ApiError(404, 'not found')
            self._dlna_media = dlna.TN if m.group(1) == 't' else dlna.IMG_FLAGS
            return self._send(200, b, 'image/jpeg', {'Cache-Control': 'no-store'})
        p = thumbs.get(THUMBS, d, 't' if m.group(1) == 't' else 'p')   # 作り直した JPEG（位置の情報なし・回した向き）
        if not p:
            raise ApiError(404, 'not found')
        self._dlna_media = dlna.TN if m.group(1) == 't' else dlna.IMG_FLAGS
        return self._file(p, 'image/jpeg', 'max-age=3600')

    def dlna_post(self, path):
        c = self._dlna_conf()
        m = re.fullmatch(r'/dlna/(cds|cm)/control', path)
        n = int(self.headers.get('Content-Length') or 0)
        if n > 256 * 1024:
            raise ApiError(413, 'too large')
        body = self.rfile.read(n)   # 読み残すと、つなぎっぱなしの次の頼みが壊れる
        if not m:
            raise ApiError(404, 'not found')
        xml = 'text/xml; charset="utf-8"'
        try:
            out = dlna.soap(self._dlna_ix(), m.group(1), self.headers.get('SOAPACTION') or self.headers.get('SOAPAction'), body,
                            f"http://{c['host']}:{c['port']}")
        except dlna.SoapError as e:
            return self._send(500, dlna.fault(e.code, str(e)), xml)
        return self._send(200, out, xml)

    def do_SUBSCRIBE(self):
        # 変化のお知らせ（イベント）は送らないが、断ると止まる機器があるので受けたことにする
        try:
            self._dlna_conf()
        except ApiError:
            return self._send(404)
        import uuid as uuid_mod
        self._send(200, b'', 'text/plain', {'SID': self.headers.get('SID') or f'uuid:{uuid_mod.uuid4()}', 'TIMEOUT': 'Second-1800'})

    def do_UNSUBSCRIBE(self):
        self._send(200, b'', 'text/plain')

    def route_post(self, path, q):
        if path.startswith('/dlna/'):
            return self.dlna_post(path)
        if path in ('/m/unlock', '/m/lock', '/m/edit'):
            b = self._body()   # 読み残すと、つなぎっぱなしの次の頼みが壊れる
        if path == '/m/unlock':
            pc = priv_conf()
            if not pc['pin']:   # 暗証番号なしでは開けない（PC で決めてもらう）
                raise ApiError(403, 'PC の Kasane で暗証番号を決めてください')
            if time.time() < MFAIL['until']:
                raise ApiError(429, f"まちがいが続いたので、{int(MFAIL['until'] - time.time()) // 60 + 1} 分待ってください")
            if not hmac.compare_digest(_pin_hash(str(b.get('pin') or ''), pc['salt']), pc['pin']):
                MFAIL['n'] += 1
                if MFAIL['n'] >= 5:
                    MFAIL.update(n=0, until=time.time() + 300)
                time.sleep(1)
                raise ApiError(403, '暗証番号が違います')
            MFAIL['n'] = 0
            sid = secrets.token_urlsafe(18)
            MSESS[sid] = time.time()
            return self._json({'ok': True, 'u': sid, 'ttl': MSESS_TTL})
        if path == '/m/lock':
            MSESS.pop(self.sid, None)
            return self._json({'ok': True})
        if path == '/m/edit':
            # ★・お気に入り・ラベル。スマホに見せているものだけ（隠したものは開いているときだけ）
            shown = {m['id'] for m in LAN.shown(self.unlocked, self.guest)[0]}
            ids = [int(i) for i in b.get('ids') or [] if str(i).isdigit() and int(i) in shown][:5000]
            if not ids:
                raise ApiError(404, '変えられるものがありません')
            if 'rating' in b:
                lib.set_user(ids, {'rating': max(0, min(5, int(b.get('rating') or 0)))})
            if 'fav' in b:
                lib.set_user(ids, {'fav': 1 if b.get('fav') else 0})
            clean = lambda xs: [str(x).strip()[:40] for x in xs or [] if str(x).strip()][:20]   # noqa: E731
            if b.get('add') or b.get('remove'):
                lib.edit_labels(ids, add=clean(b.get('add')), remove=[str(x) for x in b.get('remove') or []][:20])
            lib.bump()
            return self._json({'ok': True, 'count': len(ids)})
        if path != '/m/upload':
            raise ApiError(403, '見るだけです')
        from urllib.parse import unquote
        name = os.path.basename(unquote(self.headers.get('X-Name') or '').replace('\\', '/')).strip()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')
        if not name or not media.kind_of(name):
            raise ApiError(400, '写真・動画のファイルではありません')
        n = int(self.headers.get('Content-Length') or -1)
        if n < 0:
            raise ApiError(411, '大きさがわかりません')
        dest = default_import_dest()
        tmpdir = os.path.join(dest, '.kasane-upload')
        os.makedirs(tmpdir, exist_ok=True)
        tmp = os.path.join(tmpdir, f'{secrets.token_hex(6)}-{name}')
        try:
            left = n
            with open(tmp, 'wb') as f:
                while left > 0:
                    buf = self.rfile.read(min(left, 1 << 20))
                    if not buf:
                        raise ApiError(400, '途中で切れました')
                    f.write(buf)
                    left -= len(buf)
            try:
                mod = float(self.headers.get('X-Modified') or 0) / 1000   # スマホのファイルの日付（ミリ秒）
                if 0 < mod < time.time() + 86400:
                    os.utime(tmp, (mod, mod))
            except ValueError:
                pass
            meta = media.read_meta(tmp, os.stat(tmp))
            d = datetime.fromtimestamp(meta['taken'])
            fmt = importer.PATTERNS.get(lib.get_setting('import_pattern') or 'month', importer.PATTERNS['month'])
            folder = os.path.join(dest, *(d.strftime(x) for x in fmt))
            os.makedirs(folder, exist_ok=True)
            final = os.path.join(folder, name)
            if os.path.exists(final) and os.path.getsize(final) == n:
                os.remove(tmp)
                return self._json({'ok': True, 'skipped': True, 'name': name})
            final = importer._unique(final)
            os.replace(tmp, final)
            ensure_library_folder(dest)
            row = media.read_meta(final, os.stat(final))
            row.update(taken=meta['taken'], taken_src=meta['taken_src'])   # 移したあとに読むと「作った日」になることがあるため、先に読んだ日付を使う
            lib.upsert([row])
            lib.bump()
            return self._json({'ok': True, 'name': os.path.basename(final)})
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            try:
                os.rmdir(tmpdir)
            except OSError:
                pass

    def _zip(self, items, name):
        """まとめて ZIP で返す（圧縮しない・作りながら送る）"""
        import zipfile
        from urllib.parse import quote
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(name)}")
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        used = set()
        with zipfile.ZipFile(self.wfile, 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
            for m in items:
                if not os.path.isfile(m['path']):
                    continue
                nm = self._fname(m)
                arc, ext = os.path.splitext(nm)
                a, k = nm, 1
                while a.lower() in used:
                    k += 1
                    a = f'{arc} ({k}){ext}'
                used.add(a.lower())
                z.write(m['path'], a)

    def _fname(self, m):
        """保存するときの名前。ゲストにはファイルの名前を見せない（撮った日時の名前にする）"""
        if not self.guest:
            return m['name']
        return time.strftime('%Y%m%d_%H%M%S', time.localtime(taken(m) or m['mtime'] or 0)) + '.' + m['ext']

    def _can_download(self):
        c = LAN.conf()
        return bool(c['guest']['download'] if self.guest else c['download'])

    def route_get(self, path, q):
        if path.startswith('/dlna/'):
            return self.dlna_get(path)
        if path in ('/', '/m'):
            return self._file(os.path.join(STATIC, 'm.html'), 'text/html; charset=utf-8', 'no-cache')
        if path == '/static/icon.png':
            return self._file(os.path.join(STATIC, 'icon.png'), 'image/png', 'max-age=86400')
        if path == '/m.webmanifest':
            return self._json({'name': 'Kasane', 'short_name': 'Kasane', 'start_url': '/m', 'display': 'standalone',
                               'background_color': '#121318', 'theme_color': '#121318',
                               'icons': [{'src': '/static/icon.png', 'sizes': '256x256', 'type': 'image/png'}]})
        ms, albums = LAN.shown(self.unlocked, self.guest)
        dl = self._can_download()
        if path == '/m/zip':
            if not dl:
                raise ApiError(403, '元のファイルは保存できない設定です')
            byid = {m['id']: m for m in ms}
            aid = (q.get('album') or [''])[0]
            if aid:
                a = next((x for x in albums if str(x['id']) == aid), None)
                if not a:
                    raise ApiError(404, 'アルバムが見つかりません')
                ids, name = a['items'], a['name']
            else:
                ids = [int(x) for x in (q.get('ids') or [''])[0].split(',') if x.isdigit()]
                name = 'Kasane'
            items = [byid[i] for i in dict.fromkeys(ids) if i in byid]
            if not items:
                raise ApiError(404, '保存できるものがありません')
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name) or 'Kasane'
            return self._zip(items, f'{name}.zip')
        if path == '/m/api/media':
            roots = sorted(lib.folders(), key=len, reverse=True)
            dirs, dix = [], {}
            labels, lix = [], {}
            places, pix = [''], {'': 0}
            show_pl = bool(LAN.conf().get('places')) and not self.guest   # ゲストには場所の名前を出さない
            rows = []
            for m in ms:
                r = next((f for f in roots if _under(m['folder'], [f])), None)
                rel = os.path.basename(r.rstrip('\\/')) or r if r else os.path.basename(m['folder'])
                if r and os.path.normcase(m['folder']) != os.path.normcase(r):
                    rel += '/' + os.path.relpath(m['folder'], r).replace('\\', '/')
                if self.guest:   # ゲストにはフォルダの名前・ファイルの名前を出さない
                    rel = ''
                if rel not in dix:
                    dix[rel] = len(dirs)
                    dirs.append(rel)
                w, h = dims(m)
                li = []
                for x in ([] if self.guest else m['labels'] or []):   # ゲストにはラベルを出さない
                    if x not in lix:
                        lix[x] = len(labels)
                        labels.append(x)
                    li.append(lix[x])
                pl = geo.label(m['lat'], m['lon']) if show_pl and m['lat'] is not None else ''
                if pl not in pix:
                    pix[pl] = len(places)
                    places.append(pl)
                rows.append([m['id'], 1 if m['kind'] == 'video' else 0, round(taken(m)), w, h, round(m['duration'] or 0, 1),
                             m['fav'] or 0, int(m['mtime'] or 0), int(m['rotate'] or 0) % 360,
                             1 if ('.' + m['ext']) in media.PLAYABLE else 0, dix[rel], 1 if m['hidden'] or is_priv(m) else 0,
                             m['rating'] or 0, li, pix[pl], cap_of(m)[0], '' if self.guest else m['name']])
            c = LAN.conf()
            gs = self.guest
            return self._json({'fields': ['id', 'video', 'taken', 'w', 'h', 'dur', 'fav', 'mtime', 'rot', 'play', 'dir', 'sec',
                                          'rating', 'labels', 'pl', 'cap', 'name'], 'rows': rows, 'dirs': [] if self.guest else dirs,
                               'labels': labels, 'places': places,
                               'upload': c['upload'] and not gs, 'edit': bool(c.get('edit')) and not gs,
                               'privok': bool(c['priv'] and priv_conf()['pin']) and not gs, 'pin': bool(priv_conf()['pin']) and not gs, 'unlocked': self.unlocked,
                               'albums': [{'id': a['id'], 'name': a['name'], 'cover': a['cover'], 'items': a['items']} for a in albums],
                               'download': dl, 'ver': lib.version, 'guest': gs, 'until': c['guest']['until'] if gs else 0})
        m = re.fullmatch(r'/m/(thumb|preview|file)/(\d+)', path)
        if m:
            mid = int(m.group(2))
            d = next((x for x in ms if x['id'] == mid), None)
            if not d:
                raise ApiError(404, '見つかりません')
            if m.group(1) == 'file':
                if d['kind'] != 'video' and not dl:
                    raise ApiError(403, '元のファイルは保存できない設定です')
                ctype = (VIDEO_TYPES if d['kind'] == 'video' else IMAGE_TYPES).get(d['ext'], 'application/octet-stream')
                cache = 'no-store' if is_priv(d) else 'max-age=3600'
                if (q.get('dl') or [''])[0]:
                    from urllib.parse import quote
                    return self._file(d['path'], ctype, cache, {'Content-Disposition': f"attachment; filename*=UTF-8''{quote(self._fname(d))}"})
                return self._file(d['path'], ctype, cache)
            if is_priv(d):   # 隠すフォルダの中：作り置きもスマホのキャッシュにも残さない
                b = thumbs.jpeg(d, 't' if m.group(1) == 'thumb' else 'p')
                if not b:
                    raise ApiError(404, 'サムネイルを作れませんでした')
                return self._send(200, b, 'image/jpeg', {'Cache-Control': 'no-store'})
            p = thumbs.get(THUMBS, d, 't' if m.group(1) == 'thumb' else 'p')   # 作り直した JPEG（位置の情報は入らない）
            if not p:
                raise ApiError(404, 'サムネイルを作れませんでした')
            return self._file(p, 'image/jpeg', 'max-age=31536000, immutable')
        raise ApiError(404, 'not found')


# ---------- キャスト（Google Cast：Chromecast・Google TV・Nest Hub など） ----------
# 機器（テレビなど）が写真・動画を取りに来るための入口。キャストしている間だけ家のネットワークに開く。
# 入れるのは「合言葉付きの、このキャストで送った写真・動画だけ」。合言葉は起動のたびに変わる。
CAST_IMG = 1920            # テレビへ送る写真の長いほう
CAST_VIDEO = {'mp4': 'video/mp4', 'm4v': 'video/mp4', 'mov': 'video/mp4', 'webm': 'video/webm'}   # テレビで流せる動画


class CastHandler(Handler):
    def _check(self, write):
        if write or not self.path.startswith(f'/c/{CAST.token}/'):
            raise ApiError(404, 'not found')

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        super().end_headers()

    def route_get(self, path, q):
        m = re.fullmatch(rf'/c/{re.escape(CAST.token)}/(img|video)/(\d+)', path)
        if not m or int(m.group(2)) not in CAST.allowed:
            raise ApiError(404, 'not found')
        d = lib.get(int(m.group(2)))
        if not d or d.get('missing') or not visible([d]):
            raise ApiError(404, 'not found')
        if m.group(1) == 'video':
            return self._file(d['path'], CAST_VIDEO.get(d['ext'], 'video/mp4'), 'no-store')
        b = CAST.image(d)
        if not b:
            raise ApiError(404, 'not found')
        return self._send(200, b, 'image/jpeg', {'Cache-Control': 'no-store'})


class _FakeCast:
    """確かめ用（KASANE_CAST_FAKE）：本物の機器につながずに、送ったものをログに出す"""
    def __init__(self, host, port):
        self.alive, self.loads = True, []
        self.status = {'state': 'IDLE', 'time': 0.0, 'duration': 0.0, 'idle_reason': None, 'volume': 0.5, 'muted': False,
                       'updated': time.time(), 'error': None, 'content': None}

    def launch(self):
        pass

    def load(self, url, ctype, meta, start=0.0, autoplay=True, metadata=None):
        self.loads.append(url)
        self.status.update(state='PLAYING', content=url, updated=time.time())
        print('CAST_FAKE load', ctype, url, json.dumps(metadata, ensure_ascii=False), flush=True)

    def media(self, typ, **kw):
        print('CAST_FAKE media', typ, flush=True)
        if typ == 'STOP':
            self.status['state'] = 'IDLE'

    def set_volume(self, level):
        self.status['volume'] = level

    def close(self, stop_app=True):
        self.alive = False
        print('CAST_FAKE close', flush=True)

    def now(self):
        return {**self.status, 'alive': self.alive}


class CastManager:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.conn = None
        self.device = None
        self.lan = None
        self.base = ''
        self.cur = None        # いまテレビに出しているもの（id）
        self.allowed = set()   # このキャストで送ったもの（テレビが取りに来てよいもの）
        self.cache = {}        # (id, 更新日時, 回転) → JPEG（いくつかだけ）
        self.lock = threading.Lock()

    @staticmethod
    def fake():
        return bool(os.environ.get('KASANE_CAST_FAKE'))

    def discover(self):
        if self.fake():
            return [{'name': '確かめ用のテレビ', 'model': 'Fake', 'host': '127.0.0.1', 'port': 8009, 'id': 'fake', 'group': False}]
        import cast
        return [d for d in cast.discover(3.0) if d.get('screen') and not d.get('group')]   # 画面のある機器だけ（スピーカー・グループは出さない）

    def _lan_url(self, host):
        # 機器から見たこのパソコンの住所
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 9))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if not self.lan:
            for port in (8771, 0):   # 8770 は Kanade のキャストが使う
                try:
                    self.lan = Server(('127.0.0.1' if self.fake() else '0.0.0.0', port), CastHandler)
                    break
                except OSError:
                    continue
            threading.Thread(target=self.lan.serve_forever, daemon=True, name='cast-lan').start()
        return f'http://{ip}:{self.lan.server_address[1]}/c/{self.token}/'

    def connect(self, dev):
        with self.lock:
            self._close()
            try:
                if self.fake():
                    self.conn = _FakeCast(dev['host'], int(dev['port']))
                else:
                    import cast
                    self.conn = cast.Connection(dev['host'], int(dev['port']))
                self.conn.launch()
                self.base = self._lan_url(dev['host'])
            except Exception as e:
                self._close()
                raise ApiError(502, f'{dev.get("name", "機器")}につなげませんでした（{e}）')
            self.device = {k: dev.get(k) for k in ('name', 'model', 'host', 'port', 'id')}

    def image(self, m):
        key = (m['id'], int(m['mtime'] or 0), int(m.get('rotate') or 0))
        b = self.cache.get(key)
        if b is None:
            import io
            im = thumbs.render(m, CAST_IMG)
            if im is None:
                return None
            out = io.BytesIO()
            im.convert('RGB').save(out, 'JPEG', quality=88)
            b = out.getvalue()
            self.cache[key] = b
            while len(self.cache) > 6:
                self.cache.pop(next(iter(self.cache)))
        return b

    def show(self, mid):
        c = self.conn
        if not c or not c.alive:
            raise ApiError(409, 'キャストしていません')
        m = lib.get(int(mid)) if int(mid) >= 0 else None
        if not m or m.get('missing') or not visible([m]):
            raise ApiError(404, 'ライブラリの外のものはテレビに出せません')
        name = m['name']
        when = datetime.fromtimestamp(taken(m)).strftime('%Y-%m-%dT%H:%M:%S') if taken(m) else None
        if m['kind'] == 'video':
            if m['ext'] not in CAST_VIDEO:
                raise ApiError(400, f'この形式（{m["ext"].upper()}）の動画はテレビで流せません')
            url, ctype = f'{self.base}video/{m["id"]}', CAST_VIDEO[m['ext']]
            meta = {'metadataType': 1, 'title': name, 'releaseDate': when}
        else:
            if not self.image(m):   # 先に作っておく（テレビが取りに来たらすぐ渡せるように）
                raise ApiError(400, 'この写真はテレビに出せませんでした')
            url, ctype = f'{self.base}img/{m["id"]}?v={int(m["mtime"] or 0)}_{int(m.get("rotate") or 0)}', 'image/jpeg'
            meta = {'metadataType': 4, 'title': name, 'creationDateTime': when}
            if m.get('lat') is not None:
                meta['location'] = geo.label(m['lat'], m['lon'])
        self.allowed.add(m['id'])
        try:
            c.load(url, ctype, {'duration': m.get('duration') or None}, 0.0, True, metadata={k: v for k, v in meta.items() if v})
        except Exception as e:
            raise ApiError(502, str(e))
        self.cur = m['id']

    def control(self, action, value=None):
        c = self.conn
        if not c or not c.alive:
            raise ApiError(409, 'キャストしていません')
        if action in ('PLAY', 'PAUSE', 'STOP'):
            c.media(action)
        elif action == 'SEEK':
            c.media('SEEK', currentTime=float(value or 0))
        elif action == 'VOLUME':
            c.set_volume(float(value))

    def on_hide(self):
        """隠すフォルダをまた隠した：テレビに出していたら消し、取りに来られないようにする"""
        fs = priv_conf()['folders']
        priv = {i for i in self.allowed if (lambda m: m and is_priv(m, fs))(lib.get(i))}
        self.allowed -= priv
        if self.cur in priv and self.conn and self.conn.alive:
            self.conn.media('STOP')
            self.cur = None

    def status(self):
        c = self.conn
        if not c:
            return {'connected': False}
        return {'connected': c.alive, 'device': self.device, 'cur': self.cur, **c.now()}

    def _close(self, stop_app=True):
        if self.conn:
            try:
                self.conn.close(stop_app)
            except Exception:
                pass
        self.conn = None
        self.device = None
        self.cur = None
        self.allowed = set()
        self.cache = {}
        if self.lan:
            self.lan.shutdown()
            self.lan.server_close()
            self.lan = None

    def disconnect(self):
        with self.lock:
            self._close()


CAST = CastManager()


class Server(ThreadingHTTPServer):
    allow_reuse_address = False   # Windows ではこれが有効だと、使用中のポートにもう 1 つ立ってしまう
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def create_server():
    """サーバーを作る。もう動いていれば None"""
    try:
        server = Server((HOST, PORT), Handler)
    except OSError:
        return None
    if os.environ.get('KASANE_DRAG_FAKE'):   # 確かめ用：ドラッグ・コピーはログに出すだけ、/api/test/drop で落としたことにできる
        hooks['drag_files'] = lambda ps: print('DRAG_FAKE drag', json.dumps(ps, ensure_ascii=False), flush=True)
        hooks['clipboard_files'] = lambda ps: print('DRAG_FAKE clip', json.dumps(ps, ensure_ascii=False), flush=True)
    if lib.folders():
        start_scan()
    start_watch()
    LAN.start()   # 設定で「スマホで見る」をオンにしていれば
    MCP_HTTP.autostart()   # 設定で「ほかの AI から使う（HTTP）」をオンにしていれば
    wc = WALL.conf()
    if wc['on'] or wc['accent_saved']:
        WALL.start()   # デスクトップの背景を替える（タスクバーの色を戻し忘れていれば戻す）
    threading.Thread(target=backup_auto_loop, daemon=True, name='backup-auto').start()
    import atexit
    atexit.register(WALL.shutdown)
    atexit.register(MCP_HTTP.stop)
    atexit.register(CAST.disconnect)   # テレビのプレイヤーも閉じる   # アイコンの後ろの窓を止める
    return server


def main():
    """開発用：ブラウザで開く。ふだんは app.py（アプリのウィンドウ）を使う"""
    server = create_server()
    if not server:
        webbrowser.open(URL)
        return
    print(f'Kasane: {URL}')
    if '--no-browser' not in sys.argv:
        webbrowser.open(URL)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
