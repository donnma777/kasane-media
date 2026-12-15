"""タスクバー・スタートの色（Windows のアクセントカラー）を、背景の写真に合わせる。
始める前の値を覚えておいて、やめたら戻す。書くのは今のユーザーの設定（HKCU）だけ。

確かめ用：KASANE_WALLPAPER_FAKE=1 なら本物のレジストリは読み書きせず、ログに出すだけ。"""
import colorsys
import ctypes
import os
import threading
import winreg

FAKE = bool(os.environ.get('KASANE_WALLPAPER_FAKE'))
ACCENT = r'Software\Microsoft\Windows\CurrentVersion\Explorer\Accent'
DWM = r'Software\Microsoft\Windows\DWM'
PERS = r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
DESK = r'Control Panel\Desktop'
KEYS = [(ACCENT, 'AccentPalette'), (ACCENT, 'AccentColorMenu'), (ACCENT, 'StartColorMenu'), (DWM, 'AccentColor'),
        (DWM, 'ColorizationColor'), (DWM, 'ColorizationAfterglow'), (PERS, 'ColorPrevalence'), (DESK, 'AutoColorization')]
_fake = {}


def _read(key, name):
    if FAKE:
        return _fake.get((key, name))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as h:
            v, t = winreg.QueryValueEx(h, name)
            return [t, v.hex() if isinstance(v, bytes) else v]
    except OSError:
        return None


def _write(key, name, tv):
    """tv=[型, 値]。None なら消す"""
    if FAKE:
        if tv is None:
            _fake.pop((key, name), None)
        else:
            _fake[(key, name)] = list(tv)
        return
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as h:
        if tv is None:
            try:
                winreg.DeleteValue(h, name)
            except OSError:
                pass
            return
        t, v = tv
        if t == winreg.REG_BINARY and isinstance(v, str):
            v = bytes.fromhex(v)
        winreg.SetValueEx(h, name, 0, t, v)


def save():
    """今の値（あとで戻す用。JSON にできる形）"""
    return {f'{k}|{n}': _read(k, n) for k, n in KEYS}


def restore(saved):
    for kn, tv in (saved or {}).items():
        k, n = kn.split('|', 1)
        try:
            _write(k, n, tv)
        except OSError:
            pass
    _notify()
    if FAKE:
        print('ACCENT_FAKE restore', flush=True)


def light_mode():
    """Windows がライトモードだと、タスクバーにアクセントカラーは付かない"""
    if FAKE:
        return bool(os.environ.get('KASANE_FAKE_LIGHT'))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERS) as h:
            return bool(winreg.QueryValueEx(h, 'SystemUsesLightTheme')[0])
    except OSError:
        return False


def pick(im):
    """写真からアクセントにする色（r, g, b）。いちばん多い、あざやかな色合いを選んで、タスクバーに合う明るさにする"""
    small = im.resize((48, 27), reducing_gap=2.0).convert('RGB')
    bins = [[0.0, 0.0, 0.0, 0.0] for _ in range(24)]
    tot = [0.0, 0.0, 0.0, 0]
    for r, g, b in small.getdata():
        tot[0] += r; tot[1] += g; tot[2] += b; tot[3] += 1
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        w = s * max(0.0, 1 - abs(l - 0.5) * 1.6)
        if l < 0.1 or l > 0.92 or w < 0.08:
            continue
        k = int(h * 24) % 24
        bk = bins[k]
        bk[0] += r * w; bk[1] += g * w; bk[2] += b * w; bk[3] += w
    score = [bins[i][3] + 0.5 * (bins[i - 1][3] + bins[(i + 1) % 24][3]) for i in range(24)]
    i = max(range(24), key=lambda i: score[i])
    if bins[i][3] < 0.5:   # ほとんど色がない写真：全体の平均（灰色寄り）
        r, g, b = (tot[j] / max(1, tot[3]) for j in range(3))
    else:
        r, g, b = (bins[i][j] / bins[i][3] for j in range(3))
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    l = min(0.55, max(0.38, l))
    s = min(0.85, s) if s >= 0.12 else s
    return tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, l, s))


def palette(rgb):
    """Windows のアクセントの 8 色（明るい→暗い。4 つめが基本の色）"""
    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
    ls = [min(0.9, l + 0.36), min(0.82, l + 0.24), min(0.72, l + 0.12), l, l * 0.78, l * 0.58, l * 0.4]
    cols = [tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, x, s)) for x in ls]
    cols.append(cols[2])
    return cols


def apply(rgb):
    pal = palette(rgb)
    abgr = lambda c: 0xff000000 | (c[2] << 16) | (c[1] << 8) | c[0]
    argb = lambda c: 0xc4000000 | (c[0] << 16) | (c[1] << 8) | c[2]
    D, B, S = winreg.REG_DWORD, winreg.REG_BINARY, winreg.REG_SZ
    _write(ACCENT, 'AccentPalette', [B, bytes(v for c in pal for v in (*c, 0)).hex()])
    _write(ACCENT, 'AccentColorMenu', [D, abgr(pal[3])])
    _write(ACCENT, 'StartColorMenu', [D, abgr(pal[4])])
    _write(DWM, 'AccentColor', [D, abgr(pal[3])])
    _write(DWM, 'ColorizationColor', [D, argb(pal[3])])
    _write(DWM, 'ColorizationAfterglow', [D, argb(pal[3])])
    _write(PERS, 'ColorPrevalence', [D, 1])     # 「スタートとタスクバーにアクセントカラーを表示する」
    _write(DESK, 'AutoColorization', [S, '0'])  # Windows が自分で背景から選ぶのはやめる（Kasane が選ぶ）
    _notify()
    if FAKE:
        print('ACCENT_FAKE', '#%02x%02x%02x' % tuple(rgb), flush=True)


def _notify():
    """ほかのアプリ・タスクバーに「色が変わった」と知らせる（待たされないよう別のスレッドで）"""
    if FAKE:
        return

    def run():
        res = ctypes.c_size_t()
        for s in ('ImmersiveColorSet', 'WindowsThemeElement'):
            ctypes.windll.user32.SendMessageTimeoutW(0xffff, 0x001A, 0, s, 0x0002, 1000, ctypes.byref(res))
    threading.Thread(target=run, daemon=True, name='accent-notify').start()
