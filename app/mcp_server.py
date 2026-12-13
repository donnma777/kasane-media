"""Kasane（写真・動画の整理）の MCP サーバー（Claude Desktop・Claude Code などの AI から使う）。
標準ライブラリだけで MCP（stdio・JSON-RPC 2.0、1 行 1 メッセージ）を話し、動いているアプリ（127.0.0.1:8785）の API を呼ぶ。

- 見せるのは、非表示にしたもの・隠すフォルダの中のものを除いた分だけ（アプリで見せているときも除く）
- 写真そのもの（サムネイル）は、設定で「Claude に写真を見せる」をオンにしたときだけ
- AI は直接書き換えない：propose_changes は「変更案」をアプリへ届けるだけで、ユーザーが画面で承認したものだけが反映される
- ファイルの削除・移動・書き換えの道具は出さない

つなぎ方：Kasane の 設定 →「Claude から操作」で登録できる（Claude Desktop・Claude Code）。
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


if __name__ == '__main__':
    run_stdio()
