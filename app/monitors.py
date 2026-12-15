"""画面（ディスプレイ）の一覧と、画面ごとの背景（Windows の IDesktopWallpaper）。全画面のアプリが動いているか。

IDesktopWallpaper は COM なので、呼ぶのは wallpaper.py の裏の 1 本のスレッドだけにする（スレッドごとに作る）。
確かめ用：KASANE_WALLPAPER_FAKE=1 なら本物の背景は変えない。画面は
KASANE_FAKE_MONITORS="1920x1080+0+0,3840x2160+1920-503" のように決められる（なければこの 2 つ）。
KASANE_FAKE_BUSY に書いたファイルがあれば「全画面のアプリが動いている」ことにする。"""
import ctypes
import os
import re
import threading
import uuid
from ctypes import wintypes as W, POINTER, byref, c_void_p, c_uint, c_int, c_wchar_p, HRESULT, WINFUNCTYPE

FAKE = bool(os.environ.get('KASANE_WALLPAPER_FAKE'))
_fake = {'walls': {}, 'pos': 4}
_local = threading.local()

DWPOS_FILL = 4


class _GUID(ctypes.Structure):
    _fields_ = [('b', ctypes.c_ubyte * 16)]


def _guid(s):
    g = _GUID()
    ctypes.memmove(g.b, uuid.UUID(s).bytes_le, 16)
    return g


CLSID = _guid('{C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD}')
IID = _guid('{B92B56A9-8B55-4E14-9A89-0199BBB6F93B}')
# IDesktopWallpaper の並び（IUnknown の 3 つのあと）
SET_WALL, GET_WALL, PATH_AT, PATH_COUNT, GET_RECT, SET_POS, GET_POS = 3, 4, 5, 6, 7, 10, 11


def _dw():
    p = getattr(_local, 'dw', None)
    if p:
        return p
    ctypes.windll.ole32.CoInitializeEx(None, 2)   # このスレッドで COM を使う（もう使っていれば何もしない）
    p = c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(byref(CLSID), None, 0x17, byref(IID), byref(p))
    if hr != 0:
        raise OSError(f'IDesktopWallpaper を使えません（{hr & 0xffffffff:#x}）')
    _local.dw = p
    return p


def _call(i, argtypes, *args):
    p = _dw()
    vt = ctypes.cast(ctypes.cast(p, POINTER(c_void_p))[0], POINTER(c_void_p))
    return WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vt[i])(p, *args)


def _take(s):
    """COM が作った文字列を読んで、メモリを返す"""
    try:
        return ctypes.wstring_at(s) if s.value else ''
    finally:
        if s.value:
            ctypes.windll.ole32.CoTaskMemFree(s)


def _fake_list():
    spec = os.environ.get('KASANE_FAKE_MONITORS') or '1920x1080+0+0,3840x2160+1920-503'
    out = []
    for i, part in enumerate(spec.split(',')):
        m = re.fullmatch(r'\s*(\d+)x(\d+)([+-]\d+)([+-]\d+)\s*', part)
        if m:
            w, h, x, y = (int(v) for v in m.groups())
            out.append({'id': f'\\\\?\\FAKE#{i}', 'rect': [x, y, x + w, y + h]})
    return out


def list_monitors():
    """[{id, rect:[左,上,右,下], w, h, n（左から 1, 2…）, primary}]。つながっていない画面は入れない"""
    if FAKE:
        out = _fake_list()
    else:
        out = []
        n = c_uint()
        _call(PATH_COUNT, [POINTER(c_uint)], byref(n))
        for i in range(n.value):
            s = c_void_p()
            try:
                _call(PATH_AT, [c_uint, POINTER(c_void_p)], i, byref(s))
            except OSError:
                continue
            mid = _take(s)
            r = W.RECT()
            try:
                _call(GET_RECT, [c_wchar_p, POINTER(W.RECT)], mid, byref(r))
            except OSError:
                continue
            if mid and r.right > r.left and r.bottom > r.top:
                out.append({'id': mid, 'rect': [r.left, r.top, r.right, r.bottom]})
    out.sort(key=lambda m: (m['rect'][0], m['rect'][1]))
    for i, m in enumerate(out):
        l, t, r, b = m['rect']
        m.update(n=i + 1, w=r - l, h=b - t, primary=(l, t) == (0, 0))
    if out and not any(m['primary'] for m in out):
        out[0]['primary'] = True
    return out


def get_wall(mid):
    if FAKE:
        return _fake['walls'].get(mid, 'C:\\Windows\\Web\\Wallpaper\\Windows\\img0.jpg')
    s = c_void_p()
    _call(GET_WALL, [c_wchar_p, POINTER(c_void_p)], mid, byref(s))
    return _take(s)


def set_wall(mid, path):
    if FAKE:
        _fake['walls'][mid] = path
        print('WALLPAPER_FAKE', mid, path, flush=True)
        return
    _call(SET_WALL, [c_wchar_p, c_wchar_p], mid, path)


def get_pos():
    if FAKE:
        return _fake['pos']
    v = c_int()
    _call(GET_POS, [POINTER(c_int)], byref(v))
    return v.value


def set_pos(v):
    if FAKE:
        _fake['pos'] = v
        return
    _call(SET_POS, [c_int], int(v))


def busy():
    """全画面のゲーム・動画・プレゼンが動いている、か画面が鍵をかけてある：理由の文字。なければ ''"""
    if FAKE:
        f = os.environ.get('KASANE_FAKE_BUSY')
        return 'full' if f and os.path.exists(f) else ''
    v = c_int()
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(byref(v)) != 0:
            return ''
    except (OSError, AttributeError):
        return ''
    return {1: 'locked', 2: 'full', 3: 'game', 4: 'present'}.get(v.value, '')
