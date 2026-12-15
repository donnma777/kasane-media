"""デスクトップのアイコンの後ろに Kasane の窓を置いて、写真・動画を出す（Windows の背景の設定は変えない）。

server.py（wallpaper.py）が別のプロセスで動かし、やめるときは終わらせる。Kasane が止まったら自分で終わる。
画面ごとに窓を 1 つ。中身は Kasane の /static/desk.html（写真を先に読んでから、ふわっと替える）。

使い方：python desk.py http://127.0.0.1:8785
確かめ用：--probe なら窓を作って置いたあと、置けたかを表示して 8 秒で終わる。"""
import ctypes
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from ctypes import wintypes as W

u = ctypes.windll.user32
try:   # 画面ごとの拡大率にかかわらず、本当の画素で数える（pywebview より先に）
    u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except (OSError, AttributeError):
    pass

LONG_PTR = ctypes.c_ssize_t
u.GetWindowLongPtrW.restype = LONG_PTR
u.GetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int]
u.SetWindowLongPtrW.restype = LONG_PTR
u.SetWindowLongPtrW.argtypes = [W.HWND, ctypes.c_int, LONG_PTR]
u.FindWindowExW.restype = W.HWND
u.FindWindowExW.argtypes = [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR]
u.FindWindowW.restype = W.HWND
u.SetParent.restype = W.HWND
u.SetParent.argtypes = [W.HWND, W.HWND]
u.GetParent.restype = W.HWND
u.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
u.SendMessageTimeoutW.argtypes = [W.HWND, ctypes.c_uint, W.WPARAM, W.LPARAM, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_CLIPSIBLINGS, WS_CLIPCHILDREN = 0x40000000, 0x04000000, 0x02000000
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_NOREDIRECTIONBITMAP = 0x80000, 0x80, 0x08000000, 0x200000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x20, 0x40
HWND_TOP, HWND_BOTTOM = 0, 1

BASE = (sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].startswith('http') else 'http://127.0.0.1:8785').rstrip('/')
PROBE = '--probe' in sys.argv


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as r:
        return json.loads(r.read().decode('utf-8'))


def desktop():
    """(親にする窓, アイコンの窓, 背景を描く WorkerW, 新しいつくりか)"""
    progman = u.FindWindowW('Progman', None)
    res = ctypes.c_size_t()
    u.SendMessageTimeoutW(progman, 0x052C, 0xD, 0x1, 0, 1000, ctypes.byref(res))   # 背景を描く WorkerW を作ってもらう
    raised = bool(u.GetWindowLongPtrW(progman, GWL_EXSTYLE) & WS_EX_NOREDIRECTIONBITMAP)
    defview = u.FindWindowExW(progman, None, 'SHELLDLL_DefView', None)
    workerw = u.FindWindowExW(progman, None, 'WorkerW', None) if raised else None
    if raised and workerw:   # Windows 11 24H2 から：Progman の中に アイコン・WorkerW がある
        return progman, defview, workerw, True
    # 前のつくり：アイコンの入った最上位の窓の、次の WorkerW
    found = {}

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):
        dv = u.FindWindowExW(h, None, 'SHELLDLL_DefView', None)
        if dv:
            found['dv'] = dv
            found['w'] = u.FindWindowExW(None, h, 'WorkerW', None)
        return True
    u.EnumWindows(each, 0)
    return (found.get('w') or progman), found.get('dv') or defview, found.get('w'), False


class MARGINS(ctypes.Structure):
    _fields_ = [('l', ctypes.c_int), ('r', ctypes.c_int), ('t', ctypes.c_int), ('b', ctypes.c_int)]


def attach(hwnd, rect):
    parent, defview, workerw, raised = desktop()
    u.SetWindowLongPtrW(hwnd, GWL_STYLE, WS_CHILD | WS_CLIPSIBLINGS | WS_CLIPCHILDREN)
    u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | (WS_EX_LAYERED if raised else 0))
    if raised:   # Progman の中では、重ねる窓（不透明）にしないと描かれない
        u.SetLayeredWindowAttributes(hwnd, 0, 255, 2)
    try:   # 枠なしの窓は上に 1 画素の透ける枠がある（pywebview）。後ろの背景が線で見えるので消す
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(0, 0, 0, 0)))
    except OSError:
        pass
    u.SetParent(hwnd, parent)
    place(hwnd, rect, parent, defview, workerw, raised)
    return parent, defview, workerw, raised


def place(hwnd, rect, parent, defview, workerw, raised):
    l, t, r, b = rect
    pt = W.POINT(l, t)
    u.ScreenToClient(parent, ctypes.byref(pt))
    after = defview if raised and defview else HWND_TOP   # アイコンのすぐ下、背景（WorkerW）の上
    u.SetWindowPos(hwnd, after, pt.x, pt.y, r - l, b - t, SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
    if raised and workerw:
        u.SetWindowPos(workerw, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def main():
    import webview
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)   # 優先度を下げる
    except OSError:
        pass
    mons = get('/api/desk/mons')['mons']
    if not mons:
        return
    wins = []
    for mo in mons:
        l, t, r, b = mo['rect']
        w = webview.create_window(f"Kasane 背景 {mo['n']}", f"{BASE}/static/desk.html?mon={urllib.parse.quote(mo['id'], safe='')}" + ('&probe=1' if PROBE else ''),
                                  hidden=True, frameless=True, focus=False, background_color='#000000',
                                  x=l, y=t, width=r - l, height=b - t, min_size=(64, 64))
        wins.append((w, mo))
    state = {'hwnds': [], 'parent': None}

    def run():
        for w, mo in wins:
            w.events.before_show.wait(30)
            for _ in range(100):
                if getattr(w, 'native', None) is not None:
                    break
                time.sleep(0.05)
            h = W.HWND(int(w.native.Handle.ToInt64()))
            d = attach(h, mo['rect'])
            state['parent'] = d[0]
            state['hwnds'].append(h)
            # WinForms にも「見えている」と知らせる（隠して作ったので、そのままだと WebView2 が描かない）。
            # Show() や Activate() は使わない（ほかの窓から入力を取ってしまう）
            from System import Action
            f = w.native
            f.Invoke(Action(lambda: setattr(f, 'Visible', True)))
            place(h, mo['rect'], *d)   # 見せたときに WinForms が位置を変えていても、置き直す
        if PROBE:
            fg = u.GetForegroundWindow()
            time.sleep(4)
            print('PROBE foreground kept', u.GetForegroundWindow() == fg, flush=True)
            try:   # 画面に出ている色を数える（確かめ用はマゼンタ一色）。絵は保存しない
                from PIL import ImageGrab
                im = ImageGrab.grab(all_screens=True)
                px = im.load()
                W_, H_ = im.size
                mag = sum(1 for x in range(0, W_, 8) for y in range(0, H_, 8) if px[x, y][:3] == (255, 0, 255))
                vy = -u.GetSystemMetrics(77)   # 全部の画面の絵は、いちばん上の画面の上から始まる
                top = [(px[x, vy][:3], px[x, vy + 1][:3], px[x, vy + 2][:3]) for x in range(0, min(W_, 1920), 240)]
                print('PROBE magenta samples', mag, 'of', (W_ // 8) * (H_ // 8), 'top row', top, flush=True)
            except Exception as e:
                print('PROBE grab', e, flush=True)
            for h in state['hwnds']:
                r = W.RECT()
                u.GetWindowRect(h, ctypes.byref(r))
                print('PROBE', h.value, 'parent', u.GetParent(h), 'want', state['parent'], 'visible', u.IsWindowVisible(h),
                      'rect', (r.left, r.top, r.right, r.bottom), flush=True)

                @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
                def each(c, _):
                    b = ctypes.create_unicode_buffer(128)
                    u.GetClassNameW(c, b, 128)
                    cr = W.RECT()
                    u.GetWindowRect(c, ctypes.byref(cr))
                    print('   child', b.value, (cr.left, cr.top, cr.right, cr.bottom), 'visible', u.IsWindowVisible(c), flush=True)
                    return True
                u.EnumChildWindows(h, each, 0)
            time.sleep(4)
            os._exit(0)
        watch()

    def watch():
        """Kasane が止まった・エクスプローラーが作り直された（窓が消えた）ら終わる（Kasane がまた動かす）"""
        miss = 0
        while True:
            time.sleep(3)
            if any(not u.IsWindow(h) or not u.GetParent(h) for h in state['hwnds']):
                os._exit(3)
            try:
                get('/api/desk/mons')
                miss = 0
            except Exception:
                miss += 1
                if miss >= 3:
                    os._exit(0)

    webview.start(run, gui='edgechromium', private_mode=True)


if __name__ == '__main__':
    main()
