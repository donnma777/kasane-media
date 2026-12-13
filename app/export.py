"""人に渡す用の書き出し：選んだ写真を縮小し、位置の情報を消して、ZIP かフォルダにする（元のファイルはそのまま）。
動画はそのままコピーする（中の情報は消せないので、画面で知らせる）。"""
import os
import shutil
import threading
import time
import zipfile

import thumbs

STATE = {'running': False, 'done': 0, 'total': 0, 'error': '', 'dest': '', 'videos': 0, 'cancel': False, 'errors': []}
_lock = threading.Lock()
KEEP_EXT = {'jpg', 'jpeg', 'png'}   # そのまま出せる形式（ほかは JPEG にする）


def _encode(m, size, strip_gps):
    """(ファイル名の拡張子, 中身) 。手を入れなくてよいときは None（元のファイルをそのまま使う）"""
    ext = (m['ext'] or '').lower()
    if m['kind'] == 'video':
        return None
    rot = int(m.get('rotate') or 0) % 360
    if not size and not strip_gps and not rot and not m.get('taken_user') and ext in KEEP_EXT:
        return None
    import io
    from PIL import Image
    exif = None
    try:
        with Image.open(m['path']) as src:
            exif = src.getexif()
    except Exception:
        pass
    im = thumbs.render(m, size)
    if im is None:
        raise OSError('読めませんでした')
    out = io.BytesIO()
    png = ext == 'png'
    if exif is None and not png:   # HEIC など：撮った日だけは残す
        exif = Image.Exif()
        exif.get_ifd(0x8769)[36867] = time.strftime('%Y:%m:%d %H:%M:%S', time.localtime(m['taken']))
    if exif is not None and not png:
        exif[274] = 1   # 向きは絵のほうで直したので「そのまま」に
        if strip_gps and 0x8825 in exif:
            del exif[0x8825]
        if m.get('taken_user'):
            exif.get_ifd(0x8769)[36867] = time.strftime('%Y:%m:%d %H:%M:%S', time.localtime(m['taken_user']))
    if png:
        im.save(out, 'PNG', optimize=True)
        return 'png', out.getvalue()
    if im.mode != 'RGB':
        im = im.convert('RGB')
    im.save(out, 'JPEG', quality=90, exif=exif.tobytes() if exif is not None else b'')
    return 'jpg', out.getvalue()


def _unique(name, used):
    base, ext = os.path.splitext(name)
    n, cand = 1, name
    while cand.lower() in used:
        n += 1
        cand = f'{base} ({n}){ext}'
    used.add(cand.lower())
    return cand


def start(items, dest, size=0, strip_gps=True, as_zip=True):
    """items：ライブラリの行（並べたい順）。dest：ZIP のファイル名かフォルダ"""
    with _lock:
        if STATE['running']:
            return False
        STATE.update(running=True, done=0, total=len(items), error='', dest=dest, cancel=False, errors=[],
                     videos=sum(1 for m in items if m['kind'] == 'video'))

    def run():
        used = set()
        zf = None
        try:
            if as_zip:
                os.makedirs(os.path.dirname(dest) or '.', exist_ok=True)
                zf = zipfile.ZipFile(dest + '.part', 'w', zipfile.ZIP_STORED)   # 写真・動画はもう縮んでいるので固めない
            else:
                os.makedirs(dest, exist_ok=True)
                used.update(x.lower() for x in os.listdir(dest))
            for m in items:
                if STATE['cancel']:
                    break
                try:
                    r = _encode(m, size, strip_gps)
                    if r is None:
                        name = _unique(m['name'], used)
                        if zf:
                            zf.write(m['path'], name)
                        else:
                            shutil.copy2(m['path'], os.path.join(dest, name))
                    else:
                        name = _unique(os.path.splitext(m['name'])[0] + '.' + r[0], used)
                        if zf:
                            zf.writestr(name, r[1])
                        else:
                            with open(os.path.join(dest, name), 'wb') as f:
                                f.write(r[1])
                except Exception as e:
                    STATE['errors'].append(f"{m['name']}：{e}")
                STATE['done'] += 1
            if zf:
                zf.close()
                zf = None
                if STATE['cancel']:
                    os.remove(dest + '.part')
                else:
                    os.replace(dest + '.part', dest)
        except Exception as e:
            STATE['error'] = str(e)
        finally:
            if zf:
                zf.close()
                try:
                    os.remove(dest + '.part')
                except OSError:
                    pass
            STATE['running'] = False
    threading.Thread(target=run, daemon=True, name='export').start()
    return True
