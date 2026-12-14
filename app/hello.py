"""Windows Hello（顔・指紋・PC の PIN）で、本人が PC の前にいるか確かめる。

Windows の UserConsentVerifier を ctypes で直接呼ぶ（追加のパッケージはいらない）。
窓（hwnd）があれば、その窓の上に確認画面を出す（IUserConsentVerifierInterop）。

試すとき：環境変数 KASANE_HELLO_FAKE=ok / cancel / none（本物の確認画面を出さない）
"""
import ctypes
import os
import time
import uuid
from ctypes import HRESULT, POINTER, WINFUNCTYPE, byref, c_int, c_uint, c_void_p, c_wchar_p

CLASS = 'Windows.Security.Credentials.UI.UserConsentVerifier'
IID_STATICS = '{AF4F3F91-564C-4DDC-B8B5-973447627C65}'   # IUserConsentVerifierStatics
IID_INTEROP = '{39E050C3-4E74-441A-8DC0-B81104DF949C}'   # IUserConsentVerifierInterop
IID_ASYNCINFO = '{00000036-0000-0000-C000-000000000046}'
IID_OP_RESULT = '{FD596FFD-2318-558F-9DBE-D21DF43764A5}'  # IAsyncOperation<UserConsentVerificationResult>

AVAIL = {0: 'ok', 1: 'この PC に顔・指紋の読み取りがありません', 2: 'Windows Hello がまだ設定されていません（Windows の設定 → アカウント → サインイン オプション）',
         3: 'Windows Hello が使えないようになっています（管理者の設定）', 4: 'Windows Hello がほかで使われています'}
RESULT = {0: 'ok', 1: 'この PC に顔・指紋の読み取りがありません', 2: 'Windows Hello がまだ設定されていません', 3: 'Windows Hello が使えないようになっています',
          4: 'Windows Hello がほかで使われています', 5: '何度も失敗したので、いまは使えません', 6: 'やめました'}


class GUID(ctypes.Structure):
    _fields_ = [('b', ctypes.c_ubyte * 16)]


def _guid(s):
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


def _vcall(p, i, argtypes, *args):
    vt = ctypes.cast(ctypes.cast(p, POINTER(c_void_p))[0], POINTER(c_void_p))
    return WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vt[i])(p, *args)


def _release(p):
    if p:
        vt = ctypes.cast(ctypes.cast(p, POINTER(c_void_p))[0], POINTER(c_void_p))
        WINFUNCTYPE(c_uint, c_void_p)(vt[2])(p)


def _qi(p, iid):
    out = c_void_p()
    _vcall(p, 0, [POINTER(GUID), POINTER(c_void_p)], byref(_guid(iid)), byref(out))
    return out


class _Hstr:
    def __init__(self, s):
        self.h = c_void_p()
        ctypes.windll.combase.WindowsCreateString(c_wchar_p(s), c_uint(len(s)), byref(self.h))

    def __del__(self):
        if self.h:
            ctypes.windll.combase.WindowsDeleteString(self.h)


def _wait(op, timeout):
    """IAsyncOperation<enum> を待って、結果（int）を返す"""
    info = _qi(op, IID_ASYNCINFO)
    try:
        end = time.time() + timeout
        st = c_int(0)
        while True:
            _vcall(info, 7, [POINTER(c_int)], byref(st))   # get_Status
            if st.value != 0:
                break
            if time.time() > end:
                _vcall(info, 9, [])   # Cancel
                raise TimeoutError('Windows Hello の返事がありません')
            time.sleep(0.05)
        if st.value != 1:
            raise OSError('Windows Hello で確かめられませんでした')
        r = c_int(0)
        _vcall(op, 8, [POINTER(c_int)], byref(r))   # GetResults
        return r.value
    finally:
        _release(info)


def _run(fn):
    co = ctypes.windll.combase
    co.RoInitialize.restype = ctypes.c_long
    hr = co.RoInitialize(1)   # MTA（すでに決まっていればそのまま）
    try:
        return fn()
    finally:
        if hr in (0, 1):
            co.RoUninitialize()


def _factory(iid):
    f = c_void_p()
    name = _Hstr(CLASS)
    ctypes.windll.combase.RoGetActivationFactory.restype = HRESULT
    ctypes.windll.combase.RoGetActivationFactory(name.h, byref(_guid(iid)), byref(f))
    return f


_cache = {'t': 0, 'v': None}


def available():
    """(使えるか, 使えないときの理由)。数十ミリ秒かかるので 1 分覚えておく"""
    fake = os.environ.get('KASANE_HELLO_FAKE')
    if fake:
        return (fake != 'none', '' if fake != 'none' else AVAIL[2])
    if os.name != 'nt':
        return (False, 'Windows だけで使えます')
    if _cache['v'] and time.time() - _cache['t'] < 60:
        return _cache['v']

    def go():
        f = _factory(IID_STATICS)
        op = c_void_p()
        try:
            _vcall(f, 6, [POINTER(c_void_p)], byref(op))   # CheckAvailabilityAsync
            return _wait(op, 15)
        finally:
            _release(op)
            _release(f)
    try:
        a = _run(go)
        v = (a == 0, AVAIL.get(a, f'Windows Hello が使えません（{a}）') if a else '')
    except Exception as e:
        v = (False, f'Windows Hello を呼べませんでした（{e}）')
    _cache.update(t=time.time(), v=v)
    return v


def verify(message, hwnd=None, timeout=180):
    """(確かめられたか, だめなときの理由)。確認画面が閉じるまで待つ"""
    fake = os.environ.get('KASANE_HELLO_FAKE')
    if fake:
        return (fake == 'ok', '' if fake == 'ok' else RESULT[6 if fake == 'cancel' else 2])

    def go():
        op = c_void_p()
        msg = _Hstr(message)
        if hwnd:
            f = _factory(IID_INTEROP)
            try:   # RequestVerificationForWindowAsync(hwnd, message, riid, out)
                _vcall(f, 6, [c_void_p, c_void_p, POINTER(GUID), POINTER(c_void_p)], c_void_p(hwnd), msg.h, byref(_guid(IID_OP_RESULT)), byref(op))
            finally:
                _release(f)
        else:
            f = _factory(IID_STATICS)
            try:   # RequestVerificationAsync(message, out)
                _vcall(f, 7, [c_void_p, POINTER(c_void_p)], msg.h, byref(op))
            finally:
                _release(f)
        try:
            return _wait(op, timeout)
        finally:
            _release(op)
    try:
        r = _run(go)
    except Exception as e:
        return (False, f'Windows Hello を呼べませんでした（{e}）')
    return (r == 0, RESULT.get(r, f'確かめられませんでした（{r}）') if r else '')
