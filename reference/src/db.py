"""SQLite persistence helpers for Predictinator.

Provides basic functions to initialize the DB, insert price points, and query
historical series per item. Uses WAL mode and a simple single-connection-per-thread
pattern; callers should open/close connections as needed.
"""
import sqlite3
from pathlib import Path
import time
from typing import List, Tuple, Optional
import json

DB_PATH = Path.home() / "AppData" / "Local" / "Predictinator" / "predictinator.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def open_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = open_conn()
    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT,
                UNIQUE(name, type)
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
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_price_history_item_time
            ON price_history(item_id, timestamp);
            """
        )
        # store sparklines as JSON per-item (one row per item)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sparklines (
                item_id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                FOREIGN KEY(item_id) REFERENCES items(id) ON DELETE CASCADE
            )
            """
        )
    conn.close()


def ensure_item(conn: sqlite3.Connection, name: str, typ: Optional[str]) -> int:
    cur = conn.cursor()
    cur.execute("SELECT id FROM items WHERE name = ? AND type IS ?", (name, typ))
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute("INSERT OR IGNORE INTO items (name, type) VALUES (?, ?)", (name, typ))
    conn.commit()
    return cur.lastrowid or cur.execute("SELECT id FROM items WHERE name = ? AND type IS ?", (name, typ)).fetchone()[0]


def insert_price_point(name: str, chaos: float, timestamp: Optional[int] = None, typ: Optional[str] = None) -> None:
    if timestamp is None:
        timestamp = int(time.time())
    conn = open_conn()
    try:
        item_id = ensure_item(conn, name, typ)
        with conn:
            conn.execute(
                "INSERT INTO price_history (item_id, timestamp, chaos) VALUES (?, ?, ?)",
                (item_id, timestamp, chaos),
            )
    finally:
        conn.close()


def get_history(name: str, typ: Optional[str] = None, limit: Optional[int] = None) -> List[Tuple[int, float]]:
    """Return list of (timestamp, chaos) sorted by timestamp ascending for given item."""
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
            q = q + " LIMIT ?"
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


def save_sparkline(name: str, typ: Optional[str], hist: List[Tuple[int, float]]) -> None:
    """Save a mapped sparkline history (list of (timestamp, chaos)) for item.

    This stores the JSON-serialized list in the `sparklines` table keyed by
    item_id (ensuring the item exists via ensure_item).
    """
    if not hist:
        return
    conn = open_conn()
    try:
        item_id = ensure_item(conn, name, typ)
        data = json.dumps([[int(t), float(v)] for t, v in hist])
        with conn:
            # insert or replace so repeated fetches update the stored sparkline
            conn.execute(
                "INSERT OR REPLACE INTO sparklines (item_id, data) VALUES (?, ?)",
                (item_id, data),
            )
    finally:
        conn.close()


def get_sparkline(name: str, typ: Optional[str]) -> List[Tuple[int, float]] | None:
    """Return stored sparkline as list of (timestamp, chaos) or None if missing."""
    conn = open_conn()
    try:
        cur = conn.cursor()
        if typ is None:
            cur.execute("SELECT id FROM items WHERE name = ?", (name,))
        else:
            cur.execute("SELECT id FROM items WHERE name = ? AND type IS ?", (name, typ))
        row = cur.fetchone()
        if not row:
            return None
        item_id = row[0]
        cur.execute("SELECT data FROM sparklines WHERE item_id = ?", (item_id,))
        r = cur.fetchone()
        if not r:
            return None
        try:
            arr = json.loads(r[0])
            return [(int(t), float(v)) for t, v in arr]
        except Exception:
            return None
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    print("DB initialized at", DB_PATH)

def get_latest_snapshot_for_type(typ: Optional[str]) -> List[Tuple[str, float]]:
    """Return the latest snapshot for the given item type.

    Returns a list of (name, chaos) tuples using the most recent timestamp
    available for items of that type. If no data exists returns an empty list.
    """
    conn = open_conn()
    try:
        cur = conn.cursor()
        # find the latest timestamp for this type
        if typ is None:
            cur.execute("SELECT MAX(price_history.timestamp) FROM price_history JOIN items ON items.id=price_history.item_id")
            row = cur.fetchone()
            if not row or row[0] is None:
                return []
            ts = row[0]
            cur.execute(
                "SELECT items.name, price_history.chaos FROM price_history JOIN items ON items.id=price_history.item_id WHERE price_history.timestamp = ?",
                (ts,),
            )
        else:
            cur.execute(
                "SELECT MAX(price_history.timestamp) FROM price_history JOIN items ON items.id=price_history.item_id WHERE items.type IS ?",
                (typ,),
            )
            row = cur.fetchone()
            if not row or row[0] is None:
                return []
            ts = row[0]
            cur.execute(
                "SELECT items.name, price_history.chaos FROM price_history JOIN items ON items.id=price_history.item_id WHERE price_history.timestamp = ? AND items.type IS ?",
                (ts, typ),
            )
        return cur.fetchall()
    finally:
        conn.close()
