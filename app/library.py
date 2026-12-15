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
    'rotate': 'INTEGER', 'taken_user': 'REAL',                    # Kasane の中だけの回転（時計回りの度）・直した撮った日
    'phash': 'TEXT', 'phash_key': 'TEXT', 'sharp': 'REAL',        # 似た写真を探す用（見た目の指紋・くっきり具合）
    'hidden': 'INTEGER',                                          # 非表示（ファイルはそのまま。整理 →「非表示中」で戻せる）
}


def _swap_paths(v, old, new):
    """設定の中の場所（文字）で、old そのもの・old の下を new に（入れ子の list・dict もたどる）"""
    if isinstance(v, str):
        n, o = os.path.normcase(v), os.path.normcase(old)
        if n == o:
            return new
        if n.startswith(o + '\\'):
            return new + v[len(old):]
        return v
    if isinstance(v, list):
        return [_swap_paths(x, old, new) for x in v]
    if isinstance(v, dict):
        return {k: _swap_paths(x, old, new) for k, x in v.items()}
    return v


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
            self.conn.execute('CREATE TABLE IF NOT EXISTS albums (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, created REAL, cover INTEGER)')
            self.conn.execute('CREATE TABLE IF NOT EXISTS album_items (album INTEGER, media INTEGER, pos REAL, PRIMARY KEY (album, media))')
            self.conn.execute('CREATE TABLE IF NOT EXISTS imported (key TEXT PRIMARY KEY, dest TEXT, at REAL)')
        self.version = 0   # 変わるたびに増やす（画面が読み直すかどうか）
        self.changes = 0   # 中身（写真・動画・★・アルバムなど）が変わった数。見せ方だけ（隠すフォルダを見せる・隠す）では増やさない

    def bump(self, data=True):   # 見せるものが変わった（隠すフォルダなど。data=False は見せ方だけ）
        with self.lock:
            self.version += 1; self.changes += int(data)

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
        self.version += 1; self.changes += 1

    def remove_paths(self, paths):
        with self.lock:
            self.conn.execute('BEGIN')
            for p in paths:
                self.conn.execute('DELETE FROM media WHERE path=?', (p,))
            self.conn.execute('DELETE FROM album_items WHERE media NOT IN (SELECT id FROM media)')
            self.conn.execute('COMMIT')
        self.version += 1; self.changes += 1

    def set_missing(self, paths):
        """見つからない（読み込むフォルダごとつながっていない）ものだけ missing=1。ほかは戻す"""
        with self.lock:
            before = {r[0] for r in self.conn.execute('SELECT path FROM media WHERE missing=1')}
            self.conn.execute('BEGIN')
            self.conn.execute('UPDATE media SET missing=0 WHERE missing=1')
            self.conn.executemany('UPDATE media SET missing=1 WHERE path=?', [(p,) for p in paths])
            self.conn.execute('COMMIT')
            after = {r[0] for r in self.conn.execute('SELECT path FROM media WHERE missing=1')}
        self.version += 1
        if before != after:   # 読み込み直すたびに呼ばれるので、変わったときだけ数える
            self.changes += 1

    def relocate(self, old, new, dry=False):
        """場所を付け替える：old の下にあったものを new の下に（★・ラベル・アルバムはそのまま）。
        new の下を先に読み込んで別の番号ができていたら、そちらを消して前の番号にまとめる（アルバムも前の番号へ）"""
        old, new = os.path.normpath(old).rstrip('\\'), os.path.normpath(new).rstrip('\\')
        pre = os.path.normcase(old + '\\')
        with self.lock:
            rows = [(r[0], r[1]) for r in self.conn.execute('SELECT id, path FROM media') if os.path.normcase(r[1]).startswith(pre)]
            by_path = {os.path.normcase(r[1]): r[0] for r in self.conn.execute('SELECT id, path FROM media')}
            moves = [(mid, new + p[len(old):]) for mid, p in rows]
            found = sum(1 for _mid, np in moves if os.path.exists(np))
            merged = [(mid, by_path[os.path.normcase(np)]) for mid, np in moves if os.path.normcase(np) in by_path]
            res = {'count': len(moves), 'found': found, 'merged': len(merged)}
            if dry or not moves:
                return res
            self.conn.execute('BEGIN')
            try:
                for mid, dup in merged:   # 新しく読み込んだほうを消して、前の番号にまとめる
                    self.conn.execute('UPDATE OR IGNORE album_items SET media=? WHERE media=?', (mid, dup))
                    self.conn.execute('DELETE FROM album_items WHERE media=?', (dup,))
                    self.conn.execute('UPDATE albums SET cover=? WHERE cover=?', (mid, dup))
                    self.conn.execute('DELETE FROM media WHERE id=?', (dup,))
                for mid, np in moves:
                    self.conn.execute('UPDATE media SET path=?, folder=?, missing=0 WHERE id=?', (np, os.path.dirname(np), mid))
                for key, val in self.conn.execute('SELECT key, value FROM settings').fetchall():
                    v = _swap_paths(json.loads(val), old, new)
                    self.conn.execute('UPDATE settings SET value=? WHERE key=?', (json.dumps(v, ensure_ascii=False), key))
                for key, dest in self.conn.execute('SELECT key, dest FROM imported').fetchall():
                    self.conn.execute('UPDATE imported SET dest=? WHERE key=?', (_swap_paths(dest, old, new), key))
                self.conn.execute('COMMIT')
            except Exception:
                self.conn.execute('ROLLBACK')
                raise
        self.version += 1; self.changes += 1
        return res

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
        """★（rating）・お気に入り（fav）・回転（rotate）・直した撮った日（taken_user）・非表示（hidden）"""
        allowed = {k: v for k, v in values.items() if k in ('rating', 'fav', 'rotate', 'taken_user', 'hidden')}
        if not allowed or not ids:
            return
        with self.lock:
            self.conn.execute('BEGIN')
            for i in ids:
                self.conn.execute(f'UPDATE media SET {", ".join(f"{k}=?" for k in allowed)} WHERE id=?', [*allowed.values(), int(i)])
            self.conn.execute('COMMIT')
        self.version += 1; self.changes += 1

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
            self.version += 1; self.changes += 1
        return changed

    def ids_with_label(self, name):
        with self.lock:
            rows = self.conn.execute('SELECT id, labels FROM media WHERE labels LIKE ?', (f'%{json.dumps(name, ensure_ascii=False)[1:-1]}%',)).fetchall()
        return [r[0] for r in rows if name in json.loads(r[1] or '[]')]

    def set_hash(self, mid, key, h):
        with self.lock:
            self.conn.execute('UPDATE media SET hash=?, hash_key=? WHERE id=?', (h, key, int(mid)))

    def set_phash(self, mid, key, h, sharp):
        with self.lock:
            self.conn.execute('UPDATE media SET phash=?, phash_key=?, sharp=? WHERE id=?', (h, key, sharp, int(mid)))

    # ---------- アルバム（自分で順番を決めて並べる） ----------
    def albums(self):
        with self.lock:
            rows = self.conn.execute('SELECT a.id, a.name, a.created, a.cover, '
                                     '(SELECT GROUP_CONCAT(media) FROM (SELECT media FROM album_items i JOIN media m ON m.id=i.media '
                                     'WHERE i.album=a.id AND m.missing=0 ORDER BY pos)) FROM albums a ORDER BY a.created DESC').fetchall()
        return [{'id': r[0], 'name': r[1], 'created': r[2], 'cover': r[3], 'items': [int(x) for x in (r[4] or '').split(',') if x]} for r in rows]

    def album_create(self, name):
        with self.lock:
            cur = self.conn.execute('INSERT INTO albums (name, created) VALUES (?, ?)', (name, time.time()))
        self.version += 1; self.changes += 1
        return cur.lastrowid

    def album_update(self, aid, name=None, cover=None):
        with self.lock:
            if name is not None:
                self.conn.execute('UPDATE albums SET name=? WHERE id=?', (name, int(aid)))
            if cover is not None:
                self.conn.execute('UPDATE albums SET cover=? WHERE id=?', (int(cover) or None, int(aid)))
        self.version += 1; self.changes += 1

    def album_delete(self, aid):
        with self.lock:
            self.conn.execute('DELETE FROM album_items WHERE album=?', (int(aid),))
            self.conn.execute('DELETE FROM albums WHERE id=?', (int(aid),))
        self.version += 1; self.changes += 1

    def album_add(self, aid, ids):
        """後ろに足す（もう入っているものはそのまま）。足した数を返す"""
        n = 0
        with self.lock:
            self.conn.execute('BEGIN')
            pos = self.conn.execute('SELECT COALESCE(MAX(pos), 0) FROM album_items WHERE album=?', (int(aid),)).fetchone()[0]
            for i in ids:
                pos += 1
                n += self.conn.execute('INSERT OR IGNORE INTO album_items VALUES (?, ?, ?)', (int(aid), int(i), pos)).rowcount
            self.conn.execute('COMMIT')
        self.version += 1; self.changes += 1
        return n

    def album_remove(self, aid, ids):
        with self.lock:
            self.conn.execute('BEGIN')
            for i in ids:
                self.conn.execute('DELETE FROM album_items WHERE album=? AND media=?', (int(aid), int(i)))
            self.conn.execute('COMMIT')
        self.version += 1; self.changes += 1

    def album_order(self, aid, ids):
        """並べ替え：ids の順にする（ids にないものは後ろに今の順で）"""
        with self.lock:
            self.conn.execute('BEGIN')
            cur = [r[0] for r in self.conn.execute('SELECT media FROM album_items WHERE album=? ORDER BY pos', (int(aid),))]
            want = [int(i) for i in ids if int(i) in set(cur)]
            rest = [i for i in cur if i not in set(want)]
            for n, i in enumerate(want + rest):
                self.conn.execute('UPDATE album_items SET pos=? WHERE album=? AND media=?', (n + 1, int(aid), i))
            self.conn.execute('COMMIT')
        self.version += 1; self.changes += 1

    # ---------- 取り込みの記録（一度取り込んだものは飛ばす） ----------
    def was_imported(self, key):
        with self.lock:
            return self.conn.execute('SELECT 1 FROM imported WHERE key=?', (key,)).fetchone() is not None

    def mark_imported(self, key, dest):
        with self.lock:
            self.conn.execute('INSERT OR REPLACE INTO imported VALUES (?, ?, ?)', (key, dest, time.time()))
