"""Lightweight SQLite persistence for price points.

This module intentionally keeps a local DB file inside the project root
(`predictinator.db`) so it's easy to inspect and portable. It supports
initialization, inserting a price point, and fetching item history and list.
"""
import sqlite3
from pathlib import Path
import time
from typing import List, Optional, Tuple

DB_PATH = Path(__file__).resolve().parent / "predictinator.db"


def open_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = open_conn()
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    type TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id INTEGER NOT NULL,
                    timestamp INTEGER NOT NULL,
                    chaos REAL,
                    FOREIGN KEY(item_id) REFERENCES items(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_price_item_time ON price_history(item_id, timestamp)")
    finally:
        conn.close()


def ensure_item(conn: sqlite3.Connection, name: str, typ: Optional[str]) -> int:
    cur = conn.cursor()
    cur.execute("SELECT id FROM items WHERE name = ?", (name,))
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute("INSERT INTO items (name, type) VALUES (?, ?)", (name, typ))
    conn.commit()
    return cur.lastrowid


def insert_price_point(name: str, chaos: float, timestamp: Optional[int] = None, typ: Optional[str] = None) -> None:
    if timestamp is None:
        timestamp = int(time.time())
    conn = open_conn()
    try:
        item_id = ensure_item(conn, name, typ)
        with conn:
            conn.execute("INSERT INTO price_history (item_id, timestamp, chaos) VALUES (?, ?, ?)", (item_id, int(timestamp), float(chaos)))
    finally:
        conn.close()


def get_history(name: str, typ: Optional[str] = None, limit: Optional[int] = None) -> List[Tuple[int, float]]:
    conn = open_conn()
    try:
        cur = conn.cursor()
        if typ is None:
            cur.execute("SELECT id FROM items WHERE name = ?", (name,))
        else:
            cur.execute("SELECT id FROM items WHERE name = ? AND type IS ?", (name, typ))
        row = cur.fetchone()
        if not row:
            return []
        item_id = row[0]
        q = "SELECT timestamp, chaos FROM price_history WHERE item_id = ? ORDER BY timestamp ASC"
        if limit:
            q += " LIMIT ?"
            cur.execute(q, (item_id, limit))
        else:
            cur.execute(q, (item_id,))
        return cur.fetchall()
    finally:
        conn.close()


def get_all_items() -> List[Tuple[int, str, Optional[str]]]:
    conn = open_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, name, type FROM items")
        return cur.fetchall()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print("DB initialized at", DB_PATH)
