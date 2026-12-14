"""Windows にサインインしたら Kasane を開く（スタートアップのフォルダにショートカットを置く・外す）。
Windows の「設定 → アプリ → スタートアップ」にも出るので、そちらからも止められる。Kanade の autostart.py と同じ作り。

確かめ用：KASANE_STARTUP_DIR を決めると、本物のスタートアップのフォルダの代わりにそこを使う。"""
import os
import subprocess

from make_shortcut import BASE, ROOT, NAME, ps, q

# これで開いたときは、設定しだいでウィンドウを最小化して開ける。
# 配る用の Kasane.exe（中身は Python）は「--」で始まる引数を Python のオプションとして止めてしまうので、「startup」を渡す
STARTUP_ARG = '--startup'
STARTUP_ARG_EXE = 'startup'


def startup_dir():
    return os.environ.get('KASANE_STARTUP_DIR') or os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup')


def link_path():
    return os.path.join(startup_dir(), NAME + '.lnk')


def _target():
    exe = os.path.join(ROOT, 'Kasane.exe')   # 配る用の ZIP
    if os.path.isfile(exe):
        return exe, STARTUP_ARG_EXE
    pyw = os.path.join(ROOT, '.venv', 'Scripts', 'pythonw.exe')   # setup.bat で入れたとき・開発用
    return pyw, f'"{os.path.join(BASE, "app.py")}" {STARTUP_ARG}'


def _read_link():
    """今あるショートカットの行き先（なければ None）"""
    p = link_path()
    if not os.path.isfile(p):
        return None
    script = f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({q(p)}); $s.TargetPath + '|' + $s.Arguments"
    import base64
    enc = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', enc],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', creationflags=0x08000000)
    return r.stdout.strip()


def status():
    cur = _read_link()
    target, args = _target()
    return {'on': cur is not None,
            # フォルダを動かした・版を変えたなどで、行き先がこの Kasane と違う
            'stale': cur is not None and cur != f'{target}|{args}',
            'path': link_path()}


def set_on(on):
    p = link_path()
    if not on:
        if os.path.isfile(p):
            os.remove(p)
        return status()
    target, args = _target()
    icon = os.path.join(BASE, 'static', 'icon.ico')
    os.makedirs(startup_dir(), exist_ok=True)
    ps(f'''
$s = (New-Object -ComObject WScript.Shell).CreateShortcut({q(p)})
$s.TargetPath = {q(target)}
$s.Arguments = {q(args)}
$s.WorkingDirectory = {q(ROOT)}
$s.IconLocation = {q(icon)} + ',0'
$s.Description = 'Kasane — サインインしたら開く'
$s.Save()
''')
    return status()


def refresh():
    """オンのときだけ、行き先を今の Kasane に合わせ直す（フォルダを動かしたとき）"""
    if os.path.isfile(link_path()) and status()['stale']:
        set_on(True)
