\
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional


SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL,             -- "channel:0" or "dm:<pubkey>"
    direction TEXT NOT NULL,           -- "in" or "out"
    ts INTEGER NOT NULL,               -- sender_timestamp (uint32) or epoch ms
    sender TEXT NOT NULL,              -- pubkey_prefix or "me"
    text TEXT NOT NULL,
    snr REAL,
    path_len INTEGER
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages(chat_id, ts);
"""


@dataclass(frozen=True)
class StoredMessage:
    chat_id: str
    direction: str
    ts: int
    sender: str
    text: str
    snr: Optional[float]
    path_len: Optional[int]


class MessageStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    def add_message(
        self,
        *,
        chat_id: str,
        direction: str,
        ts: int,
        sender: str,
        text: str,
        snr: Optional[float] = None,
        path_len: Optional[int] = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO messages(chat_id, direction, ts, sender, text, snr, path_len) VALUES(?,?,?,?,?,?,?)",
            (chat_id, direction, int(ts), sender, text, snr, path_len),
        )
        self._conn.commit()

    def load_history(self, chat_id: str, limit: int = 500) -> List[StoredMessage]:
        cur = self._conn.execute(
            "SELECT chat_id, direction, ts, sender, text, snr, path_len "
            "FROM messages WHERE chat_id=? ORDER BY ts DESC LIMIT ?",
            (chat_id, int(limit)),
        )
        rows = cur.fetchall()
        rows.reverse()
        return [StoredMessage(*r) for r in rows]
