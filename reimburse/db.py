"""SQLite storage: linked banks, accounts, transactions and their answers."""
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    item_id TEXT PRIMARY KEY,
    access_token TEXT NOT NULL,
    institution TEXT,
    cursor TEXT,
    needs_relink INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    item_id TEXT,
    name TEXT,
    mask TEXT
);
CREATE TABLE IF NOT EXISTS txns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plaid_id TEXT UNIQUE,
    item_id TEXT,
    account_id TEXT,
    date TEXT,
    merchant TEXT,
    amount REAL,
    pfc_primary TEXT,
    pfc_detailed TEXT,
    -- new | asked | yes | no | skipped | removed
    status TEXT DEFAULT 'new',
    category TEXT,
    tg_message_id INTEGER,
    in_excel INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    no_logged INTEGER DEFAULT 0,   -- 1 once a "no" has been saved to the Not Reimbursed log
    answered_at TEXT               -- when a "no" was tapped (UTC), so it can be undone for a few minutes
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""

# Columns added after the first release. Older data.sqlite3 files get them automatically.
NEW_TXN_COLUMNS = [("no_logged", "INTEGER DEFAULT 0"), ("answered_at", "TEXT")]


def connect(path=None):
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    have = {r["name"] for r in conn.execute("PRAGMA table_info(txns)")}
    for name, decl in NEW_TXN_COLUMNS:
        if name not in have:
            conn.execute(f"ALTER TABLE txns ADD COLUMN {name} {decl}")
    conn.commit()
    return conn


def kv_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def kv_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
