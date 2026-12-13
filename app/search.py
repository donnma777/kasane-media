"""探す（画面の検索と同じ書き方を Python でも。Claude から探すとき・条件で自動のアルバム）。
「2024」「2024-05」「2024-05-03」「2023-2024」・type:動画・label:旅行・★4・fav・ext:heic・folder:・camera:・place:・len:>=60・gps・
スクショ・録画・game:名前・- で除く。それ以外の言葉は名前・フォルダ・カメラ・地名・ラベル・ゲームのどこかに入っていれば当たり"""
import re
import unicodedata
from datetime import datetime

KEYS = {'type': 'type', '種類': 'type', 'label': 'label', 'ラベル': 'label', 'rating': 'rating', '評価': 'rating', 'ext': 'ext', '形式': 'ext',
        'folder': 'folder', 'フォルダ': 'folder', 'camera': 'camera', 'カメラ': 'camera', 'len': 'len', '長さ': 'len', 'date': 'date', '日付': 'date',
        'name': 'name', '名前': 'name', 'place': 'place', '場所': 'place', '地名': 'place', 'game': 'game', 'ゲーム': 'game'}


def norm(s):
    return unicodedata.normalize('NFKC', str(s or '')).lower()


def tokens(q):
    return [(bool(m.group(1)), norm(m.group(2)) if m.group(2) else '', m.group(3) if m.group(3) is not None else (m.group(4) or ''))
            for m in re.finditer(r'(-?)(?:([^\s:"]+):)?(?:"([^"]*)"|(\S+))', str(q or ''))]


def _date(v):
    m = re.fullmatch(r'(\d{4})-(\d{4})', v)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return lambda x: a <= datetime.fromtimestamp(x['taken']).year <= b
    m = re.fullmatch(r'(\d{4})(?:[-/.](\d{1,2}))?(?:[-/.](\d{1,2}))?', v)
    if m:
        y, mo, d = int(m.group(1)), m.group(2) and int(m.group(2)), m.group(3) and int(m.group(3))

        def t(x):
            dt = datetime.fromtimestamp(x['taken'])
            return dt.year == y and (not mo or dt.month == mo) and (not d or dt.day == d)
        return t
    return None


def _num(v):
    m = re.fullmatch(r'(>=|<=|>|<|=)?\s*(\d+(?:\.\d+)?)', v)
    if not m:
        return None
    n = float(m.group(2))
    return {'>=': lambda x: x >= n, '<=': lambda x: x <= n, '>': lambda x: x > n, '<': lambda x: x < n, '=': lambda x: x == n}[m.group(1) or '>=']


def make_filter(q):
    """x は {taken, video, rating, fav, labels, name, folder, camera, place, ext, dur, gps, cap, game} の辞書"""
    tests = []
    for neg, key, val in tokens(q):
        k, v = KEYS.get(key), norm(val)
        t = None
        if not k:
            w = norm((key + ':' if key else '') + val)
            if re.fullmatch(r'[★☆][1-5]', w):
                n = int(w[1]); t = lambda x, n=n: x['rating'] >= n
            elif w in ('fav', 'お気に入り', '♥'):
                t = lambda x: x['fav']
            elif w in ('動画', 'video', 'videos'):
                t = lambda x: x['video']
            elif w in ('写真', 'photo', 'photos'):
                t = lambda x: not x['video']
            elif w in ('gps', '位置あり'):
                t = lambda x: x['gps']
            elif w in ('スクショ', 'スクリーンショット', 'screenshot'):
                t = lambda x: x['cap'] == 1
            elif w in ('録画', 'クリップ', 'clip', 'clips'):
                t = lambda x: x['cap'] == 2
            elif w in ('ゲーム', 'game', 'games'):
                t = lambda x: x['cap'] > 0
            else:
                t = _date(w) or (lambda x, w=w: w in norm(f"{x['name']} {x['folder']} {x['camera']} {x['place']} {' '.join(x['labels'])} {x['game']}"))
        elif k == 'type':
            t = (lambda x: x['video']) if v in ('動画', 'video') else (lambda x: x['cap'] == 1) if v in ('スクショ', 'screenshot') \
                else (lambda x: x['cap'] == 2) if v in ('録画', 'clip') else (lambda x: not x['video'])
        elif k == 'label':
            t = (lambda x, v=v[1:]: any(norm(l) == v for l in x['labels'])) if v.startswith('=') else (lambda x, v=v: any(v in norm(l) for l in x['labels']))
        elif k == 'rating':
            nt = _num(v); t = nt and (lambda x, nt=nt: nt(x['rating']))
        elif k == 'ext':
            t = lambda x, v=v.lstrip('.'): norm(x['ext']) == v
        elif k in ('folder', 'camera', 'name', 'place', 'game'):
            t = lambda x, k=k, v=v: v in norm(x[k])
        elif k == 'date':
            t = _date(v)
        elif k == 'len':
            nt = _num(v); t = nt and (lambda x, nt=nt: x['video'] and nt(x['dur']))
        if not t:
            continue
        tests.append((lambda x, t=t: not t(x)) if neg else t)
    return lambda x: all(t(x) for t in tests)
