"""フォルダの見張り：読み込むフォルダの中で写真・動画が増えた・消えた・変わったら、少し待ってから読み込み直す。
Windows の ReadDirectoryChangesW を ctypes で使う（中のフォルダも全部）。
（Kanade の watcher.py と同じしくみ。こちらは変わったファイルの名前を見て、関係ないものは気にしない）"""
import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes

k32 = ctypes.windll.kernel32
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
k32.CloseHandle.argtypes = [wintypes.HANDLE]

FILE_LIST_DIRECTORY = 0x1
SHARE_ALL = 0x1 | 0x2 | 0x4
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
INVALID = wintypes.HANDLE(-1).value
# 名前（ファイル・フォルダ）・大きさ・更新日時が変わったとき
NOTIFY = 0x1 | 0x2 | 0x8 | 0x10

QUIET = 8      # 最後に変わってから、この秒数なにも起きなければ読み込む（コピーの途中で読まないように）


def names(buf, size):
    """FILE_NOTIFY_INFORMATION の並び → [(何が起きたか, 名前（見張っているフォルダからの相対）)]。
    何が起きたか：1 できた・2 消えた・3 変わった・4 名前を変える前・5 名前を変えたあと"""
    out, off = [], 0
    while off < size:
        nxt, action, ln = struct.unpack_from('<III', buf, off)
        out.append((action, bytes(buf[off + 12:off + 12 + ln]).decode('utf-16-le', 'replace')))
        if not nxt:
            break
        off += nxt
    return out


class Watcher:
    def __init__(self, on_change, want=None):
        self.on_change = on_change   # 落ち着いたら呼ぶ（読み込み）。False を返したら、あとでもう一度
        self.want = want             # want(場所, 何が起きたか) → 気にするか（None なら全部）
        self.lock = threading.Lock()
        self.handles = {}            # フォルダ → ハンドル
        self.last = 0.0              # 最後に変わった時刻
        self.pending = False
        self.paused_until = 0.0      # このアプリ自身が書き換えている間は気にしない
        self.on = True
        self.roots = []
        threading.Thread(target=self._settle, daemon=True, name='watch-settle').start()

    def set_roots(self, roots):
        self.roots = list(roots)
        roots = {os.path.normcase(os.path.abspath(r)): r for r in roots if r and os.path.isdir(r)} if self.on else {}
        with self.lock:
            for key in list(self.handles):
                if key not in roots:
                    self._stop(key)
            for key, r in roots.items():
                if key not in self.handles:
                    self._start(key, r)

    def watching(self):
        return len(self.handles)

    def pause(self, seconds=5):
        """アプリ自身がファイルを書き換えるときは見張りを少し止める"""
        self.paused_until = max(self.paused_until, time.time() + seconds)

    def _start(self, key, root):
        h = k32.CreateFileW(root, FILE_LIST_DIRECTORY, SHARE_ALL, None, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, None)
        if h in (None, INVALID):
            print('フォルダを見張れません:', root)
            return
        self.handles[key] = h
        threading.Thread(target=self._loop, args=(key, root, h), daemon=True, name='watch').start()

    def _stop(self, key):
        h = self.handles.pop(key, None)
        if h:
            k32.CancelIoEx(h, None)
            k32.CloseHandle(h)

    def _loop(self, key, root, h):
        buf = ctypes.create_string_buffer(64 * 1024)
        got = wintypes.DWORD()
        while self.handles.get(key) == h:
            ok = k32.ReadDirectoryChangesW(h, buf, len(buf), True, NOTIFY, ctypes.byref(got), None, None)
            if not ok:
                break   # 止めた・フォルダが消えた
            if time.time() < self.paused_until:
                continue
            if got.value and self.want:   # 0 のときは知らせがあふれた（何が変わったか分からないので読み込む）
                try:
                    if not any(self.want(os.path.join(root, n), a) for a, n in names(buf.raw, got.value)):
                        continue
                except Exception as e:
                    print('見張りの知らせを読めませんでした:', e)
            with self.lock:
                self.last = time.time()
                self.pending = True
        with self.lock:   # フォルダが消えた（外付けを外した）などで止まったら、つなぎ直せるように外しておく
            if self.handles.get(key) == h:
                self.handles.pop(key, None)
                k32.CloseHandle(h)

    def _settle(self):
        n = 0
        while True:
            time.sleep(2)
            n += 1
            if n % 15 == 0 and len(self.handles) < len(self.roots):   # 外付けをつなぎ直したら、また見張る
                try:
                    self.set_roots(self.roots)
                except Exception as e:
                    print('見張りをつなぎ直せませんでした:', e)
            if self.pending and time.time() - self.last >= QUIET and time.time() >= self.paused_until:
                self.pending = False
                try:
                    if self.on_change() is False:   # ほかの読み込み中：あとでもう一度
                        self.pending = True
                        self.last = time.time()
                except Exception as e:
                    print('読み込み直せませんでした:', e)
