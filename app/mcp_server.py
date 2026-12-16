"""Kasane（写真・動画の整理）の MCP サーバー（Claude Desktop・Claude Code などの AI から使う）。
標準ライブラリだけで MCP（stdio・JSON-RPC 2.0、1 行 1 メッセージ）を話し、動いているアプリ（127.0.0.1:8785）の API を呼ぶ。

- 見せるのは、非表示にしたもの・隠すフォルダの中のものを除いた分だけ（アプリで見せているときも除く）
- 写真そのもの（サムネイル）は、設定で「AI に写真を見せる」をオンにしたときだけ
- AI は直接書き換えない：propose_changes は「変更案」をアプリへ届けるだけで、ユーザーが画面で承認したものだけが反映される
- ファイルの削除・移動・書き換えの道具は出さない

つなぎ方：Kasane の 設定 →「Claude から操作」で登録できる（Claude Desktop・Claude Code）。
--http <ポート> で Streamable HTTP（Muse など https の URL でつなぐ AI 向け。トークン必須）。アプリの設定から動かせる。
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _base_url():
    if os.environ.get('KASANE_URL'):   # 確かめ用
        return os.environ['KASANE_URL'].rstrip('/')
    try:
        import portconf
        return f'http://127.0.0.1:{portconf.read()}'
    except Exception:
        return 'http://127.0.0.1:8785'


BASE_URL = _base_url()
PROTOCOL = '2025-06-18'


class AppError(Exception):
    pass


def call(path, body=None, timeout=60, raw=False):
    data, headers = None, {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers.update({'Content-Type': 'application/json', 'X-MP': '1'})
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method='POST' if body is not None else 'GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            return b if raw else json.loads(b.decode('utf-8'))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode('utf-8')).get('error')
        except Exception:
            msg = str(e)
        raise AppError(msg or str(e))
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        raise AppError('Kasane が開いていません。Kasane を開いてから、もう一度お願いします。')


# ---------- 道具 ----------
QUERY_HELP = ('Kasane の探す書き方：スペース区切りで全部に当たるもの。「2024」「2024-05」「2024-05-03」「2023-2025」で撮った日、'
              '「写真」「動画」「スクショ」「録画」、「★4」（★4 以上）、「fav」（お気に入り）、「gps」（位置あり）、'
              'label:旅行・label:=旅行（ちょうど）、place:京都、folder:、camera:iPhone、game:名前、ext:heic、len:>=60（動画の秒）、'
              '先頭に - を付けると除く（-label:済み）。それ以外の言葉は名前・フォルダ・カメラ・地名・ラベル・ゲーム名のどこかに入っていれば当たる。')


def t_overview(a):
    return call('/api/agent/overview')


def t_search(a):
    q = {'q': a.get('query') or '', 'sort': a.get('sort') or 'new', 'limit': int(a.get('limit') or 50), 'offset': int(a.get('offset') or 0)}
    return call('/api/agent/search?' + urllib.parse.urlencode(q))


def t_get(a):
    ids = [str(int(i)) for i in a.get('ids') or []]
    if not ids:
        raise ValueError('ids が空です')
    return call('/api/agent/media?ids=' + ','.join(ids[:500]))


def t_view(a):
    ids = [int(i) for i in (a.get('ids') or [])][:6]
    if not ids:
        raise ValueError('ids が空です')
    out = []
    for i in ids:
        b = call(f'/api/agent/thumb/{i}', raw=True)
        out.append({'type': 'text', 'text': f'id {i}'})
        out.append({'type': 'image', 'data': base64.b64encode(b).decode('ascii'), 'mimeType': 'image/jpeg'})
    return {'__content__': out}


def t_propose(a):
    return call('/api/agent/propose', {'title': a.get('title') or '', 'note': a.get('note') or '', 'changes': a.get('changes') or []})


def t_status(a):
    return call(f"/api/agent/proposal/{int(a.get('id'))}")


CHANGE = {'type': 'object', 'properties': {
    'op': {'type': 'string', 'enum': ['labels', 'rating', 'fav', 'album', 'smart'],
           'description': 'labels：ラベルを足す・外す。rating：★（0〜5）。fav：お気に入り。album：アルバム（name）に入れる（なければ作る）。smart：条件で自動のアルバムを作る（name と q）'},
    'ids': {'type': 'array', 'items': {'type': 'integer'}, 'description': '対象の id（smart 以外）'},
    'add': {'type': 'array', 'items': {'type': 'string'}, 'description': 'labels：足すラベル'},
    'remove': {'type': 'array', 'items': {'type': 'string'}, 'description': 'labels：外すラベル'},
    'rating': {'type': 'integer', 'minimum': 0, 'maximum': 5},
    'fav': {'type': 'boolean'},
    'name': {'type': 'string', 'description': 'album・smart の名前'},
    'q': {'type': 'string', 'description': 'smart の条件（探す書き方）'}},
    'required': ['op']}

TOOLS = {
    'overview': (t_overview, 'ライブラリのあらまし（件数・年ごと・ラベル・地名・ゲーム・アルバム）。まずこれで全体をつかむ。', {}, []),
    'search_media': (t_search, '写真・動画を探す。' + QUERY_HELP + ' sort：new（新しい順）・old・rating・blurry（ぶれ・ピンぼけの多い順）・sharp・size。', {
        'query': {'type': 'string', 'description': '探す条件（空なら全部）'},
        'sort': {'type': 'string', 'enum': ['new', 'old', 'rating', 'blurry', 'sharp', 'size']},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500, 'description': '既定 50'},
        'offset': {'type': 'integer', 'minimum': 0}}, []),
    'get_media': (t_get, 'id を指定して、くわしい情報（撮った日・大きさ・地名・ラベル・アルバム・くっきり具合など）を見る。', {
        'ids': {'type': 'array', 'items': {'type': 'integer'}}}, ['ids']),
    'view_photos': (t_view, '写真の小さい絵（長いほう 400px）を見る。1 回に 6 枚まで。ユーザーが設定で許可しているときだけ使える。', {
        'ids': {'type': 'array', 'items': {'type': 'integer'}, 'maxItems': 6}}, ['ids']),
    'propose_changes': (t_propose, 'ラベル・★・お気に入り・アルバム・条件で自動のアルバムの変更を「変更案」として Kasane に届ける。'
                        'ユーザーが画面で承認したものだけ反映される（すぐには変わらない）。ファイルの削除・移動はできない。', {
        'title': {'type': 'string', 'description': '変更案の見出し（例：「2024 年の京都の写真に旅行ラベル」）'},
        'note': {'type': 'string', 'description': 'ユーザーへのひとこと（なぜそうするか）'},
        'changes': {'type': 'array', 'items': CHANGE}}, ['changes']),
    'proposal_status': (t_status, '変更案が承認されたか（pending・accepted・partly・rejected）。', {'id': {'type': 'integer'}}, ['id']),
}


def tool_list():
    return [{'name': n, 'description': d, 'inputSchema': {'type': 'object', 'properties': p, 'required': r}}
            for n, (_, d, p, r) in TOOLS.items()]


def handle(msg):
    method, mid = msg.get('method'), msg.get('id')
    if mid is None:
        return None
    if method == 'initialize':
        ver = (msg.get('params') or {}).get('protocolVersion') or PROTOCOL
        return {'protocolVersion': ver, 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'kasane', 'version': '1.0.0'},
                'instructions': 'ローカルの写真・動画の整理アプリ Kasane を使います。まず overview、探すのは search_media。'
                                'ラベル・★・アルバムの変更は propose_changes で「変更案」として届け、ユーザーがアプリで承認してから反映されます。'}
    if method == 'ping':
        return {}
    if method == 'tools/list':
        return {'tools': tool_list()}
    if method == 'tools/call':
        p = msg.get('params') or {}
        tool = TOOLS.get(p.get('name'))
        if not tool:
            raise KeyError(f'知らない道具: {p.get("name")}')
        try:
            res = tool[0](p.get('arguments') or {})
            if isinstance(res, dict) and '__content__' in res:
                return {'content': res['__content__']}
            return {'content': [{'type': 'text', 'text': json.dumps(res, ensure_ascii=False)}]}
        except AppError as e:
            return {'content': [{'type': 'text', 'text': str(e)}], 'isError': True}
        except (ValueError, TypeError) as e:
            return {'content': [{'type': 'text', 'text': f'引数がおかしいです: {e}'}], 'isError': True}
    raise NotImplementedError(method)


def respond(msg):
    if not isinstance(msg, dict):
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}}
    if 'method' not in msg:
        return None
    try:
        result = handle(msg)
        if result is None:
            return None
        return {'jsonrpc': '2.0', 'id': msg.get('id'), 'result': result}
    except NotImplementedError as e:
        return {'jsonrpc': '2.0', 'id': msg.get('id'), 'error': {'code': -32601, 'message': f'Method not found: {e}'}}
    except KeyError as e:
        return {'jsonrpc': '2.0', 'id': msg.get('id'), 'error': {'code': -32602, 'message': str(e.args[0] if e.args else e)}}
    except Exception as e:
        return {'jsonrpc': '2.0', 'id': msg.get('id'), 'error': {'code': -32603, 'message': str(e)}}


def run_stdio():
    out = sys.stdout.buffer
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode('utf-8-sig'))
        except ValueError:
            continue
        reply = respond(msg)
        if reply is None:
            continue
        out.write((json.dumps(reply, ensure_ascii=False) + '\n').encode('utf-8'))
        out.flush()



# ---------- MCP（Streamable HTTP、POST /mcp だけ） ----------
# 返事はいつも application/json（サーバーから流すお知らせはないので、SSE の GET は 405）。
# Muse など、https の URL でつなぐ AI から使うため（Tailscale Serve などの中継を前に置く）。
# トークンはいつも必須：中継を通すと外からの接続も 127.0.0.1 からに見えるので、場所では見分けない。
#   KASANE_HTTP_HOST   待つ IP（既定 127.0.0.1。Tailscale の IP も可）
#   KASANE_HTTP_TOKEN  「Authorization: Bearer <トークン>」が合うときだけ受け付ける（ないと起動しない）

MAX_BODY = 4 * 1024 * 1024
LOOPBACK = {'127.0.0.1', 'localhost', '::1', '[::1]'}


def _host_only(h):
    h = (h or '').strip().lower()
    if h.startswith('['):
        return h[:h.find(']') + 1]
    return h.rsplit(':', 1)[0] if h.count(':') == 1 else h


def make_http_handler(token):
    import hmac
    from http.server import BaseHTTPRequestHandler
    from urllib.parse import urlparse
    if not token:
        raise ValueError('トークンがありません')

    class Handler(BaseHTTPRequestHandler):
        server_version = 'kasane-mcp'
        sys_version = ''
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):   # トークンなどは出さない
            sys.stderr.write(f'{self.client_address[0]} {self.command} {self.path.split("?")[0]} {args[1] if len(args) > 1 else ""}\n')

        def _send(self, code, body=None, headers=None):
            data = b'' if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            if body is not None:
                self.send_header('Content-Type', 'application/json; charset=utf-8')
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def _error(self, code, message, headers=None):
            self._send(code, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32000, 'message': message}}, headers)

        def _check(self):
            """パス・Origin（DNS リバインディング対策）・トークン。だめなら返事を送って False"""
            if urlparse(self.path).path.rstrip('/') != '/mcp':
                self._error(404, 'Not Found（エンドポイントは /mcp）')
                return False
            origin = self.headers.get('Origin')
            if origin and origin != 'null':
                oh = _host_only(urlparse(origin).netloc)
                if oh not in LOOPBACK and oh != _host_only(self.headers.get('Host')):
                    self._error(403, 'Forbidden origin')
                    return False
            got = self.headers.get('Authorization') or ''
            ok = got[:7].lower() == 'bearer ' and hmac.compare_digest(got[7:].strip().encode('utf-8'), token.encode('utf-8'))
            if not ok:
                self._error(401, 'Unauthorized', {'WWW-Authenticate': 'Bearer'})
                return False
            return True

        def do_POST(self):
            if not self._check():
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                self.close_connection = True
                return self._error(413 if n > MAX_BODY else 400, 'Content-Length がおかしいです')
            try:
                msg = json.loads(self.rfile.read(n).decode('utf-8'))
            except (ValueError, UnicodeDecodeError):
                return self._send(400, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}})
            if isinstance(msg, list):   # まとめて送られたとき（古い版の書き方）
                if not msg:
                    return self._send(400, {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid Request'}})
                replies = [r for r in (respond(m) for m in msg[:100]) if r is not None]
                return self._send(200, replies) if replies else self._send(202)
            reply = respond(msg)
            if reply is None:            # お知らせ・返事だけ → 202（中身なし）
                return self._send(202)
            self._send(200, reply)

        def do_GET(self):
            if self._check():
                self._send(405, None, {'Allow': 'POST'})

        def do_DELETE(self):
            if self._check():
                self._send(405, None, {'Allow': 'POST'})

    return Handler


def watch_parent(httpd):
    """アプリから起動されたとき（KASANE_PARENT_PID）：アプリが終わったら一緒に終わる"""
    pid = int(os.environ.get('KASANE_PARENT_PID') or 0)
    if not pid or os.name != 'nt':
        return
    import ctypes
    import threading
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
    if not h:
        return

    def wait():
        k32.WaitForSingleObject(ctypes.c_void_p(h), 0xFFFFFFFF)
        os._exit(0)
    threading.Thread(target=wait, daemon=True).start()


def run_http(port):
    from http.server import ThreadingHTTPServer
    host = os.environ.get('KASANE_HTTP_HOST', '127.0.0.1').strip() or '127.0.0.1'
    token = os.environ.get('KASANE_HTTP_TOKEN', '').strip()
    if len(token) < 16:
        sys.exit('KASANE_HTTP_TOKEN（16 文字以上）を決めてください。トークンなしでは待ちません')

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = False   # ほかのソフトが使っているポートに重ねない

    httpd = Server((host, port), make_http_handler(token))
    watch_parent(httpd)
    sys.stderr.write(f'MCP (HTTP) を http://{host}:{port}/mcp で待っています（認証: Bearer トークン）\n')
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if '--http' in argv:
        i = argv.index('--http')
        port = 8787
        if i + 1 < len(argv) and not argv[i + 1].startswith('-'):
            try:
                port = int(argv[i + 1])
            except ValueError:
                sys.exit('使い方: python mcp_server.py --http <ポート>')
        if not 1 <= port <= 65535:
            sys.exit('ポートは 1〜65535')
        run_http(port)
    else:
        run_stdio()


if __name__ == '__main__':
    main()
