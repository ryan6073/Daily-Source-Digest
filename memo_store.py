"""SQLite-backed memo/note storage for the personal assistant bot."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parent / "data" / "memos.db"


class MemoStore:
    def __init__(self, db_path: str | Path = DEFAULT_DB):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS memos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                user_id TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_memos_category ON memos(category);
            CREATE INDEX IF NOT EXISTS idx_memos_created ON memos(created_at);
        """)

    def add(self, content: str, category: str = "general", user_id: str = "") -> int:
        now = datetime.now(timezone.utc).isoformat()
        cur = self._conn.execute(
            "INSERT INTO memos (content, category, created_at, user_id) VALUES (?, ?, ?, ?)",
            (content.strip(), category, now, user_id),
        )
        self._conn.commit()
        return cur.lastrowid or 0

    def list_recent(self, limit: int = 20, category: str | None = None) -> list[dict[str, Any]]:
        if category:
            rows = self._conn.execute(
                "SELECT * FROM memos WHERE category = ? ORDER BY created_at DESC LIMIT ?",
                (category, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memos ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search(self, keyword: str, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM memos WHERE content LIKE ? ORDER BY created_at DESC LIMIT ?",
            (f"%{keyword}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def delete(self, memo_id: int) -> bool:
        cur = self._conn.execute("DELETE FROM memos WHERE id = ?", (memo_id,))
        self._conn.commit()
        return cur.rowcount > 0

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM memos").fetchone()
        return row[0] if row else 0

    def format_memos(self, memos: list[dict[str, Any]]) -> str:
        if not memos:
            return "暂无笔记。"
        lines: list[str] = []
        for m in memos:
            ts = m["created_at"][:16].replace("T", " ")
            tag = f"[{m['category']}]" if m["category"] != "general" else ""
            lines.append(f"#{m['id']} {tag} {m['content'][:80]}  ({ts})")
        return "\n".join(lines)

    def close(self) -> None:
        self._conn.close()
