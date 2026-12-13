"""位置（緯度・経度）から地名を出す。ネットは使わない（同梱の places.tsv.gz、GeoNames CC BY 4.0 から作ったもの）"""
import gzip
import math
import os
import threading

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'places.tsv.gz')
_grid = None
_lock = threading.Lock()
_cache = {}
MAX_KM = 30   # これより遠いと地名を付けない（海の上など）


def _load():
    global _grid
    with _lock:
        if _grid is not None:
            return _grid
        g = {}
        try:
            with gzip.open(_DATA, 'rt', encoding='utf-8') as f:
                for line in f:
                    la, lo, name, region, pop = line.rstrip('\n').split('\t')
                    lat, lon = int(la) / 1e4, int(lo) / 1e4
                    g.setdefault((math.floor(lat), math.floor(lon)), []).append((lat, lon, name, region))
        except OSError as e:
            print('地名のデータを読めませんでした:', e)
        _grid = g
        return g


def place(lat, lon):
    """(地名, 地域) か None。地域は日本なら都道府県、外国なら国の名前"""
    if lat is None or lon is None:
        return None
    key = (round(lat, 3), round(lon, 3))
    if key in _cache:
        return _cache[key]
    g = _load()
    best, bd = None, MAX_KM
    cl = math.cos(math.radians(lat))
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            for p in g.get((math.floor(lat) + dy, math.floor(lon) + dx), ()):
                d = math.hypot(p[0] - lat, (p[1] - lon) * cl) * 111.2
                if d < bd:
                    best, bd = p, d
    r = (best[2], best[3]) if best else None
    _cache[key] = r
    return r


def label(lat, lon):
    p = place(lat, lon)
    return f'{p[0]}（{p[1]}）' if p and p[1] else (p[0] if p else '')
