import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS airlines(
  guild_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, channel_id INTEGER,
  roblox_universe_id TEXT, roblox_api_key TEXT);
CREATE TABLE IF NOT EXISTS entries(
  user_id INTEGER PRIMARY KEY, roblox TEXT, employed TEXT, experience TEXT, strengths TEXT,
  notes TEXT, updated_by INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS submissions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, guild_id INTEGER, airline TEXT,
  employed TEXT, submitted_by INTEGER, status TEXT DEFAULT 'pending', decided_by INTEGER,
  note TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS blacklists(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_ids TEXT, roblox TEXT, reason TEXT, evidence TEXT,
  why TEXT, requester_id INTEGER, origin TEXT, status TEXT, decided_by INTEGER, created_at INTEGER);
CREATE TABLE IF NOT EXISTS deliveries(
  blacklist_id INTEGER, guild_id INTEGER, status TEXT DEFAULT 'pending', decided_by INTEGER,
  PRIMARY KEY(blacklist_id, guild_id));
"""


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None)  # autocommit
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        # Safe migration for existing databases.
        cols = {r["name"] for r in self.all("PRAGMA table_info(airlines)")}
        if "roblox_universe_id" not in cols:
            self.run("ALTER TABLE airlines ADD COLUMN roblox_universe_id TEXT")
        if "roblox_api_key" not in cols:
            self.run("ALTER TABLE airlines ADD COLUMN roblox_api_key TEXT")
        # Release ban decisions interrupted by a restart.
        self.run("UPDATE deliveries SET status='pending' WHERE status='processing'")

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        return self.conn.execute(sql, args)

    def one(self, sql: str, *args):
        return self.run(sql, *args).fetchone()

    def all(self, sql: str, *args) -> list:
        return self.run(sql, *args).fetchall()

    def insert(self, table: str, **values) -> int:
        """Table and column names come from code only, never from user input."""
        cols = ",".join(values)
        marks = ",".join("?" * len(values))
        return self.run(f"INSERT INTO {table}({cols}) VALUES({marks})", *values.values()).lastrowid

    def save_entry(self, user_id: int, by: int, **fields):
        self.run("INSERT OR IGNORE INTO entries(user_id) VALUES(?)", user_id)
        fields.update(updated_by=by, updated_at=int(time.time()))
        sets = ",".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE entries SET {sets} WHERE user_id=?", *fields.values(), user_id)
