"""Private, transactional storage shared by the assistant and the local alarm service."""

from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import time
import uuid


def data_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "jetson-jarvis"


class Store:
    def __init__(self, root=None):
        self.root = Path(root) if root else data_dir()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "organizer.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY, due REAL NOT NULL, message TEXT NOT NULL, delivered REAL);
            CREATE INDEX IF NOT EXISTS agenda ON reminders(delivered,due);
            CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL, created REAL NOT NULL,
                closed INTEGER NOT NULL DEFAULT 0, parsed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS segments (
                entry TEXT NOT NULL REFERENCES entries(id), part INTEGER NOT NULL, start INTEGER NOT NULL,
                frames INTEGER NOT NULL, text TEXT, PRIMARY KEY(entry,part,start));
            """)
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def add(self, due, message):
        with self.db() as db:
            return db.execute(
                "INSERT INTO reminders(due,message) VALUES(?,?)", (due, message)
            ).lastrowid

    def pending(self, due=None):
        with self.db() as db:
            sql = "SELECT * FROM reminders WHERE delivered IS NULL"
            if due is not None:
                return db.execute(sql + " AND due<=? ORDER BY due,id LIMIT 1", (due,)).fetchone()
            return db.execute(sql + " ORDER BY due,id").fetchall()

    def cancel(self, ident):
        with self.db() as db:
            return (
                db.execute("DELETE FROM reminders WHERE id=? AND delivered IS NULL", (ident,)).rowcount
                == 1
            )

    def still_pending(self, ident):
        with self.db() as db:
            return (
                db.execute(
                    "SELECT 1 FROM reminders WHERE id=? AND delivered IS NULL", (ident,)
                ).fetchone()
                is not None
            )

    def delivered(self, ident):
        with self.db() as db:
            db.execute("UPDATE reminders SET delivered=? WHERE id=?", (time.time(), ident))

    def create_entry(self, kind):
        now = time.time()
        ident = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:10]
        (self.root / ident).mkdir(mode=0o700)
        with self.db() as db:
            db.execute("INSERT INTO entries(id,kind,created) VALUES(?,?,?)", (ident, kind, now))
        return ident

    def wav(self, entry, part):
        return self.root / entry / f"{part:04}.wav"

    def segment(self, entry, part, start, frames, text):
        with self.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO segments VALUES(?,?,?,?,?)", (entry, part, start, frames, text)
            )

    def checked_to(self, entry, part):
        with self.db() as db:
            return db.execute(
                "SELECT COALESCE(MAX(start+frames),0) FROM segments WHERE entry=? AND part=?",
                (entry, part),
            ).fetchone()[0]

    def save_text(self, entry, part, start, text):
        with self.db() as db:
            db.execute(
                "UPDATE segments SET text=? WHERE entry=? AND part=? AND start=?",
                (text, entry, part, start),
            )

    def close_entry(self, entry):
        with self.db() as db:
            db.execute("UPDATE entries SET closed=1 WHERE id=?", (entry,))

    def mark_parsed(self, entry):
        with self.db() as db:
            db.execute(
                "UPDATE entries SET parsed=1 WHERE id=? AND NOT EXISTS "
                "(SELECT 1 FROM segments WHERE entry=? AND text IS NULL)",
                (entry, entry),
            )

    def unfinished(self, kind):
        with self.db() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT id FROM entries WHERE parsed=0 AND kind=? ORDER BY created", (kind,)
                )
            ]

    def segments(self, entry):
        with self.db() as db:
            return db.execute(
                "SELECT * FROM segments WHERE entry=? AND text IS NULL ORDER BY part,start", (entry,)
            ).fetchall()

    def notes(self):
        with self.db() as db:
            rows = db.execute("""SELECT e.id,e.created,s.text FROM entries e JOIN segments s ON e.id=s.entry
                WHERE e.closed=1 AND (e.kind='note' OR e.parsed=1) AND length(s.text)>0
                ORDER BY e.created,e.id,s.part,s.start""")
            notes = {}
            for ident, created, text in rows:
                if ident not in notes:
                    notes[ident] = {
                        "时间": datetime.fromtimestamp(created).isoformat(sep=" ", timespec="seconds"),
                        "内容": "",
                    }
                notes[ident]["内容"] += text + "\n"
            return list(notes.values())
