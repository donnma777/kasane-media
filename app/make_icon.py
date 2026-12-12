"""アプリのアイコン（static/icon.ico・static/icon.png）を作る。重なった 3 枚の写真。Pillow で描く。"""
import os

from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.abspath(__file__))
C1, C2 = (255, 158, 120), (226, 72, 128)   # 左上 → 右下のグラデーション（夕焼けの色）


def render(size):
    S = 1024
    grad = Image.new('RGB', (S, S))
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S)
            px[x, y] = tuple(round(C1[i] + (C2[i] - C1[i]) * t) for i in range(3))
    mask = Image.new('L', (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=255)
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    def card(angle, fill, inner, dx, dy):
        w, h = int(S * 0.50), int(S * 0.42)
        c = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=int(S * 0.04), fill=fill)
        if inner:
            m = int(S * 0.035)
            d.rounded_rectangle((m, m, w - 1 - m, h - 1 - m), radius=int(S * 0.02), fill=inner)
            # 山と太陽
            iw, ih = w - 2 * m, h - 2 * m
            d.polygon([(m, h - m), (m + iw * 0.38, m + ih * 0.42), (m + iw * 0.62, h - m)], fill=(255, 255, 255, 235))
            d.polygon([(m + iw * 0.45, h - m), (m + iw * 0.72, m + ih * 0.55), (w - m, h - m)], fill=(255, 255, 255, 200))
            r = iw * 0.09
            d.ellipse((m + iw * 0.72 - r, m + ih * 0.28 - r, m + iw * 0.72 + r, m + ih * 0.28 + r), fill=(255, 236, 170, 255))
        c = c.rotate(angle, resample=Image.BICUBIC, expand=True)
        img.alpha_composite(c, ((S - c.width) // 2 + dx, (S - c.height) // 2 + dy))

    card(16, (255, 255, 255, 110), None, int(S * 0.07), int(S * -0.07))
    card(-8, (255, 255, 255, 170), None, int(S * -0.05), int(S * -0.02))
    card(2, (255, 255, 255, 255), (232, 96, 120, 255), 0, int(S * 0.07))
    return img.resize((size, size), Image.LANCZOS)


def main():
    big = render(256)
    big.save(os.path.join(BASE, 'static', 'icon.png'))
    big.save(os.path.join(BASE, 'static', 'icon.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
    print('static/icon.ico と static/icon.png を作りました')


if __name__ == '__main__':
    main()
