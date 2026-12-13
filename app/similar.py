"""似た写真（連写・ほぼ同じ構図）を探す。
写真ごとに、サムネイルから「見た目の指紋」（dHash：64 ビット）と「くっきり具合」（輪郭の強さ）を作って DB に置き、
撮った時間の近いもの同士で指紋がほぼ同じものを組にする。組の中では、お気に入り・★・くっきり・大きいものを「残す」候補にする。"""
import threading

import thumbs

STATE = {'running': False, 'done': 0, 'total': 0, 'error': '', 'ran': False}
_lock = threading.Lock()
LEVELS = {1: 6, 2: 10, 3: 14}     # きびしめ・ふつう・ゆるめ（指紋の違うビットの数）
WINDOW = 30 * 60                  # 撮った時間が 30 分以内のものだけ比べる


def _key(m):
    return f"{int(m['mtime'] or 0)}:{int(m.get('rotate') or 0)}"


def fingerprint(path):
    """(dHash の 16 進, くっきり具合)。path は場所か Pillow の絵"""
    from PIL import Image, ImageFilter, ImageStat
    if isinstance(path, Image.Image):
        g = path.convert('L')
    else:
        with Image.open(path) as im:
            g = im.convert('L')
    small = g.resize((9, 8), Image.LANCZOS)
    px = list(small.getdata())
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (px[y * 9 + x] > px[y * 9 + x + 1])
    g.thumbnail((256, 256))
    sharp = ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES)).var[0]
    return f'{bits:016x}', round(sharp, 1)


def pending(lib):
    """指紋がまだない（変わった）写真"""
    return [m for m in lib.all() if m['kind'] == 'photo' and m.get('phash_key') != _key(m)]


def has_any(lib):
    return any(m.get('phash') for m in lib.all())


def start(lib, thumb_root, nostore=lambda m: False):
    """指紋のない写真の分を作る（裏で）。nostore(m) が真のものはサムネイルをファイルに残さない"""
    with _lock:
        if STATE['running']:
            return False
        todo = pending(lib)
        STATE.update(running=True, done=0, total=len(todo), error='')

    def run():
        try:
            for m in todo:
                h = sh = None
                try:
                    if nostore(m):
                        im = thumbs.image(m)
                        if im is not None:
                            h, sh = fingerprint(im)
                    else:
                        p = thumbs.make(thumb_root, m)
                        if p:
                            h, sh = fingerprint(p)
                except Exception as e:
                    print('指紋を作れませんでした:', m['path'], e)
                lib.set_phash(m['id'], _key(m), h, sh)   # 作れなかったものも「調べた」にする（何度も調べ直さない）
                STATE['done'] += 1
        except Exception as e:
            STATE['error'] = str(e)
        finally:
            STATE.update(running=False, ran=True)
    threading.Thread(target=run, daemon=True, name='similar').start()
    return True


def _score(m):
    px = (m['width'] or 0) * (m['height'] or 0)
    return ((m['fav'] or 0) * 1000 + (m['rating'] or 0) * 100, (m['sharp'] or 0) * (px ** 0.5 if px else 1), -len(m['name']))


def groups(lib, level=2):
    """似た写真の組（それぞれ「残す」候補が先頭）。指紋のある写真だけ"""
    thr = LEVELS.get(int(level), 10)
    ms = [m for m in lib.all() if m['kind'] == 'photo' and m.get('phash') and m.get('phash_key') == _key(m)]
    ms.sort(key=lambda m: m['taken_user'] or m['taken'] or 0)
    hs = [int(m['phash'], 16) for m in ms]
    ts = [m['taken_user'] or m['taken'] or 0 for m in ms]
    parent = list(range(len(ms)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for i in range(len(ms)):
        for j in range(i + 1, len(ms)):
            if ts[j] - ts[i] > WINDOW:
                break
            if bin(hs[i] ^ hs[j]).count('1') <= thr:
                parent[find(j)] = find(i)
    out = {}
    for i in range(len(ms)):
        out.setdefault(find(i), []).append(ms[i])
    res = []
    for g in out.values():
        if len(g) > 1:
            g.sort(key=_score, reverse=True)
            res.append([{'id': m['id'], 'sharp': m['sharp'] or 0} for m in g])
    res.sort(key=lambda g: -len(g))
    return res
