import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("TERAPS_DATA", ROOT / ".runtime"))


@contextmanager
def database():
    connection = sqlite3.connect(DATA / "teraps.sqlite3", timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with database() as db:
        db.execute("PRAGMA journal_mode=WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > 2:
            raise RuntimeError("Versão do banco incompatível.")
        if version == 0:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('user','assistant')),
                    content TEXT NOT NULL, sources TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('note','memory','reminder')),
                    content TEXT NOT NULL, due_at INTEGER, notified_at INTEGER,
                    CHECK((kind = 'reminder') = (due_at IS NOT NULL))
                );
                CREATE INDEX IF NOT EXISTS items_due ON items(kind, notified_at, due_at);
                PRAGMA user_version=1;
                COMMIT;
            """)
        if version < 2:
            db.executescript("""
                BEGIN IMMEDIATE;
                ALTER TABLE items ADD COLUMN scope TEXT NOT NULL DEFAULT '';
                ALTER TABLE items ADD COLUMN origin TEXT NOT NULL DEFAULT '';
                ALTER TABLE items ADD COLUMN expires_at INTEGER;
                ALTER TABLE items ADD COLUMN recurrence TEXT NOT NULL DEFAULT '';
                ALTER TABLE items ADD COLUMN completed INTEGER NOT NULL DEFAULT 0;
                CREATE TABLE records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    data TEXT NOT NULL CHECK(json_valid(data)),
                    next_at INTEGER,
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch())
                );
                CREATE INDEX records_schedule ON records(kind, next_at);
                CREATE TABLE activity (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    detail TEXT NOT NULL, created_at INTEGER NOT NULL DEFAULT (unixepoch())
                );
                CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                PRAGMA user_version=2;
                COMMIT;
            """)
    (DATA / "teraps.sqlite3").chmod(0o600)


def messages(limit=80):
    with database() as db:
        rows = db.execute(
            "SELECT role, content, sources FROM messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(row, sources=json.loads(row["sources"])) for row in reversed(rows)]


def save_turn(db, question, answer, sources):
    db.executemany("INSERT INTO messages(role,content,sources) VALUES (?,?,?)", [
        ("user", question, "[]"), ("assistant", answer, json.dumps(sources, ensure_ascii=False))
    ])


def items():
    with database() as db:
        return [dict(row) for row in db.execute("SELECT * FROM items ORDER BY id DESC")]


def add_item(db, kind, content, due=None):
    if kind == "memory":
        existing = db.execute("SELECT id FROM items WHERE kind=? AND content=?", (kind, content)).fetchone()
        if existing:
            return existing["id"]
    return db.execute(
        "INSERT INTO items(kind,content,due_at,origin) VALUES (?,?,?,?)",
        (kind, content, due, "Conversa" if kind == "memory" else "")
    ).lastrowid
