"""SQLite-хранилище для пользователей (авторизация, группа) и состояния файлов Яндекс Диска."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional


@dataclass(frozen=True)
class UserRecord:
    user_id: int
    username: str
    authorized: bool
    group_name: Optional[str]
    notifications: bool


class Storage:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL DEFAULT '',
                    full_name TEXT NOT NULL DEFAULT '',
                    authorized INTEGER NOT NULL DEFAULT 0,
                    group_name TEXT,
                    notifications INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS file_state (
                    remote_path TEXT PRIMARY KEY,
                    modified TEXT NOT NULL,
                    md5 TEXT NOT NULL,
                    schedule_date TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    full_name TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    ts TEXT NOT NULL
                );
                """
            )
            # Миграция для старых таблиц без колонки authorized
            cols = {
                r["name"]
                for r in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "authorized" not in cols:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN authorized INTEGER NOT NULL DEFAULT 0"
                )
            if "full_name" not in cols:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT ''"
                )

    def get_user(self, user_id: int) -> Optional[UserRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id, username, authorized, group_name, notifications FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return None
        return UserRecord(
            user_id=row["user_id"],
            username=row["username"],
            authorized=bool(row["authorized"]),
            group_name=row["group_name"],
            notifications=bool(row["notifications"]),
        )

    def touch_user(self, user_id: int, username: str, full_name: str = "") -> None:
        """Создаёт или обновляет профиль пользователя при первом же контакте с ботом."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, username, full_name, authorized, group_name, notifications, updated_at)
                VALUES (?, ?, ?, 0, NULL, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE users.full_name END,
                    updated_at = excluded.updated_at
                """,
                (user_id, username or "", full_name or "", now),
            )

    def authorize_user(self, user_id: int, username: str) -> UserRecord:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, username, authorized, group_name, notifications, updated_at)
                VALUES (?, ?, 1, NULL, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    authorized = 1,
                    updated_at = excluded.updated_at
                """,
                (user_id, username or "", now),
            )
        user = self.get_user(user_id)
        assert user is not None
        return user

    def set_user_group(
        self, user_id: int, username: str, group_name: str
    ) -> UserRecord:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, username, authorized, group_name, notifications, updated_at)
                VALUES (?, ?, 1, ?, 1, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    group_name = excluded.group_name,
                    updated_at = excluded.updated_at
                """,
                (user_id, username or "", group_name, now),
            )
        user = self.get_user(user_id)
        assert user is not None
        return user

    def toggle_notifications(self, user_id: int, username: str = "") -> bool:
        now = datetime.now(timezone.utc).isoformat()
        current = self.get_user(user_id)
        new_val = 0 if (current and current.notifications) else 1
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, username, authorized, group_name, notifications, updated_at)
                VALUES (?, ?, 0, NULL, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    notifications = excluded.notifications,
                    updated_at = excluded.updated_at
                """,
                (user_id, username or "", new_val, now),
            )
        return bool(new_val)

    def get_subscribers_for_groups(self, group_names: Iterable[str]) -> List[int]:
        names = [g for g in set(group_names) if g]
        if not names:
            return []
        placeholders = ",".join("?" for _ in names)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT user_id FROM users
                WHERE authorized = 1 AND notifications = 1 AND group_name IN ({placeholders})
                """,
                names,
            ).fetchall()
        return [int(r["user_id"]) for r in rows]

    def get_all_file_states(self) -> Dict[str, tuple[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT remote_path, modified, md5 FROM file_state"
            ).fetchall()
        return {r["remote_path"]: (r["modified"], r["md5"]) for r in rows}

    def upsert_file_state(
        self, remote_path: str, modified: str, md5: str, schedule_date: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO file_state (remote_path, modified, md5, schedule_date)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(remote_path) DO UPDATE SET
                    modified = excluded.modified,
                    md5 = excluded.md5,
                    schedule_date = excluded.schedule_date
                """,
                (remote_path, modified, md5, schedule_date),
            )

    def get_setting(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def log_activity(
        self,
        user_id: int,
        username: str,
        full_name: str,
        action: str,
        detail: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO activity_log (user_id, username, full_name, action, detail, ts) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, username or "", full_name or "", action, detail, now),
            )

    def get_recent_activity(self, limit: int = 30) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT user_id, username, full_name, action, detail, ts FROM activity_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_all_users(self) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT user_id, username, full_name, group_name, authorized, notifications FROM users ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_user_activity(self, user_id: int, limit: int = 20) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT action, detail, ts FROM activity_log WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> Dict:
        with self._connect() as conn:
            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            authed_users = conn.execute("SELECT COUNT(*) FROM users WHERE authorized = 1").fetchone()[0]
            total_actions = conn.execute("SELECT COUNT(*) FROM activity_log").fetchone()[0]
        return {
            "total_users": total_users,
            "authed_users": authed_users,
            "total_actions": total_actions,
        }
