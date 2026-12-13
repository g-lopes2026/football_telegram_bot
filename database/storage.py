"""Persistência em SQLite: usuários, preferências, regras, histórico e antiduplicidade."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Optional

from analysis.statistics import Condition, Rule

SHOW_KEYS = ["possession", "shots", "shots_on_target", "corners", "cards"]
DEFAULT_PREFS = {"live": True, "prematch": True, "leagues": [], "show": list(SHOW_KEYS)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY, paused INTEGER NOT NULL DEFAULT 0,
    prefs TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rules (
    owner INTEGER NOT NULL, name TEXT NOT NULL, mode TEXT NOT NULL,
    conditions TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (owner, name));
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, fixture_id INTEGER NOT NULL,
    rule_name TEXT NOT NULL, mode TEXT NOT NULL, text TEXT NOT NULL, sent_at TEXT NOT NULL,
    UNIQUE (chat_id, fixture_id, rule_name, mode));
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Storage:
    def __init__(self, path: str = "data/bot.sqlite3"):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ---- usuários -------------------------------------------------------
    def upsert_user(self, chat_id: int):
        self._exec("INSERT OR IGNORE INTO users (chat_id, created_at) VALUES (?, ?)", (chat_id, _now()))

    def get_user(self, chat_id: int) -> dict:
        self.upsert_user(chat_id)
        row = self._query("SELECT * FROM users WHERE chat_id=?", (chat_id,))[0]
        prefs = dict(DEFAULT_PREFS)
        prefs.update(json.loads(row["prefs"] or "{}"))
        return {"chat_id": chat_id, "paused": bool(row["paused"]), "prefs": prefs}

    def set_paused(self, chat_id: int, paused: bool):
        self.upsert_user(chat_id)
        self._exec("UPDATE users SET paused=? WHERE chat_id=?", (int(paused), chat_id))

    def set_pref(self, chat_id: int, key: str, value):
        if key not in DEFAULT_PREFS:
            raise KeyError(key)
        user = self.get_user(chat_id)
        user["prefs"][key] = value
        self._exec("UPDATE users SET prefs=? WHERE chat_id=?", (json.dumps(user["prefs"]), chat_id))

    def active_users(self, mode: str) -> list[dict]:
        users = [self.get_user(r["chat_id"]) for r in self._query("SELECT chat_id FROM users")]
        return [u for u in users if not u["paused"] and u["prefs"].get(mode)]

    # ---- regras ---------------------------------------------------------
    def save_rule(self, rule: Rule):
        self._exec("INSERT OR REPLACE INTO rules (owner, name, mode, conditions, enabled) VALUES (?,?,?,?,?)",
                   (rule.owner, rule.name, rule.mode, json.dumps(rule.to_json()), int(rule.enabled)))

    def delete_rule(self, owner: int, name: str) -> bool:
        return self._exec("DELETE FROM rules WHERE owner=? AND name=?", (owner, name)).rowcount > 0

    def list_rules(self, mode: Optional[str] = None, owner: Optional[int] = None,
                   visible_to: Optional[int] = None, enabled_only: bool = True) -> list[Rule]:
        sql, args = "SELECT * FROM rules WHERE 1=1", []
        if mode:
            sql += " AND mode=?"; args.append(mode)
        if owner is not None:
            sql += " AND owner=?"; args.append(owner)
        if visible_to is not None:
            sql += " AND owner IN (0, ?)"; args.append(visible_to)
        if enabled_only:
            sql += " AND enabled=1"
        out = []
        for r in self._query(sql + " ORDER BY owner, name", tuple(args)):
            conds = [Condition(c["field"], c["op"], float(c["value"])) for c in json.loads(r["conditions"])]
            out.append(Rule(r["name"], r["mode"], conds, owner=r["owner"], enabled=bool(r["enabled"])))
        return out

    def count_rules(self) -> int:
        return self._query("SELECT COUNT(*) AS n FROM rules")[0]["n"]

    # ---- notificações ---------------------------------------------------
    def claim_notification(self, chat_id: int, fixture_id: int, rule_name: str, mode: str, text: str) -> bool:
        """Reserva o envio. False = já existia (duplicada). A UNIQUE do banco garante atomicidade."""
        cur = self._exec(
            "INSERT OR IGNORE INTO notifications (chat_id, fixture_id, rule_name, mode, text, sent_at) "
            "VALUES (?,?,?,?,?,?)", (chat_id, fixture_id, rule_name, mode, text, _now()))
        return cur.rowcount == 1

    def release_notification(self, chat_id: int, fixture_id: int, rule_name: str, mode: str):
        """Desfaz a reserva quando o envio falhou, para tentar de novo no próximo ciclo."""
        self._exec("DELETE FROM notifications WHERE chat_id=? AND fixture_id=? AND rule_name=? AND mode=?",
                   (chat_id, fixture_id, rule_name, mode))

    def history(self, chat_id: int, limit: int = 10) -> list[dict]:
        rows = self._query("SELECT fixture_id, rule_name, mode, text, sent_at FROM notifications "
                           "WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, limit))
        return [dict(r) for r in rows]

    # ---- meta -----------------------------------------------------------
    def set_meta(self, key: str, value: str):
        self._exec("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, value))

    def get_meta(self, key: str) -> Optional[str]:
        rows = self._query("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0]["value"] if rows else None
