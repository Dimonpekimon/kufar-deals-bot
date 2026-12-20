# -*- coding: utf-8 -*-
"""Хранилище подписок и истории отправленных объявлений (SQLite, stdlib)."""
import sqlite3
import threading
import time


class Storage:
    def __init__(self, path):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users(
                    user_id    INTEGER PRIMARY KEY,
                    chat_id    INTEGER,
                    threshold  REAL DEFAULT 0.30,
                    paused     INTEGER DEFAULT 0,
                    updated_at INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS subs(
                    user_id    INTEGER,
                    cat_id     INTEGER,
                    threshold  REAL,
                    created_at INTEGER,
                    PRIMARY KEY(user_id, cat_id)
                );
                CREATE TABLE IF NOT EXISTS seen(
                    ad_id INTEGER PRIMARY KEY,
                    ts    INTEGER
                );
                CREATE TABLE IF NOT EXISTS sent(
                    user_id INTEGER,
                    ad_id   INTEGER,
                    ts      INTEGER,
                    PRIMARY KEY(user_id, ad_id)
                );
                """
            )
            self._conn.commit()

    # ---------- users ----------
    def ensure_user(self, user_id, chat_id, default_threshold=0.30):
        with self._lock:
            cur = self._conn.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
            if cur.fetchone() is None:
                self._conn.execute(
                    "INSERT INTO users(user_id, chat_id, threshold, paused, updated_at) VALUES(?,?,?,0,?)",
                    (user_id, chat_id, default_threshold, int(time.time())),
                )
                self._conn.commit()
            else:
                self._conn.execute("UPDATE users SET chat_id=? WHERE user_id=?", (chat_id, user_id))
                self._conn.commit()

    def get_user(self, user_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
            return dict(row) if row else None

    def set_threshold(self, user_id, value):
        with self._lock:
            self._conn.execute("UPDATE users SET threshold=?, updated_at=? WHERE user_id=?",
                               (value, int(time.time()), user_id))
            self._conn.execute("UPDATE subs SET threshold=? WHERE user_id=?", (value, user_id))
            self._conn.commit()

    def set_paused(self, user_id, paused):
        with self._lock:
            self._conn.execute("UPDATE users SET paused=?, updated_at=? WHERE user_id=?",
                               (1 if paused else 0, int(time.time()), user_id))
            self._conn.commit()

    # ---------- subscriptions ----------
    def add_sub(self, user_id, cat_id, threshold, created_at=None):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO subs(user_id, cat_id, threshold, created_at) VALUES(?,?,?,?)",
                (user_id, cat_id, threshold, created_at or int(time.time())),
            )
            self._conn.commit()

    def remove_sub(self, user_id, cat_id):
        with self._lock:
            self._conn.execute("DELETE FROM subs WHERE user_id=? AND cat_id=?", (user_id, cat_id))
            self._conn.commit()

    def remove_all_subs(self, user_id):
        with self._lock:
            self._conn.execute("DELETE FROM subs WHERE user_id=?", (user_id,))
            self._conn.commit()

    def subs(self, user_id):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM subs WHERE user_id=? ORDER BY cat_id", (user_id,)).fetchall()
            return [dict(r) for r in rows]

    def active_subs(self):
        """Все подписки с данными пользователя (для рассылки)."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT s.user_id, s.cat_id, s.threshold, s.created_at, u.chat_id, u.paused
                   FROM subs s JOIN users u ON u.user_id = s.user_id"""
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------- seen / sent ----------
    def seen_ids(self, ids):
        if not ids:
            return set()
        with self._lock:
            q = ",".join("?" * len(ids))
            rows = self._conn.execute(f"SELECT ad_id FROM seen WHERE ad_id IN ({q})", list(ids)).fetchall()
            return {r[0] for r in rows}

    def mark_seen(self, pairs):
        if not pairs:
            return
        with self._lock:
            self._conn.executemany("INSERT OR IGNORE INTO seen(ad_id, ts) VALUES(?,?)", pairs)
            self._conn.commit()

    def was_sent(self, user_id, ad_id):
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM sent WHERE user_id=? AND ad_id=?", (user_id, ad_id)).fetchone()
            return row is not None

    def mark_sent(self, user_id, ad_id):
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO sent(user_id, ad_id, ts) VALUES(?,?,?)",
                               (user_id, ad_id, int(time.time())))
            self._conn.commit()

    def prune(self, days=14):
        cutoff = int(time.time()) - days * 86400
        with self._lock:
            self._conn.execute("DELETE FROM seen WHERE ts < ?", (cutoff,))
            self._conn.execute("DELETE FROM sent WHERE ts < ?", (cutoff,))
            self._conn.commit()
