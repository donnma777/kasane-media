"""ゲームのスクショ・録画（クリップ）を見分けて、ゲームの名前を推し量る。
カメラで撮った写真・動画とは、名前の形・フォルダ・大きさ・カメラの情報のなさで分ける。

  Xbox Game Bar   …\\Captures\\<ゲーム> 2025-01-02 12-34-56.png / .mp4
  NVIDIA          …\\<ゲーム>\\<ゲーム> Screenshot 2025.01.02 - 12.34.56.78.png
  Steam           …\\760\\remote\\<appid>\\screenshots\\20250102123456_1.jpg
  OBS             2025-01-02 12-34-56.mkv / Replay 2025-01-02 12-34-56.mp4
  Windows         スクリーンショット 2025-01-02 123456.png / Screenshot_20250102-123456.png（スマホ）
"""
import os
import re

SHOT, CLIP = 1, 2
SCREEN = {(1280, 720), (1366, 768), (1600, 900), (1920, 1080), (1920, 1200), (2560, 1080), (2560, 1440), (2560, 1600),
          (3440, 1440), (3840, 1600), (3840, 2160), (5120, 1440), (1280, 800), (1440, 900), (1680, 1050), (2880, 1800)}
NAME_SHOT = re.compile(r'screen ?shot|スクリーンショット|スクショ|^capture|^キャプチャ|^snip', re.I)
FOLDER_HINT = re.compile(r'\\(captures|screenshots?|スクリーンショット|キャプチャ|nvidia|shadowplay|geforce|obs|録画|clips?|highlights|replays?|gameclips)(\\|$)', re.I)
DATE = r'\d{4}[-_.]\d{2}[-_.]\d{2}[ _-]+\d{2}[-_.]\d{2}[-_.]\d{2}'
OBS_NAME = re.compile(r'^(replay )?' + DATE + r'(\s*\(\d+\))?$', re.I)
NV_NAME = re.compile(r'^(.+?)\s+(screenshot\s+)?\d{4}\.\d{2}\.\d{2}\s*-\s*\d{2}\.\d{2}\.\d{2}\.\d+', re.I)
XBOX_NAME = re.compile(r'^(.+?)\s+' + DATE)
STEAM_NAME = re.compile(r'^\d{14}_\d+$')
STEAM_DIR = re.compile(r'\\remote\\(\d+)\\screenshots(\\|$)', re.I)
GENERIC = re.compile(r'^(captures|screenshots?|スクリーンショット|スクショ|キャプチャ|pictures|ピクチャ|videos|ビデオ|録画|clips?|highlights|replays?|'
                     r'gameclips|obs|nvidia|shadowplay|geforce|desktop|デスクトップ|thumbnails|\d{4}(-\d{2})?)$', re.I)
CLIP_EXT = {'mkv', 'flv', 'ts'}


def classify(m):
    """(SHOT・CLIP・0, ゲームの名前か '')"""
    name = os.path.splitext(m.get('name') or '')[0]
    folder = m.get('folder') or ''
    ext = (m.get('ext') or '').lower()
    video = m.get('kind') == 'video'
    w, h = m.get('width') or 0, m.get('height') or 0
    cam = (m.get('camera') or '').strip()
    kind, game = 0, ''
    sd = STEAM_DIR.search(folder)
    if sd or STEAM_NAME.match(name):
        kind, game = SHOT, f'Steam {sd.group(1)}' if sd else ''
    elif NV_NAME.match(name):
        kind, game = (CLIP if video else SHOT), NV_NAME.match(name).group(1)
    elif OBS_NAME.match(name):
        kind = CLIP if video else SHOT
    elif NAME_SHOT.search(name):
        kind = CLIP if video else SHOT
    elif FOLDER_HINT.search(folder + '\\') and not cam:
        kind = CLIP if video else SHOT
        x = XBOX_NAME.match(name)
        if x and not x.group(1).lower().startswith(('img', 'vid', 'pxl', 'dsc', 'mov')):
            game = x.group(1)
    elif video and ext in CLIP_EXT:
        kind = CLIP
    elif not video and not cam and ext == 'png' and ((w, h) in SCREEN or (h, w) in SCREEN):
        kind = SHOT
    if not kind:
        return 0, ''
    if not game:
        x = XBOX_NAME.match(name)
        if x and FOLDER_HINT.search(folder + '\\') and not x.group(1).lower().startswith(('img', 'vid', 'pxl', 'dsc', 'replay')):
            game = x.group(1)
    if not game:
        parent = os.path.basename(folder.rstrip('\\'))
        if parent and not GENERIC.match(parent):
            game = parent
    return kind, game.strip()
