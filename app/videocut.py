"""動画の切り出し：始めと終わりを決めて、その部分だけを新しい MP4 にする（元の動画はそのまま）。
ffmpeg は使わず、Windows の動画編集のしくみ（Windows.Media.Editing の MediaComposition）で作り直す。
裏で 1 本ずつ。進み具合は STATE。"""
import asyncio
import os
import threading
import time

STATE = {'running': False, 'progress': 0.0, 'error': '', 'out': '', 'id': None, 'cancel': False}
_lock = threading.Lock()
_PROC = {'p': None}   # 作っているプロセス（やめるとき止める）


def available():
    try:
        import winrt.windows.media.editing  # noqa: F401
        import winrt.windows.media.mediaproperties  # noqa: F401
        import winrt.windows.storage  # noqa: F401
        return True
    except Exception:
        return False


def out_name(src, start, end):
    """「名前_0m12s-0m34s.mp4」。同じ名前があれば (2) などを付ける"""
    stem = os.path.splitext(os.path.basename(src))[0]
    f = lambda s: f'{int(s // 60)}m{int(s % 60):02d}s'
    base = os.path.join(os.path.dirname(src), f'{stem}_{f(start)}-{f(end)}')
    p, n = base + '.mp4', 2
    while os.path.exists(p):
        p = f'{base} ({n}).mp4'
        n += 1
    return p


async def _cut(src, dst, start, end, on_progress):
    from datetime import timedelta   # winrt では TimeSpan は timedelta
    from winrt.windows.media.editing import MediaClip, MediaComposition, MediaTrimmingPreference
    from winrt.windows.media.mediaproperties import MediaEncodingProfile
    from winrt.windows.storage import CreationCollisionOption, StorageFile, StorageFolder
    f = await StorageFile.get_file_from_path_async(os.path.abspath(src))
    clip = await MediaClip.create_from_file_async(f)
    total = clip.original_duration.total_seconds()
    end = min(end, total)
    clip.trim_time_from_start = timedelta(seconds=start)
    clip.trim_time_from_end = timedelta(seconds=max(0.0, total - end))
    comp = MediaComposition()
    comp.clips.append(clip)
    try:
        profile = await MediaEncodingProfile.create_from_file_async(f)   # 元と同じ大きさ・フレームレートに近づける
        if profile.container is not None:
            profile.container.subtype = 'MPEG4'
        if profile.video is not None:
            profile.video.subtype = 'H264'
        if profile.audio is not None:
            profile.audio.subtype = 'AAC'
    except Exception:
        profile = None
    folder = await StorageFolder.get_folder_from_path_async(os.path.dirname(os.path.abspath(dst)))
    out = await folder.create_file_async(os.path.basename(dst), CreationCollisionOption.FAIL_IF_EXISTS)
    op = comp.render_to_file_with_profile_async(out, MediaTrimmingPreference.PRECISE, profile) if profile \
        else comp.render_to_file_async(out, MediaTrimmingPreference.PRECISE)
    op.progress = lambda _op, p: on_progress(p)
    task = asyncio.ensure_future(op)
    while not task.done():
        if STATE['cancel']:
            op.cancel()
        await asyncio.sleep(0.2)
    try:
        r = task.result()
    except BaseException:
        try:
            await out.delete_async()
        except Exception:
            pass
        raise
    if int(r) != 0:   # TranscodeFailureReason
        try:
            await out.delete_async()
        except Exception:
            pass
        raise RuntimeError(f'作れませんでした（理由 {int(r)}）')
    return dst


def cut(src, start, end, on_progress=lambda p: None, dst=None):
    """その場で作る（終わるまで待つ）。作ったファイルの場所を返す"""
    dst = dst or out_name(src, start, end)
    return asyncio.run(_cut(src, dst, float(start), float(end), on_progress))


def start(m, start_s, end_s, done=None):
    """裏で作る（1 本ずつ）。Windows の部品が落ちても Kasane ごと落ちないように、別のプロセスで作る"""
    import subprocess
    import sys
    with _lock:
        if STATE['running']:
            return False
        if not (0 <= start_s < end_s):
            raise ValueError('始めと終わりが逆です')
        STATE.update(running=True, progress=0.0, error='', out='', id=m['id'], cancel=False, new_id=None)

    def run():
        dst = out_name(m['path'], start_s, end_s)
        try:
            exe = sys.executable
            if exe.lower().endswith('pythonw.exe'):
                exe = exe[:-len('pythonw.exe')] + 'python.exe'
            p = subprocess.Popen([exe, os.path.abspath(__file__), m['path'], str(start_s), str(end_s), dst],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=0x08000000,
                                 env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
            _PROC['p'] = p
            for line in p.stdout:
                line = line.decode('utf-8', 'replace').strip()
                if line.startswith('P '):
                    try:
                        STATE['progress'] = round(float(line[2:]), 1)
                    except ValueError:
                        pass
            err = p.stderr.read().decode('utf-8', 'replace').strip()
            rc = p.wait()
            if STATE['cancel']:
                raise RuntimeError('やめました')
            if rc != 0 or not os.path.isfile(dst):
                raise RuntimeError((err.splitlines() or [f'作れませんでした（{rc}）'])[-1])
            STATE['out'] = dst
            if done:
                done(dst)
        except Exception as e:
            STATE['error'] = 'やめました' if STATE['cancel'] else str(e) or e.__class__.__name__
            if os.path.isfile(dst) and not STATE['out']:
                try:
                    os.remove(dst)   # 途中までのもの
                except OSError:
                    pass
        finally:
            _PROC['p'] = None
            STATE['running'] = False
            STATE['t'] = time.time()
    threading.Thread(target=run, daemon=True, name='videocut').start()
    return True


def cancel():
    STATE['cancel'] = True
    p = _PROC['p']
    if p:
        try:
            p.kill()
        except Exception:
            pass


if __name__ == '__main__':   # 別のプロセスで：videocut.py 元 始め 終わり 作る場所
    import sys
    src, a, b, dst = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
    try:
        cut(src, a, b, lambda p: print(f'P {float(p):.1f}', flush=True), dst)
    except Exception as e:
        print(str(e) or e.__class__.__name__, file=sys.stderr)
        sys.exit(1)
