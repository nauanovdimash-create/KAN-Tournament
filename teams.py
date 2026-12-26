import json
import sqlite3
from contextlib import closing
from pathlib import Path


def parse_player(text):
    if not text:
        return None
    parts = text.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        return None
    nick, game_id = parts
    if not 1 <= len(nick) <= 24 or not game_id.isascii() or not game_id.isdigit() or len(game_id) > 20:
        return None
    return {"nick": nick, "id": game_id}


class TeamStore:
    def __init__(self, path):
        self.path = str(Path(path))
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS teams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                owner_id INTEGER NOT NULL UNIQUE,
                username TEXT,
                players TEXT NOT NULL,
                notified INTEGER NOT NULL DEFAULT 0
            )""")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def decode(row):
        if row is None:
            return None
        team = dict(row)
        team["players"] = json.loads(team["players"])
        return team

    def by_owner(self, owner_id):
        with closing(self.connect()) as db:
            return self.decode(db.execute("SELECT * FROM teams WHERE owner_id = ?", (owner_id,)).fetchone())

    def name_exists(self, name):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM teams WHERE name_key = ?", (name.casefold(),)).fetchone() is not None

    def save(self, name, players, owner_id, username):
        if len(players) != 5 or len({p["id"] for p in players}) != 5:
            raise ValueError("Нужны пять разных игроков")
        try:
            with closing(self.connect()) as db, db:
                cursor = db.execute(
                    "INSERT INTO teams (name, name_key, owner_id, username, players) VALUES (?, ?, ?, ?, ?)",
                    (name, name.casefold(), owner_id, username, json.dumps(players, ensure_ascii=False)),
                )
                return cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ValueError("Команда уже существует") from exc

    def pending(self):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute("SELECT * FROM teams WHERE notified = 0 ORDER BY id")]

    def mark_sent(self, team_id):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE teams SET notified = 1 WHERE id = ?", (team_id,))
