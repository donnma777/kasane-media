"""USB でつないだスマホ（Android は MTP、iPhone は PTP）から写真・動画を読む。Windows の WPD（Windows Portable Devices）を使う。
読むだけ（スマホの中は変えない）。WPD は COM なので、1 本の専用スレッドからだけ呼ぶ（Kanade の mtp.py と同じ作り）。"""
import ctypes
import hashlib
import queue
import threading
from ctypes import POINTER, byref, c_ulong, c_wchar_p

CHUNK = 1024 * 1024
_api = _ty = None
_q = queue.Queue()
_thread = None
MEDIA_DIRS = {'dcim', 'pictures', 'movies', 'camera'}   # この名前のフォルダ（いちばん上）の中だけ見る


def _worker():
    import sys
    if 'comtypes' not in sys.modules:
        sys.coinit_flags = 0   # COINIT_MULTITHREADED
    import comtypes
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass
    while True:
        fn, a, kw, box, ev = _q.get()
        try:
            box['v'] = fn(*a, **kw)
        except BaseException as e:   # noqa: BLE001
            box['e'] = e
        ev.set()


def call(fn, *a, **kw):
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_worker, daemon=True, name='wpd')
        _thread.start()
    if threading.current_thread() is _thread:
        return fn(*a, **kw)
    box, ev = {}, threading.Event()
    _q.put((fn, a, kw, box, ev))
    ev.wait()
    if 'e' in box:
        raise box['e']
    return box.get('v')


def _load():
    global _api, _ty
    if _api is None:
        import comtypes.client as cc
        _api = cc.GetModule('portabledeviceapi.dll')
        _ty = cc.GetModule('portabledevicetypes.dll')
    return _api


def _key(fmtid, pid):
    from comtypes import GUID
    k = _api._tagpropertykey()
    k.fmtid = GUID(fmtid)
    k.pid = pid
    return k


OBJ = '{EF6B490D-5CD8-437A-AFFC-DA8B60EE4A3C}'
DEVP = '{26D4979A-E643-4626-9E2B-736DC0C92FDC}'
STOR = '{01A3057A-74D6-4E80-BEA7-DC4C212CE50A}'
FUNC = '{8F052D93-ABCA-4FC5-A5AC-B01DF4DBE598}'
K = {'name': (OBJ, 4), 'puid': (OBJ, 5), 'ctype': (OBJ, 7), 'size': (OBJ, 11), 'file': (OBJ, 12),
     'protocol': (DEVP, 6), 'dev_name': (DEVP, 12), 'model': (DEVP, 8),
     'desc': (STOR, 7), 'category': (FUNC, 2)}
CT_FOLDER = '{27E2E392-A111-48E0-AB0C-E17705A05F85}'
CT_FUNCTIONAL = '{99ED0160-17FF-4C44-9D98-1D7A6F941921}'
CAT_STORAGE = '{23F05BBC-15DE-4C2A-A55B-A9AF5CE412EF}'


def _values():
    import comtypes
    import comtypes.client as cc
    return cc.CreateObject(_ty.PortableDeviceValues, clsctx=comtypes.CLSCTX_INPROC_SERVER, interface=_api.IPortableDeviceValues)


def _keys(*names):
    import comtypes
    import comtypes.client as cc
    kc = cc.CreateObject(_ty.PortableDeviceKeyCollection, clsctx=comtypes.CLSCTX_INPROC_SERVER, interface=_api.IPortableDeviceKeyCollection)
    for n in names:
        kc.Add(_key(*K[n]))
    return kc


def _get(vals, name, kind='str'):
    k = _key(*K[name])
    try:
        if kind == 'str':
            return vals.GetStringValue(k)
        if kind == 'u64':
            return int(vals.GetUnsignedLargeIntegerValue(k))
        if kind == 'guid':
            return str(vals.GetGuidValue(k)).upper()
    except Exception:
        return None


_open = {}


def _device(pnp):
    import comtypes
    import comtypes.client as cc
    d = _open.get(pnp)
    if d is None:
        d = cc.CreateObject(_api.PortableDevice, clsctx=comtypes.CLSCTX_INPROC_SERVER, interface=_api.IPortableDevice)
        d.Open(pnp, _values())
        _open[pnp] = d
    return d


def _pnp_ids():
    import comtypes
    import comtypes.client as cc
    mgr = cc.CreateObject(_api.PortableDeviceManager, clsctx=comtypes.CLSCTX_INPROC_SERVER, interface=_api.IPortableDeviceManager)
    mgr.RefreshDeviceList()
    n = c_ulong(0)
    mgr._IPortableDeviceManager__com_GetDevices(POINTER(c_wchar_p)(), byref(n))
    if not n.value:
        return mgr, []
    arr = (c_wchar_p * n.value)()
    mgr._IPortableDeviceManager__com_GetDevices(ctypes.cast(arr, POINTER(c_wchar_p)), byref(n))
    return mgr, [arr[i] for i in range(n.value)]


def _friendly(mgr, pnp):
    n = c_ulong(0)
    try:
        mgr._IPortableDeviceManager__com_GetDeviceFriendlyName(pnp, None, byref(n))
        buf = (ctypes.c_ushort * (n.value + 1))()
        mgr._IPortableDeviceManager__com_GetDeviceFriendlyName(pnp, buf, byref(n))
        return ctypes.wstring_at(ctypes.addressof(buf)).strip()
    except Exception:
        return ''


def _children(content, parent):
    en = content.EnumObjects(0, parent, None)
    out = []
    while True:
        oid, got = en.Next(1)
        if not got:
            break
        out.append(oid)
    return out


def _scan():
    _load()
    mgr, ids = _pnp_ids()
    out, waiting = [], []
    for pnp in ids:
        try:
            content = _device(pnp).Content()
            props = content.Properties()
            dv = props.GetValues('DEVICE', _keys('protocol', 'dev_name', 'model'))
            proto = (_get(dv, 'protocol') or '').upper()
            if not (proto.startswith('MTP') or proto.startswith('PTP')):
                continue   # USB メモリ・SD カードは、ドライブのほうで出す
            name = _friendly(mgr, pnp) or _get(dv, 'dev_name') or _get(dv, 'model') or 'スマホ'
            found = False
            for sid in _children(content, 'DEVICE'):
                sv = props.GetValues(sid, _keys('ctype', 'category', 'desc', 'puid', 'name'))
                if _get(sv, 'ctype', 'guid') != CT_FUNCTIONAL or _get(sv, 'category', 'guid') != CAT_STORAGE:
                    continue
                found = True
                desc = _get(sv, 'desc') or _get(sv, 'name') or ''
                uid = hashlib.sha1(f"{pnp.lower()}|{_get(sv, 'puid') or sid}".encode()).hexdigest()[:10].upper()
                out.append({'id': 'M' + uid, 'label': f'{name}（{desc}）' if desc else name, 'kind': 'wpd', 'pnp': pnp, 'sid': sid})
            if not found:
                waiting.append(name)   # ロック中・「充電だけ」のときは中が見えない
        except Exception:
            _open.pop(pnp, None)
    return out, waiting


def devices():
    """つながっているスマホ（ストレージごと）と、中が見えないスマホの名前"""
    try:
        return call(_scan)
    except Exception as e:
        print('スマホを探せませんでした:', e)
        return [], []


def _list(dev, exts):
    content = _device(dev['pnp']).Content()
    props = content.Properties()
    keys = _keys('name', 'file', 'size', 'ctype')
    out = []
    stack = []
    for oid in _children(content, dev['sid']):
        v = props.GetValues(oid, keys)
        nm = _get(v, 'file') or _get(v, 'name') or ''
        if _get(v, 'ctype', 'guid') == CT_FOLDER and nm.lower() in MEDIA_DIRS:
            stack.append((nm, oid))
    while stack:
        rel, oid = stack.pop()
        for c in _children(content, oid):
            v = props.GetValues(c, keys)
            nm = _get(v, 'file') or _get(v, 'name') or ''
            if not nm:
                continue
            r = rel + '\\' + nm
            if _get(v, 'ctype', 'guid') == CT_FOLDER:
                if not nm.startswith('.'):   # .thumbnails などは見ない
                    stack.append((r, c))
            elif '.' + nm.rsplit('.', 1)[-1].lower() in exts:
                out.append({'rel': r, 'name': nm, 'size': _get(v, 'size', 'u64') or 0, 'oid': c})
    return out


def list_media(dev, exts):
    """DCIM・Pictures・Movies の中の写真・動画：[{rel, name, size, oid}]"""
    return call(_list, dev, exts)


def _copy(dev, oid, dst):
    content = _device(dev['pnp']).Content()
    res = content.Transfer()
    key = _api._tagpropertykey()
    from comtypes import GUID
    key.fmtid = GUID('{E81E79BE-34F0-41BF-B53F-F1A06AE87842}')   # WPD_RESOURCE_DEFAULT
    key.pid = 0
    stream = POINTER(_api.IStream)()
    bufsize = c_ulong(0)
    res._IPortableDeviceResources__com_GetStream(oid, byref(key), 0, byref(bufsize), byref(stream))   # STGM_READ
    n = max(bufsize.value, CHUNK)
    buf = (ctypes.c_ubyte * n)()
    with open(dst, 'wb') as f:
        while True:
            got = c_ulong(0)
            stream._ISequentialStream__com_RemoteRead(buf, n, byref(got))
            if not got.value:
                break
            f.write(bytes(buf[:got.value]))


def copy(dev, oid, dst):
    """スマホの中のファイルを dst へコピーする"""
    call(_copy, dev, oid, dst)
