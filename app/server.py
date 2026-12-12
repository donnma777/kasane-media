"""Kasane（重）の中身：写真・動画のライブラリと、画面（ブラウザの画面）に返す API。
この PC の中だけ（127.0.0.1）で待つ。ほかのサイトから書き換えられないように、Host と X-MP を確かめる。"""
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import dups
import media
import portconf
import thumbs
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
ALLOWED_HOSTS = {f'{HOST}:{PORT}', f'localhost:{PORT}'}
VIDEO_TYPES = {'mp4': 'video/mp4', 'm4v': 'video/mp4', 'mov': 'video/quicktime', 'webm': 'video/webm', 'mkv': 'video/x-matroska',
               'avi': 'video/x-msvideo', 'wmv': 'video/x-ms-wmv', '3gp': 'video/3gpp', 'mts': 'video/mp2t', 'm2ts': 'video/mp2t',
               'mpg': 'video/mpeg', 'mpeg': 'video/mpeg'}
IMAGE_TYPES = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'jfif': 'image/jpeg', 'png': 'image/png', 'gif': 'image/gif',
               'webp': 'image/webp', 'bmp': 'image/bmp', 'avif': 'image/avif', 'heic': 'image/heic', 'heif': 'image/heif',
               'tif': 'image/tiff', 'tiff': 'image/tiff'}

lib = Library(os.path.join(DATA, 'library.db'))
# アプリ（app.py）から差し替える：フォルダを選ぶ、ウィンドウを前に出す
hooks = {'pick_folder': None, 'focus': None}


class ApiError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status = status


def after_scan():
    """読み込みが終わったら：サムネイルを裏で作る・消えたもののサムネイルを片付ける"""
    items = lib.all()
    thumbs.background(THUMBS, items)
    threading.Thread(target=thumbs.clean, args=(THUMBS, {m['id'] for m in items}), daemon=True).start()


def start_scan():
    return media.scan(lib, skip=[DATA], on_done=after_scan)


def compact():
    """画面に渡す一覧（数万件でも軽いように、決まった順の並びで）"""
    ms = lib.all()
    folders = sorted({m['folder'] for m in ms})
    fi = {f: i for i, f in enumerate(folders)}
    rows = [[m['id'], 1 if m['kind'] == 'video' else 0, round(m['taken'] or 0), m['width'] or 0, m['height'] or 0,
             round(m['duration'] or 0, 1), m['rating'] or 0, m['fav'] or 0, fi[m['folder']], m['name'], m['ext'], m['size'] or 0,
             m['labels'] or 0, int(m['mtime'] or 0), m['camera'] or '', 1 if m['lat'] is not None else 0] for m in ms]
    return {'fields': ['id', 'video', 'taken', 'w', 'h', 'dur', 'rating', 'fav', 'fi', 'name', 'ext', 'size', 'labels', 'mtime', 'camera', 'gps'],
            'folders': folders, 'rows': rows, 'ver': lib.version, 'roots': lib.folders()}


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
            self._json({'error': str(e)}, e.status)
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

    def _media(self, mid):
        m = lib.get(mid)
        if not m:
            raise ApiError(404, '見つかりません')
        return m

    def _file(self, path, ctype, cache=None):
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
            return self._json({'version': VERSION, 'folders': lib.folders(), 'scan': media.STATE, 'thumbs': thumbs.status(),
                               'ver': lib.version, 'pick': bool(hooks['pick_folder'])})
        if path == '/api/media':
            return self._json(compact())
        m = re.fullmatch(r'/api/media/(\d+)', path)
        if m:
            d = self._media(m.group(1))
            d['playable'] = ('.' + d['ext']) in media.PLAYABLE
            d['preview'] = ('.' + d['ext']) in media.NEEDS_PREVIEW
            return self._json(d)
        m = re.fullmatch(r'/(thumb|preview)/(\d+)', path)
        if m:
            d = self._media(m.group(2))
            p = thumbs.get(THUMBS, d, 't' if m.group(1) == 'thumb' else 'p')
            if not p:
                raise ApiError(404, 'サムネイルを作れませんでした')
            return self._file(p, 'image/jpeg', 'max-age=31536000, immutable')
        m = re.fullmatch(r'/file/(\d+)', path)
        if m:
            d = self._media(m.group(1))
            ctype = (VIDEO_TYPES if d['kind'] == 'video' else IMAGE_TYPES).get(d['ext'], 'application/octet-stream')
            return self._file(d['path'], ctype, 'max-age=3600')
        if path == '/api/labels':
            return self._json({'labels': labels_all()})
        if path == '/api/dups':
            return self._json(dups.STATE)
        raise ApiError(404, 'not found')

    # ---------- 変える ----------
    def route_post(self, path, q):
        b = self._body()
        ids = lambda: [int(i) for i in (b.get('ids') or []) if str(i).isdigit()][:100000]
        if path == '/api/focus':
            if hooks['focus']:
                hooks['focus']()
            return self._json({'ok': True})
        if path == '/api/folders/add':
            p = (b.get('path') or '').strip()
            if not p:
                if not hooks['pick_folder']:
                    raise ApiError(400, 'フォルダの場所を入れてください')
                p = hooks['pick_folder']() or ''
                if not p:
                    return self._json({'ok': False, 'folders': lib.folders()})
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
            return self._json({'ok': True, 'folders': fs})
        if path == '/api/folders/remove':
            p = b.get('path') or ''
            lib.set_setting('folders', [f for f in lib.folders() if f != p])
            start_scan()   # 外したフォルダの写真・動画はライブラリから外す（ファイルはそのまま）
            return self._json({'ok': True, 'folders': lib.folders()})
        if path == '/api/scan':
            return self._json({'ok': start_scan()})
        if path == '/api/rate':
            lib.set_user(ids(), {'rating': max(0, min(5, int(b.get('rating') or 0)))})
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
            # ごみ箱へ（完全には消さない。ごみ箱から戻せる）
            import trash
            done, errors = [], []
            for m in lib.many(ids()):
                try:
                    trash.to_recycle_bin(m['path'])
                    done.append(m['path'])
                except OSError as e:
                    errors.append(f"{m['name']}：{e}")
            lib.remove_paths(done)
            return self._json({'done': len(done), 'errors': errors})
        if path == '/api/reveal':
            m = self._media(b.get('id') or 0)
            subprocess.Popen(['explorer', '/select,', os.path.normpath(m['path'])])
            return self._json({'ok': True})
        if path == '/api/open':
            m = self._media(b.get('id') or 0)
            os.startfile(m['path'])   # 既定のアプリで開く（画面で流せない動画など）
            return self._json({'ok': True})
        if path == '/api/dups/start':
            return self._json({'ok': dups.start(lib)})
        raise ApiError(404, 'not found')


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
    if lib.folders():
        start_scan()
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
