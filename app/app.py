"""Kasane（重）のアプリ本体。自分のウィンドウ（Edge WebView2）で開く。
pythonw.exe で起動すると黒いウィンドウは出ない。"""
import ctypes
import json
import os
import sys
import threading
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)   # 一番上のフォルダ（data・.venv・配る用の Kasane.exe・python はここ）
DATA = os.path.join(ROOT, 'data')
ICON = os.path.join(BASE, 'static', 'icon.ico')
WIN_STATE = os.path.join(DATA, 'window.json')
from make_shortcut import APP_ID  # noqa: E402
os.makedirs(DATA, exist_ok=True)

# pythonw では print やエラーの出し先がないので、ログに書く
if sys.stdout is None or sys.stderr is None:
    _log = open(os.path.join(DATA, 'app.log'), 'a', encoding='utf-8', buffering=1)
    sys.stdout = sys.stderr = _log

if __name__ == '__main__':   # エクスプローラーから開いたとき、もう開いていればすぐ渡して終わる
    import filereg  # noqa: E402
    import portconf  # noqa: E402
    _mode, _paths = filereg.parse_args(sys.argv[1:], ('open',))
    if _paths and filereg.forward(portconf.read(), {'paths': _paths}):
        sys.exit(0)

import webview  # noqa: E402

import server  # noqa: E402
import tray  # noqa: E402


def message(text):
    ctypes.windll.user32.MessageBoxW(None, text, 'Kasane', 0x40)


def send_to_running_app(paths):
    """もう開いている Kasane に、エクスプローラーで開いたファイルを渡す（起動の途中かもしれないので少し待つ）"""
    import time
    body = json.dumps({'paths': paths}).encode('utf-8')
    for _ in range(30):
        req = urllib.request.Request(server.URL + 'api/open-files', data=body, method='POST',
                                     headers={'X-MP': '1', 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=5):
                return True
        except Exception:
            time.sleep(0.5)
    return False


def ask_running_app_to_focus():
    req = urllib.request.Request(server.URL + 'api/focus', data=b'{}', method='POST',
                                 headers={'X-MP': '1', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=3):
            return True
    except Exception:
        return False


def load_state():
    try:
        with open(WIN_STATE, encoding='utf-8') as f:
            st = json.load(f)
        # 画面の外に出ていたら使わない
        u = ctypes.windll.user32
        sw, sh, vx, vy = u.GetSystemMetrics(78), u.GetSystemMetrics(79), u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        if not (vx - 100 <= st['x'] < vx + sw - 100 and vy - 10 <= st['y'] < vy + sh - 100):
            st.pop('x'), st.pop('y')
        return st
    except Exception:
        return {}


def set_fullscreen(win, on):
    """窓の全画面（枠なしで画面いっぱい）。on が None なら切り替え。今の状態を返す"""
    cur = bool(getattr(win.native, 'is_fullscreen', False)) if win.native is not None else False
    if on is None:
        on = not cur
    if bool(on) != cur:
        win.toggle_fullscreen()
    return bool(on)


def save_state(win):
    if win.native is not None and getattr(win.native, 'is_fullscreen', False):   # 全画面の大きさは覚えない
        return
    try:
        st = {'width': win.width, 'height': win.height, 'x': win.x, 'y': win.y}
        if st['width'] > 300 and st['height'] > 200 and st['x'] > -10000:
            with open(WIN_STATE, 'w', encoding='utf-8') as f:
                json.dump(st, f)
    except Exception:
        pass


def on_ui_thread(win, fn):
    if win.native is None:   # 窓がまだできていない（.NET もまだ読み込まれていない）
        return
    from System import Action
    win.native.Invoke(Action(fn))


def setup_window(win):
    """ウィンドウが出たあと：アイコンを付けて、タイトルバーを暗くする"""
    def apply():
        from System.Drawing import Icon
        win.native.Icon = Icon(ICON)
        hwnd = ctypes.c_void_p(win.native.Handle.ToInt64())
        server.HWND['h'] = hwnd.value   # Windows Hello の確認画面をこの窓の上に出す
        for attr, value in ((20, 1), (35, 0x00221B19)):   # 暗いタイトルバー・色（#191b22、BGR の順）
            v = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    try:
        on_ui_thread(win, apply)
    except Exception as e:
        print('アイコンを付けられませんでした:', e)


def focus(win):
    def apply():
        from System.Windows.Forms import FormWindowState
        form = win.native
        if form.WindowState == FormWindowState.Minimized:
            form.WindowState = FormWindowState.Normal
        form.Activate()
        form.TopMost = True   # 前に出すための小技
        form.TopMost = False
    try:
        on_ui_thread(win, apply)
    except Exception as e:
        print('前に出せませんでした:', e)


def portable_shortcut():
    """配る用の ZIP（Python ごと入り）で初めて開いたとき・フォルダを動かしたとき：ショートカットを作る（作り直す）"""
    if not os.path.isfile(os.path.join(ROOT, 'Kasane.exe')):
        return
    flag = os.path.join(DATA, 'shortcut.txt')
    try:
        with open(flag, encoding='utf-8') as f:
            if f.read().strip() == ROOT:
                return
    except OSError:
        pass

    def run():
        try:
            import make_shortcut
            make_shortcut.main()
            with open(flag, 'w', encoding='utf-8') as f:
                f.write(ROOT)
        except Exception as e:
            print('ショートカットを作れませんでした:', e)
    threading.Thread(target=run, daemon=True).start()


def pick_folder(win):
    kind = getattr(getattr(webview, 'FileDialog', None), 'FOLDER', None) or webview.FOLDER_DIALOG
    r = win.create_file_dialog(kind)
    if not r:
        return None
    return os.path.normpath(r[0] if isinstance(r, (list, tuple)) else r)


def save_file(win, filename):
    kind = getattr(webview, 'SAVE_DIALOG', None) or webview.FileDialog.SAVE
    r = win.create_file_dialog(kind, save_filename=filename, file_types=('ZIP (*.zip)',))
    if not r:
        return None
    return os.path.normpath(r[0] if isinstance(r, (list, tuple)) else r)


def clear_cache(win):
    """画面（WebView2）のキャッシュを消す（隠すフォルダに入れたとき、前に出したサムネイルが残らないように）"""
    try:
        from Microsoft.Web.WebView2.Core import CoreWebView2BrowsingDataKinds
        # CoreWebView2 は画面のスレッドでしかさわれない（取り出すところから画面のスレッドで）
        on_ui_thread(win, lambda: win.native.browser.webview.CoreWebView2.Profile.ClearBrowsingDataAsync(CoreWebView2BrowsingDataKinds.DiskCache))
    except Exception as e:
        print('キャッシュを消せませんでした:', e)


# このアプリから始めたドラッグ（外へコピー）。自分の窓に落ちたときは取り込みにしない
_own_drag = {'paths': set(), 'until': 0.0}


def own_drop(paths, now=None):
    """落とされたファイルが、このアプリからドラッグし始めたものか（ドラッグ中か、終わって 5 秒以内）"""
    import time
    now = time.time() if now is None else now
    norm = {os.path.normcase(os.path.normpath(p)) for p in paths}
    return bool(norm) and now <= _own_drag['until'] and norm <= _own_drag['paths']


def drag_files(win, paths):
    """写真・動画のファイルを、Windows のドラッグで外（デスクトップ・エクスプローラー・LINE など）へ渡す。
    外へは必ずコピーだけ（移動にすると、元の場所から消えてしまうため）"""
    from System import Action, Array, String
    from System.Windows.Forms import DataFormats, DataObject, DragDropEffects

    def button_down():
        u = ctypes.windll.user32
        vk = 0x02 if u.GetSystemMetrics(23) else 0x01   # 左右を入れ替えている人は右ボタン
        return bool(u.GetAsyncKeyState(vk) & 0x8000)

    def apply():
        import time
        try:
            # もうボタンを離していたら始めない（離したあとに始めると、次にマウスを動かした場所へ落ちてしまう）
            if not button_down():
                return
            _own_drag['paths'] = {os.path.normcase(os.path.normpath(p)) for p in paths}
            _own_drag['until'] = float('inf')   # ドラッグのあいだはずっと
            data = DataObject(DataFormats.FileDrop, Array[String](paths))
            r = win.native.DoDragDrop(data, DragDropEffects.Copy)
            print('ドラッグ:', len(paths), '件 →', r, flush=True)
        except Exception as e:
            print('ドラッグできませんでした:', e, flush=True)
        finally:
            if _own_drag['until'] == float('inf'):
                _own_drag['until'] = time.time() + 5   # 窓の「落とされた」の知らせは少し遅れて届くことがある
    win.native.BeginInvoke(Action(apply))   # 待たない（ドラッグが終わるまで戻らないため）


def clipboard_files(win, paths):
    """写真・動画のファイルをクリップボードへ（エクスプローラーで Ctrl+V するとコピーされる）"""
    def apply():
        from System.Collections.Specialized import StringCollection
        from System.Windows.Forms import Clipboard
        sc = StringCollection()
        for p in paths:
            sc.Add(p)
        Clipboard.SetFileDropList(sc)
    on_ui_thread(win, apply)


def setup_drop(win):
    """エクスプローラーから写真・動画・フォルダを落とされたとき、その場所をサーバーへ渡す（画面からは場所が見えないため）。
    pywebview が WebView2 から本当の場所を受け取ってくれる（pywebviewFullPath）"""
    from webview.dom import DOMEventHandler

    def on_drop(e):
        try:
            files = (e.get('dataTransfer') or {}).get('files') or []
            paths = [f.get('pywebviewFullPath') for f in files if f.get('pywebviewFullPath')]
            if paths and not own_drop(paths):   # 自分の写真を窓の中で動かしただけなら取り込まない
                server.dropped(paths)
        except Exception as ex:
            print('ドロップを受け取れませんでした:', ex)
    try:
        win.dom.document.events.drop += DOMEventHandler(on_drop, prevent_default=True)
    except Exception as e:
        print('ドロップの受け取りを始められませんでした:', e)


def autostart_refresh():
    try:
        import autostart
        autostart.refresh()   # フォルダを動かしていたら、サインインで開くショートカットの行き先を直す
    except Exception as e:
        print('スタートアップのショートカットを直せませんでした:', e)


def main():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)   # タスクバーで Python と別のアプリに
    except Exception:
        pass
    # Windows にサインインしたときに開いた（スタートアップのショートカット。Kasane.exe からは「startup」）
    startup = '--startup' in sys.argv or sys.argv[1:] == ['startup']
    import filereg
    _mode, paths = filereg.parse_args([a for a in sys.argv[1:] if a not in ('--startup', 'startup')], ('open',))   # エクスプローラーの「プログラムから開く」・右クリックから
    httpd = server.create_server()
    if httpd is None:
        if paths and send_to_running_app(paths):
            return
        if startup:   # もう開いている（サインインのときは前に出さずに終わる）
            return
        if not ask_running_app_to_focus():
            message(f'ポート {server.PORT} をほかのソフトが使っているため起動できません。'
                    f'（data フォルダの port.json を消すと 8785 に戻ります）')
        return
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    portable_shortcut()
    threading.Thread(target=server.filereg_refresh, daemon=True).start()
    threading.Thread(target=autostart_refresh, daemon=True).start()
    if paths:
        server.open_paths(paths)   # 画面ができたら、画面のほうから取りに来る

    st = load_state()
    quiet = startup and bool(server.lib.get_setting('autostart_minimized', False))   # サインインのとき、選んでいれば開かずにしまっておく
    to_tray = lambda: bool(server.lib.get_setting('tray_close', True))
    win = webview.create_window(
        'Kasane', server.URL,
        width=st.get('width', 1280), height=st.get('height', 820),
        x=st.get('x'), y=st.get('y'), min_size=(820, 520),
        background_color='#121318', text_select=False,
        hidden=quiet and to_tray(), minimized=quiet and not to_tray())   # トレイを使うならトレイに、使わないなら最小化で

    def first_hide():
        if not server.lib.get_setting('tray_told', False):
            server.lib.set_setting('tray_told', True)
            tr.notify('タスクトレイにしまいました。デスクトップの背景はこのまま替わります。終わるときは、ここを右クリック →「終了」')

    def tray_menu():
        w = server.WALL.conf()
        return [('Kasane を開く', tr.open, {'bold': True}), None,
                ('次の背景にする', lambda: server.WALL.set({'now': True}), {'enabled': w['on']}),
                ('デスクトップの背景を替える', lambda: server.WALL.set({'on': not server.WALL.conf()['on']}), {'checked': w['on']})]
    tr = tray.Tray(win, 'Kasane', ICON, tray_menu, close_to_tray=to_tray, on_first_hide=first_hide)

    def on_closing():
        if tr.on_closing() is False:   # トレイにしまった（閉じない）
            return False
        save_state(win)
    server.hooks['pick_folder'] = lambda: pick_folder(win)
    server.hooks['focus'] = tr.open   # トレイにしまってあっても出す
    server.hooks['save_file'] = lambda filename: save_file(win, filename)
    server.hooks['minimize'] = lambda: (set_fullscreen(win, False), win.minimize())
    server.hooks['fullscreen'] = lambda on: set_fullscreen(win, on)
    server.hooks['clear_cache'] = lambda: clear_cache(win)
    server.hooks['drag_files'] = lambda paths: drag_files(win, paths)
    server.hooks['clipboard_files'] = lambda paths: clipboard_files(win, paths)
    win.events.minimized += lambda: server.on_minimized()
    win.events.shown += lambda: setup_window(win)
    win.events.shown += tr.start
    win.events.loaded += lambda: setup_drop(win)   # 読み込み直すと消えるので毎回
    win.events.closing += on_closing
    webview.start(gui='edgechromium', private_mode=False, storage_path=os.path.join(DATA, 'webview'))
    tr.dispose()
    server.WALL.shutdown()   # アイコンの後ろの窓を止める（ZIP 版は最後に os._exit するので atexit は動かない）
    httpd.shutdown()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        message('起動できませんでした。\n' + os.path.join(DATA, 'app.log') + ' を見てください。')
