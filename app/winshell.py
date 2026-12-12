"""Windows のエクスプローラーと同じしくみで、サムネイルと情報（撮った日・長さ・大きさ）を読む。
HEIC（iPhone の写真）や動画も、Windows が読める形ならサムネイルにできる。
.NET や PowerShell は使わず、Windows の機能を直接呼ぶ（スマート アプリ コントロールに止められないように）。"""
import ctypes
import os
import threading
import uuid
from ctypes import (HRESULT, POINTER, WINFUNCTYPE, Structure, byref, c_long, c_ubyte, c_uint, c_ulong, c_ulonglong,
                    c_ushort, c_void_p, c_wchar_p, sizeof)

ole32 = ctypes.windll.ole32
shell32 = ctypes.windll.shell32
gdi32 = ctypes.windll.gdi32
user32 = ctypes.windll.user32


class GUID(Structure):
    _fields_ = [('a', c_ulong), ('b', c_ushort), ('c', c_ushort), ('d', c_ubyte * 8)]


def guid(s):
    u = uuid.UUID(s)
    g = GUID(u.time_low, u.time_mid, u.time_hi_version)
    g.d[:] = list(u.bytes[8:])
    return g


class SIZE(Structure):
    _fields_ = [('cx', c_long), ('cy', c_long)]


class PROPERTYKEY(Structure):
    _fields_ = [('fmtid', GUID), ('pid', c_ulong)]


class PROPVARIANT(Structure):
    _fields_ = [('vt', c_ushort), ('r1', c_ushort), ('r2', c_ushort), ('r3', c_ushort), ('val', c_ulonglong), ('pad', c_void_p)]


class BITMAP(Structure):
    _fields_ = [('bmType', c_long), ('bmWidth', c_long), ('bmHeight', c_long), ('bmWidthBytes', c_long),
                ('bmPlanes', c_ushort), ('bmBitsPixel', c_ushort), ('bmBits', c_void_p)]


class BITMAPINFOHEADER(Structure):
    _fields_ = [('biSize', c_ulong), ('biWidth', c_long), ('biHeight', c_long), ('biPlanes', c_ushort), ('biBitCount', c_ushort),
                ('biCompression', c_ulong), ('biSizeImage', c_ulong), ('biXPelsPerMeter', c_long), ('biYPelsPerMeter', c_long),
                ('biClrUsed', c_ulong), ('biClrImportant', c_ulong)]


IID_IMAGE_FACTORY = guid('bcc18b79-ba16-442f-80c4-8a59c30c463b')   # IShellItemImageFactory
IID_PROPERTY_STORE = guid('886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99')  # IPropertyStore

_MEDIA = guid('64440490-4C8B-11D1-8B70-080036B11A03')
_VIDEO = guid('64440491-4C8B-11D1-8B70-080036B11A03')
_IMAGE = guid('6444048F-4C8B-11D1-8B70-080036B11A03')
_PHOTO = guid('14B81DA1-0135-4D31-96D9-6CBFC9671A99')
_ENCODED = guid('2E4B640D-5019-46D8-8881-55414CC5CAA0')
KEYS = {
    'duration': (_MEDIA, 3),         # 100 ナノ秒
    'vwidth': (_VIDEO, 3), 'vheight': (_VIDEO, 4),
    'iwidth': (_IMAGE, 3), 'iheight': (_IMAGE, 4),
    'taken': (_PHOTO, 36867),        # 撮った日（FILETIME）
    'encoded': (_ENCODED, 100),      # 動画を撮った日（FILETIME）
    'camera': (_PHOTO, 272),
}

_tls = threading.local()


def _com():
    if not getattr(_tls, 'ok', False):
        ole32.CoInitializeEx(None, 0x2)   # COINIT_APARTMENTTHREADED
        _tls.ok = True


def _method(obj, i, *argtypes):
    vtbl = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    return WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vtbl[i])


def _release(obj):
    vtbl = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    WINFUNCTYPE(c_ulong, c_void_p)(vtbl[2])(obj)


def thumbnail(path, size=400, thumb_only=True):
    """サムネイル（PIL の Image、RGB）。Windows が作れなければ None"""
    from PIL import Image
    _com()
    path = os.path.abspath(path)   # 「/」の区切りは読めない
    fac = c_void_p()
    if shell32.SHCreateItemFromParsingName(c_wchar_p(path), None, byref(IID_IMAGE_FACTORY), byref(fac)) != 0 or not fac:
        return None
    hbmp = c_void_p()
    try:
        flags = 0x8 if thumb_only else 0x0   # SIIGBF_THUMBNAILONLY：アイコンは返さない
        try:
            _method(fac, 3, SIZE, c_uint, POINTER(c_void_p))(fac, SIZE(size, size), flags, byref(hbmp))
        except OSError:
            return None
        if not hbmp:
            return None
        bm = BITMAP()
        gdi32.GetObjectW(hbmp, sizeof(bm), byref(bm))
        w, h = bm.bmWidth, abs(bm.bmHeight)
        if w <= 0 or h <= 0:
            return None
        bi = BITMAPINFOHEADER(sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        hdc = user32.GetDC(None)
        try:
            got = gdi32.GetDIBits(hdc, hbmp, 0, h, buf, byref(bi), 0)
        finally:
            user32.ReleaseDC(None, hdc)
        if not got:
            return None
        return Image.frombuffer('RGB', (w, h), buf.raw, 'raw', 'BGRX', 0, 1).copy()
    finally:
        if hbmp:
            gdi32.DeleteObject(hbmp)
        _release(fac)


def _filetime(v):
    return (v - 116444736000000000) / 10_000_000 if v else None


def props(path):
    """情報：{'duration': 秒, 'width', 'height', 'taken': UNIX 時刻, 'camera'}（読めたものだけ）"""
    _com()
    path = os.path.abspath(path)
    store = c_void_p()
    if shell32.SHGetPropertyStoreFromParsingName(c_wchar_p(path), None, 0, byref(IID_PROPERTY_STORE), byref(store)) != 0 or not store:
        return {}
    out = {}
    try:
        get = _method(store, 5, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))
        for name, (fmtid, pid) in KEYS.items():
            pv = PROPVARIANT()
            try:
                if get(store, byref(PROPERTYKEY(fmtid, pid)), byref(pv)) != 0:
                    continue
            except OSError:
                continue
            try:
                if pv.vt in (19, 18, 21, 20):   # UI4・UI2・UI8・I8
                    out[name] = int(pv.val & (0xFFFFFFFF if pv.vt in (19, 18) else 0xFFFFFFFFFFFFFFFF))
                elif pv.vt == 64:               # FILETIME
                    out[name] = _filetime(pv.val)
                elif pv.vt == 31 and pv.val:    # 文字（LPWSTR）
                    out[name] = ctypes.wstring_at(pv.val)
            finally:
                ole32.PropVariantClear(byref(pv))
    finally:
        _release(store)
    r = {}
    if out.get('duration'):
        r['duration'] = out['duration'] / 10_000_000
    w, h = out.get('vwidth') or out.get('iwidth'), out.get('vheight') or out.get('iheight')
    if w and h:
        r['width'], r['height'] = w, h
    t = out.get('taken') or out.get('encoded')
    if t and t > 0:
        r['taken'] = t
    if out.get('camera'):
        r['camera'] = out['camera'].strip()
    return r
