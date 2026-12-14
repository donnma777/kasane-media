"""DLNA（UPnP のメディアサーバー）。テレビ・ゲーム機・VLC などのメディアプレーヤーから、Kasane の写真・動画を見る。

「スマホで見る」の窓口（server.MobileHandler）の /dlna/ で動き、設定で「テレビなどからも見る（DLNA）」をオンにしたときだけ。
SSDP（239.255.255.250:1900）で「ここにメディアサーバーがあります」と知らせ、探しに来た機器に返事をする。
DLNA には合言葉のしくみがないので、隠したもの（隠すフォルダ・非表示）は出さない。見せる範囲は「スマホで見る」と同じ。
写真は作り直した JPEG（位置の情報なし・Kasane で回した向き・HEIC なども見られる）で渡す。動画はファイルそのまま。

フォルダの形：撮った日（年 → 月）／アルバム／フォルダ／お気に入り／動画
（Kanade の dlna.py と同じ作り。中身の組み立てだけ写真・動画向け）
"""
import email.utils
import os
import socket
import struct
import threading
import time
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

SSDP_ADDR = ('239.255.255.250', 1900)
DEV_TYPE = 'urn:schemas-upnp-org:device:MediaServer:1'
CDS = 'urn:schemas-upnp-org:service:ContentDirectory:1'
CMS = 'urn:schemas-upnp-org:service:ConnectionManager:1'
FLAGS = 'DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000'      # 動画（流す・途中から）
IMG_FLAGS = 'DLNA.ORG_OP=01;DLNA.ORG_CI=1;DLNA.ORG_FLAGS=00f00000000000000000000000000000'   # 写真（作り直した JPEG）
TN = 'DLNA.ORG_PN=JPEG_TN;' + IMG_FLAGS

SOURCE = None    # server から入れる：() → (写真・動画の並び, アルバムの並び, 読み込むフォルダ)。隠したものは入れない
VIDEO_TYPES = {}  # server から入れる


def _ver():
    try:
        from version import VERSION
        return VERSION
    except Exception:
        return '0'


SERVER_HDR = f'Windows/10 UPnP/1.0 Kasane/{_ver()}'


# ---------- 説明の XML ----------

def description(uuid, name, base):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0">
<specVersion><major>1</major><minor>0</minor></specVersion>
<device>
<deviceType>{DEV_TYPE}</deviceType>
<friendlyName>{escape(name)}</friendlyName>
<manufacturer>donnma</manufacturer>
<modelDescription>Kasane photo and video manager</modelDescription>
<modelName>Kasane</modelName>
<modelNumber>{_ver()}</modelNumber>
<UDN>uuid:{uuid}</UDN>
<dlna:X_DLNADOC>DMS-1.50</dlna:X_DLNADOC>
<iconList><icon><mimetype>image/png</mimetype><width>256</width><height>256</height><depth>32</depth><url>/dlna/icon.png</url></icon></iconList>
<serviceList>
<service><serviceType>{CDS}</serviceType><serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
<SCPDURL>/dlna/cds.xml</SCPDURL><controlURL>/dlna/cds/control</controlURL><eventSubURL>/dlna/cds/event</eventSubURL></service>
<service><serviceType>{CMS}</serviceType><serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
<SCPDURL>/dlna/cm.xml</SCPDURL><controlURL>/dlna/cm/control</controlURL><eventSubURL>/dlna/cm/event</eventSubURL></service>
</serviceList>
</device>
</root>'''


def _scpd(actions, vars_):
    acts = ''.join(f'<action><name>{n}</name><argumentList>' + ''.join(
        f'<argument><name>{a}</name><direction>{d}</direction><relatedStateVariable>{v}</relatedStateVariable></argument>' for a, d, v in args)
        + '</argumentList></action>' for n, args in actions)
    vs = ''.join(f'<stateVariable sendEvents="{"yes" if ev else "no"}"><name>{n}</name><dataType>{t}</dataType></stateVariable>' for n, t, ev in vars_)
    return ('<?xml version="1.0" encoding="UTF-8"?><scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>'
            f'<actionList>{acts}</actionList><serviceStateTable>{vs}</serviceStateTable></scpd>')


CDS_XML = _scpd([
    ('Browse', [('ObjectID', 'in', 'A_ARG_TYPE_ObjectID'), ('BrowseFlag', 'in', 'A_ARG_TYPE_BrowseFlag'), ('Filter', 'in', 'A_ARG_TYPE_Filter'),
                ('StartingIndex', 'in', 'A_ARG_TYPE_Index'), ('RequestedCount', 'in', 'A_ARG_TYPE_Count'), ('SortCriteria', 'in', 'A_ARG_TYPE_SortCriteria'),
                ('Result', 'out', 'A_ARG_TYPE_Result'), ('NumberReturned', 'out', 'A_ARG_TYPE_Count'), ('TotalMatches', 'out', 'A_ARG_TYPE_Count'),
                ('UpdateID', 'out', 'A_ARG_TYPE_UpdateID')]),
    ('GetSearchCapabilities', [('SearchCaps', 'out', 'SearchCapabilities')]),
    ('GetSortCapabilities', [('SortCaps', 'out', 'SortCapabilities')]),
    ('GetSystemUpdateID', [('Id', 'out', 'SystemUpdateID')]),
], [('A_ARG_TYPE_ObjectID', 'string', 0), ('A_ARG_TYPE_BrowseFlag', 'string', 0), ('A_ARG_TYPE_Filter', 'string', 0),
    ('A_ARG_TYPE_Index', 'ui4', 0), ('A_ARG_TYPE_Count', 'ui4', 0), ('A_ARG_TYPE_SortCriteria', 'string', 0),
    ('A_ARG_TYPE_Result', 'string', 0), ('A_ARG_TYPE_UpdateID', 'ui4', 0), ('SearchCapabilities', 'string', 0),
    ('SortCapabilities', 'string', 0), ('SystemUpdateID', 'ui4', 1)])

CM_XML = _scpd([
    ('GetProtocolInfo', [('Source', 'out', 'SourceProtocolInfo'), ('Sink', 'out', 'SinkProtocolInfo')]),
    ('GetCurrentConnectionIDs', [('ConnectionIDs', 'out', 'CurrentConnectionIDs')]),
    ('GetCurrentConnectionInfo', [('ConnectionID', 'in', 'A_ARG_TYPE_ConnectionID'), ('RcsID', 'out', 'A_ARG_TYPE_RcsID'),
                                  ('AVTransportID', 'out', 'A_ARG_TYPE_AVTransportID'), ('ProtocolInfo', 'out', 'A_ARG_TYPE_ProtocolInfo'),
                                  ('PeerConnectionManager', 'out', 'A_ARG_TYPE_ConnectionManager'), ('PeerConnectionID', 'out', 'A_ARG_TYPE_ConnectionID'),
                                  ('Direction', 'out', 'A_ARG_TYPE_Direction'), ('Status', 'out', 'A_ARG_TYPE_ConnectionStatus')]),
], [('SourceProtocolInfo', 'string', 1), ('SinkProtocolInfo', 'string', 1), ('CurrentConnectionIDs', 'string', 1),
    ('A_ARG_TYPE_ConnectionID', 'i4', 0), ('A_ARG_TYPE_RcsID', 'i4', 0), ('A_ARG_TYPE_AVTransportID', 'i4', 0),
    ('A_ARG_TYPE_ProtocolInfo', 'string', 0), ('A_ARG_TYPE_ConnectionManager', 'string', 0), ('A_ARG_TYPE_Direction', 'string', 0),
    ('A_ARG_TYPE_ConnectionStatus', 'string', 0)])


# ---------- 中身の並び（作ったら、写真・動画が変わるまで使い回す） ----------

_ix = {'key': None, 'v': None}
_ix_lock = threading.Lock()


def _taken(m):
    return m.get('taken_user') or m.get('taken') or m.get('mtime') or 0


def index(key):
    """{'items': {id: m}, 'years': {年: {月: [id]}}, 'albums': [(id, 名前, [id])], 'dirs': [(名前, [id])], 'fav': [id], 'videos': [id]}"""
    with _ix_lock:
        if _ix['key'] == key and _ix['v']:
            return _ix['v']
        ms, albums, roots = SOURCE()
        ms = sorted(ms, key=_taken)
        items = {m['id']: m for m in ms}
        years = {}
        dirs = {}
        roots = sorted(roots, key=len, reverse=True)
        for m in ms:
            d = datetime.fromtimestamp(_taken(m)) if _taken(m) else datetime(1970, 1, 1)
            years.setdefault(d.year, {}).setdefault(d.month, []).append(m['id'])
            r = next((f for f in roots if os.path.normcase(os.path.join(m['folder'], '')).startswith(os.path.normcase(os.path.join(f, '')))), None)
            rel = (os.path.basename(r.rstrip('\\/')) or r) if r else os.path.basename(m['folder'])
            if r and os.path.normcase(m['folder']) != os.path.normcase(r):
                rel += ' / ' + os.path.relpath(m['folder'], r).replace('\\', ' / ')
            dirs.setdefault(rel, []).append(m['id'])
        v = {'items': items, 'years': years,
             'albums': [(a['id'], a['name'], [i for i in a['items'] if i in items]) for a in albums],
             'dirs': sorted(dirs.items(), key=lambda x: x[0].lower()),
             'fav': [m['id'] for m in reversed(ms) if m.get('fav')],
             'videos': [m['id'] for m in reversed(ms) if m['kind'] == 'video']}
        v['albums'] = [a for a in v['albums'] if a[2]]
        _ix.update(key=key, v=v)
        return v


# ---------- DIDL-Lite ----------

BAD_XML = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]')


def _t(tag, v):
    v = BAD_XML.sub('', str(v)).strip() if v is not None else ''
    return f'<{tag}>{escape(v)}</{tag}>' if v else ''


def _dur(sec):
    sec = max(0.0, float(sec or 0))
    h, r = divmod(sec, 3600)
    mi, s = divmod(r, 60)
    return f'{int(h)}:{int(mi):02d}:{s:06.3f}'


def _container(oid, parent, title, count, cls='object.container.storageFolder'):
    return (f'<container id={quoteattr(oid)} parentID={quoteattr(parent)} restricted="1" searchable="0" childCount="{count}">'
            f'{_t("dc:title", title)}<upnp:class>{cls}</upnp:class>'
            f'{"<upnp:storageUsed>-1</upnp:storageUsed>" if cls.endswith("storageFolder") else ""}</container>')


def _item(m, parent, base):
    i = m['id']
    when = datetime.fromtimestamp(_taken(m)).strftime('%Y-%m-%dT%H:%M:%S') if _taken(m) else ''
    title = os.path.splitext(m['name'])[0]
    tn = f'<upnp:albumArtURI dlna:profileID="JPEG_TN">{base}/dlna/t/{i}.jpg</upnp:albumArtURI>'
    if m['kind'] == 'video':
        mime = VIDEO_TYPES.get(m['ext'], 'application/octet-stream')
        size = int(m.get('size') or 0)
        attr = (f' size="{size}"' if size else '') + (f' duration="{_dur(m["duration"])}"' if m.get('duration') else '')
        w, h = m.get('width') or 0, m.get('height') or 0
        if w and h:
            attr += f' resolution="{w}x{h}"'
        return (f'<item id="i:{i}" parentID={quoteattr(parent)} restricted="1">{_t("dc:title", title)}{_t("dc:date", when)}{tn}'
                f'<upnp:class>object.item.videoItem</upnp:class>'
                f'<res protocolInfo={quoteattr(f"http-get:*:{mime}:{FLAGS}")}{attr}>{base}/dlna/v/{i}.{m["ext"]}</res>'
                f'<res protocolInfo={quoteattr("http-get:*:image/jpeg:" + TN)}>{base}/dlna/t/{i}.jpg</res></item>')
    return (f'<item id="i:{i}" parentID={quoteattr(parent)} restricted="1">{_t("dc:title", title)}{_t("dc:date", when)}{tn}'
            f'<upnp:class>object.item.imageItem.photo</upnp:class>'
            f'<res protocolInfo={quoteattr("http-get:*:image/jpeg:" + IMG_FLAGS)}>{base}/dlna/p/{i}.jpg</res>'
            f'<res protocolInfo={quoteattr("http-get:*:image/jpeg:" + TN)}>{base}/dlna/t/{i}.jpg</res></item>')


ROOT = [('date', '撮った日'), ('albums', 'アルバム'), ('dirs', 'フォルダ'), ('fav', 'お気に入り'), ('videos', '動画')]


def children(ix, oid, base):
    """(親の ID, 中身を作る関数の並び)。ページの分だけ作る"""
    it = ix['items']
    items = lambda ids, parent: [(lambda m=it[i]: _item(m, parent, base)) for i in ids if i in it]   # noqa: E731
    if oid == '0':
        counts = {'date': len(ix['years']), 'albums': len(ix['albums']), 'dirs': len(ix['dirs']), 'fav': len(ix['fav']), 'videos': len(ix['videos'])}
        return '-1', [(lambda k=k, n=n: _container(k, '0', n, counts[k])) for k, n in ROOT if counts[k] or k == 'date']
    if oid == 'date':
        return '0', [(lambda y=y: _container(f'y:{y}', 'date', f'{y}年', len(ix['years'][y]))) for y in sorted(ix['years'], reverse=True)]
    if oid.startswith('y:') and oid[2:].isdigit() and int(oid[2:]) in ix['years']:
        y = int(oid[2:])
        ms = ix['years'][y]
        return 'date', [(lambda mo=mo: _container(f'm:{y}-{mo}', oid, f'{y}年{mo}月', len(ms[mo]))) for mo in sorted(ms, reverse=True)]
    mm = re.fullmatch(r'm:(\d+)-(\d+)', oid)
    if mm:
        ids = ix['years'].get(int(mm.group(1)), {}).get(int(mm.group(2)))
        return (f'y:{mm.group(1)}', items(ids, oid)) if ids else None
    if oid == 'albums':
        return '0', [(lambda a=a: _container(f'al:{a[0]}', 'albums', a[1], len(a[2]), 'object.container.album.photoAlbum')) for a in ix['albums']]
    if oid.startswith('al:'):
        a = next((a for a in ix['albums'] if f'al:{a[0]}' == oid), None)
        return ('albums', items(a[2], oid)) if a else None
    if oid == 'dirs':
        return '0', [(lambda k=k, d=d: _container(f'd:{k}', 'dirs', d[0], len(d[1]))) for k, d in enumerate(ix['dirs'])]
    if oid.startswith('d:') and oid[2:].isdigit() and int(oid[2:]) < len(ix['dirs']):
        return 'dirs', items(ix['dirs'][int(oid[2:])][1], oid)
    if oid in ('fav', 'videos'):
        return '0', items(ix[oid], oid)
    return None


def _title(ix, oid):
    if oid == '0':
        return 'Kasane'
    if oid in dict(ROOT):
        return dict(ROOT)[oid]
    if oid.startswith('y:'):
        return f'{oid[2:]}年'
    if oid.startswith('m:'):
        y, mo = oid[2:].split('-')
        return f'{y}年{mo}月'
    if oid.startswith('al:'):
        return next((a[1] for a in ix['albums'] if f'al:{a[0]}' == oid), '')
    if oid.startswith('d:'):
        return ix['dirs'][int(oid[2:])][0]
    return ''


def metadata(ix, oid, base):
    if oid.startswith('i:'):
        m = ix['items'].get(int(oid[2:])) if oid[2:].isdigit() else None
        if not m:
            return None
        d = datetime.fromtimestamp(_taken(m)) if _taken(m) else datetime(1970, 1, 1)
        return _item(m, f'm:{d.year}-{d.month}', base)
    c = children(ix, oid, base)
    if c is None:
        return None
    return _container(oid, c[0], _title(ix, oid), len(c[1]))


DIDL_HEAD = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
             'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">')


class SoapError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def _envelope(service, action, out):
    body = ''.join(f'<{k}>{escape(str(v))}</{k}>' for k, v in out)
    return ('<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action}Response xmlns:u="{service}">{body}</u:{action}Response></s:Body></s:Envelope>').encode('utf-8')


def fault(code, msg):
    return ('<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><s:Fault><faultcode>s:Client</faultcode>'
            '<faultstring>UPnPError</faultstring><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
            f'<errorCode>{code}</errorCode><errorDescription>{escape(msg)}</errorDescription></UPnPError></detail></s:Fault>'
            '</s:Body></s:Envelope>').encode('utf-8')


def update_id(ix):
    # 中身が変わったら数字を変える（同じ数字だと、前に読んだ一覧をそのまま使うテレビがある）
    return (len(ix['items']) * 1009 + sum(ix['items']) % 100003 + len(ix['albums'])) % 2147483647


def soap(ix, which, action_hdr, body, base):
    """SOAP の操作。返り値は XML（バイト列）。だめなら SoapError"""
    service = CDS if which == 'cds' else CMS
    action = (action_hdr or '').strip('"').rsplit('#', 1)[-1]
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise SoapError(402, 'Invalid Args')
    args = {}
    for el in root.iter():
        if el.tag.rsplit('}', 1)[-1] == action:
            args = {c.tag.rsplit('}', 1)[-1]: (c.text or '') for c in el}
            break
    if which == 'cm':
        if action == 'GetProtocolInfo':
            src = ','.join([f'http-get:*:image/jpeg:{IMG_FLAGS}'] + [f'http-get:*:{m}:{FLAGS}' for m in sorted(set(VIDEO_TYPES.values()))])
            return _envelope(service, action, [('Source', src), ('Sink', '')])
        if action == 'GetCurrentConnectionIDs':
            return _envelope(service, action, [('ConnectionIDs', '0')])
        if action == 'GetCurrentConnectionInfo':
            return _envelope(service, action, [('RcsID', '-1'), ('AVTransportID', '-1'), ('ProtocolInfo', ''), ('PeerConnectionManager', ''),
                                               ('PeerConnectionID', '-1'), ('Direction', 'Output'), ('Status', 'OK')])
        raise SoapError(401, 'Invalid Action')
    if action == 'GetSearchCapabilities':
        return _envelope(service, action, [('SearchCaps', '')])
    if action == 'GetSortCapabilities':
        return _envelope(service, action, [('SortCaps', '')])
    if action == 'GetSystemUpdateID':
        return _envelope(service, action, [('Id', update_id(ix))])
    if action != 'Browse':
        raise SoapError(401, 'Invalid Action')
    oid = args.get('ObjectID') or '0'
    flag = args.get('BrowseFlag') or 'BrowseDirectChildren'
    try:
        start = max(0, int(args.get('StartingIndex') or 0))
        count = max(0, int(args.get('RequestedCount') or 0))
    except ValueError:
        raise SoapError(402, 'Invalid Args')
    if flag == 'BrowseMetadata':
        x = metadata(ix, oid, base)
        if x is None:
            raise SoapError(701, 'No such object')
        parts, total = [x], 1
    else:
        c = children(ix, oid, base)
        if c is None:
            raise SoapError(701, 'No such object')
        kids = c[1]
        total = len(kids)
        page = kids[start:start + count] if count else kids[start:start + 5000]
        parts = [f() for f in page]
    result = BAD_XML.sub('', DIDL_HEAD + ''.join(parts) + '</DIDL-Lite>')
    return _envelope(service, action, [('Result', result), ('NumberReturned', len(parts)), ('TotalMatches', total), ('UpdateID', update_id(ix))])


# ---------- SSDP（見つけてもらう） ----------

class Ssdp:
    """host の住所で、M-SEARCH に返事をし、ときどき NOTIFY で知らせる"""
    TYPES = ['upnp:rootdevice', DEV_TYPE, CDS, CMS]

    def __init__(self, host, port, uuid):
        self.host, self.port, self.uuid = host, port, uuid
        self.loc = f'http://{host}:{port}/dlna/desc.xml'
        self.alive = False
        self.sock = None
        self.out = None
        self.error = ''

    def _usn(self, st):
        return f'uuid:{self.uuid}' if st == f'uuid:{self.uuid}' else f'uuid:{self.uuid}::{st}'

    def start(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(('', 1900))
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, struct.pack('4s4s', socket.inet_aton(SSDP_ADDR[0]), socket.inet_aton(self.host)))
            except OSError:
                pass   # 127.0.0.1（確かめ用）などでは入れない。M-SEARCH を直接送られたときは返事できる
            s.settimeout(1.0)
            o = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            o.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            try:
                o.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(self.host))
            except OSError:
                pass
            o.bind((self.host, 0))
        except OSError as e:
            self.error = f'機器探しの返事（UDP 1900）を待てません（{e.strerror or e}）'
            return False
        self.sock, self.out, self.alive = s, o, True
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._announce, daemon=True).start()
        return True

    def stop(self):
        if not self.alive:
            return
        self.alive = False
        try:
            self._notify('ssdp:byebye')
        except OSError:
            pass
        for s in (self.sock, self.out):
            try:
                s.close()
            except OSError:
                pass

    def _notify(self, nts):
        for st in [f'uuid:{self.uuid}'] + self.TYPES:
            msg = ('NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nCACHE-CONTROL: max-age=1800\r\n'
                   f'LOCATION: {self.loc}\r\nNT: {st}\r\nNTS: {nts}\r\nSERVER: {SERVER_HDR}\r\nUSN: {self._usn(st)}\r\n\r\n')
            self.out.sendto(msg.encode(), SSDP_ADDR)

    def _announce(self):
        n = 0
        while self.alive:
            try:
                self._notify('ssdp:alive')
            except OSError:
                pass
            n += 1
            wait = 3 if n < 3 else 900   # はじめは少し続けて（取りこぼし対策）、そのあとは 15 分ごと
            for _ in range(wait):
                if not self.alive:
                    return
                time.sleep(1)

    def _listen(self):
        while self.alive:
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self._reply(data, addr)
            except Exception:
                pass

    def _reply(self, data, addr):
        text = data.decode('utf-8', 'replace')
        if not text.startswith('M-SEARCH'):
            return
        h = {}
        for ln in text.split('\r\n')[1:]:
            if ':' in ln:
                k, v = ln.split(':', 1)
                h[k.strip().upper()] = v.strip()
        if 'ssdp:discover' not in h.get('MAN', ''):
            return
        st = h.get('ST', '')
        if st == 'ssdp:all':
            sts = [f'uuid:{self.uuid}'] + self.TYPES
        elif st in self.TYPES or st == f'uuid:{self.uuid}':
            sts = [st]
        else:
            return
        try:
            mx = max(0.0, min(3.0, float(h.get('MX') or 1)))
        except ValueError:
            mx = 1.0
        time.sleep(min(mx, 0.3) * 0.5)
        for s in sts:
            msg = ('HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\n'
                   f'DATE: {email.utils.formatdate(usegmt=True)}\r\nEXT:\r\nLOCATION: {self.loc}\r\n'
                   f'SERVER: {SERVER_HDR}\r\nST: {s}\r\nUSN: {self._usn(s)}\r\nContent-Length: 0\r\n\r\n')
            self.out.sendto(msg.encode(), addr)
