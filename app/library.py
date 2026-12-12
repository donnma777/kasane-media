"""ライブラリ（SQLite）：読み込むフォルダの写真・動画と、自分で付けた ★・お気に入り・ラベル。
元のファイルには書かない（★やラベルは Kasane の中だけに置く）。"""
import json
import os
import sqlite3
import threading
import time

COLS = {
    'path': 'TEXT UNIQUE', 'folder': 'TEXT', 'name': 'TEXT', 'ext': 'TEXT', 'kind': 'TEXT',   # kind: photo / video
    'size': 'INTEGER', 'mtime': 'REAL', 'taken': 'REAL', 'taken_src': 'TEXT',                  # taken_src: exif / shell / file
    'width': 'INTEGER', 'height': 'INTEGER', 'duration': 'REAL', 'camera': 'TEXT', 'lat': 'REAL', 'lon': 'REAL',
    'rating': 'INTEGER', 'fav': 'INTEGER', 'labels': 'TEXT', 'hash': 'TEXT', 'hash_key': 'TEXT',
    'added': 'REAL', 'missing': 'INTEGER',
}


class Library:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute('PRAGMA journal_mode=WAL')
            self.conn.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)')
            self.conn.execute('CREATE TABLE IF NOT EXISTS media (id INTEGER PRIMARY KEY AUTOINCREMENT)')
            have = {r[1] for r in self.conn.execute('PRAGMA table_info(media)')}
            for k, t in COLS.items():
                if k not in have:
                    self.conn.execute(f'ALTER TABLE media ADD COLUMN {k} {t.replace(" UNIQUE", "")}')
            self.conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS media_path ON media(path)')
        self.version = 0   # 変わるたびに増やす（画面が読み直すかどうか）

    # ---------- 設定 ----------
    def get_setting(self, key, default=None):
        with self.lock:
            r = self.conn.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, key, value):
        with self.lock:
            self.conn.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (key, json.dumps(value, ensure_ascii=False)))

    def folders(self):
        return [f for f in self.get_setting('folders', []) if f]

    # ---------- 写真・動画 ----------
    def known(self):
        """path → (id, size, mtime)（読み込み直すかどうかを決める）"""
        with self.lock:
            return {r[0]: (r[1], r[2], r[3]) for r in self.conn.execute('SELECT path, id, size, mtime FROM media')}

    def upsert(self, rows):
        if not rows:
            return
        keys = list(rows[0].keys())
        sets = ', '.join(f'{k}=excluded.{k}' for k in keys if k != 'path')
        with self.lock:
            self.conn.execute('BEGIN')
            try:
                for r in rows:
                    self.conn.execute(f'INSERT INTO media ({", ".join(keys)}, added, missing) VALUES ({", ".join("?" * len(keys))}, ?, 0) '
                                      f'ON CONFLICT(path) DO UPDATE SET {sets}, missing=0', [r[k] for k in keys] + [time.time()])
                self.conn.execute('COMMIT')
            except Exception:
                self.conn.execute('ROLLBACK')
                raise
        self.version += 1

    def remove_paths(self, paths):
        with self.lock:
            self.conn.execute('BEGIN')
            for p in paths:
                self.conn.execute('DELETE FROM media WHERE path=?', (p,))
            self.conn.execute('COMMIT')
        self.version += 1

    def get(self, mid):
        with self.lock:
            r = self.conn.execute('SELECT * FROM media WHERE id=?', (int(mid),)).fetchone()
        return self._row(r) if r else None

    def many(self, ids):
        out = []
        for i in ids:
            m = self.get(i)
            if m:
                out.append(m)
        return out

    @staticmethod
    def _row(r):
        d = dict(r)
        try:
            d['labels'] = json.loads(d.get('labels') or '[]')
        except ValueError:
            d['labels'] = []
        return d

    def all(self):
        with self.lock:
            return [self._row(r) for r in self.conn.execute('SELECT * FROM media WHERE missing=0')]

    def set_user(self, ids, values):
        """★（rating）・お気に入り（fav）"""
        allowed = {k: v for k, v in values.items() if k in ('rating', 'fav')}
        if not allowed or not ids:
            return
        with self.lock:
            self.conn.execute('BEGIN')
            for i in ids:
                self.conn.execute(f'UPDATE media SET {", ".join(f"{k}=?" for k in allowed)} WHERE id=?', [*allowed.values(), int(i)])
            self.conn.execute('COMMIT')
        self.version += 1

    def edit_labels(self, ids, add=(), remove=(), rename=None):
        changed = []
        with self.lock:
            self.conn.execute('BEGIN')
            try:
                for i in ids:
                    r = self.conn.execute('SELECT labels FROM media WHERE id=?', (int(i),)).fetchone()
                    if not r:
                        continue
                    cur = json.loads(r[0] or '[]')
                    new = [rename.get(x, x) if rename else x for x in cur if x not in remove]
                    for a in add:
                        if a and a not in new:
                            new.append(a)
                    new = list(dict.fromkeys(new))
                    if new != cur:
                        self.conn.execute('UPDATE media SET labels=? WHERE id=?', (json.dumps(new, ensure_ascii=False) if new else None, int(i)))
                        changed.append(int(i))
                self.conn.execute('COMMIT')
            except Exception:
                self.conn.execute('ROLLBACK')
                raise
        if changed:
            self.version += 1
        return changed

    def ids_with_label(self, name):
        with self.lock:
            rows = self.conn.execute('SELECT id, labels FROM media WHERE labels LIKE ?', (f'%{json.dumps(name, ensure_ascii=False)[1:-1]}%',)).fetchall()
        return [r[0] for r in rows if name in json.loads(r[1] or '[]')]

    def set_hash(self, mid, key, h):
        with self.lock:
            self.conn.execute('UPDATE media SET hash=?, hash_key=? WHERE id=?', (h, key, int(mid)))
