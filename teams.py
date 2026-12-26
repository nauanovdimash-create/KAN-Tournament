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
    integrity_errors = (sqlite3.IntegrityError,)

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
                notified INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending'
            )""")
            if "status" not in {row["name"] for row in db.execute("PRAGMA table_info(teams)")}:
                db.execute("ALTER TABLE teams ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(teams)")}
            if "logo" not in columns:
                db.execute("ALTER TABLE teams ADD COLUMN logo TEXT")
            if "points" not in columns:
                db.execute("ALTER TABLE teams ADD COLUMN points INTEGER NOT NULL DEFAULT 0")
            self.create_tournaments(db, "INTEGER PRIMARY KEY AUTOINCREMENT")

    @staticmethod
    def create_tournaments(db, identity):
        db.execute(f"""CREATE TABLE IF NOT EXISTS tournaments (
            id {identity}, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1)""")
        db.execute("""CREATE TABLE IF NOT EXISTS entries (
            tournament_id BIGINT NOT NULL, team_id BIGINT NOT NULL,
            PRIMARY KEY (tournament_id, team_id))""")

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

    def save(self, name, players, owner_id, username, logo=None):
        if len(players) != 5 or len({p["id"] for p in players}) != 5:
            raise ValueError("Нужны пять разных игроков")
        try:
            with closing(self.connect()) as db, db:
                cursor = db.execute(
                    "INSERT INTO teams (name, name_key, owner_id, username, players, logo) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                    (name, name.casefold(), owner_id, username, json.dumps(players, ensure_ascii=False), logo),
                )
                return cursor.fetchone()["id"]
        except self.integrity_errors as exc:
            raise ValueError("Команда уже существует") from exc

    def pending(self):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute("SELECT * FROM teams WHERE notified = 0 ORDER BY id")]

    def mark_sent(self, team_id):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE teams SET notified = 1 WHERE id = ?", (team_id,))

    def list_teams(self, page=1, pending_only=False):
        with closing(self.connect()) as db:
            where = " WHERE status = 'pending'" if pending_only else ""
            rows = db.execute("SELECT * FROM teams" + where + " ORDER BY id DESC LIMIT 10 OFFSET ?",
                              ((page - 1) * 10,)).fetchall()
            return [self.decode(row) for row in rows]

    def review(self, team_id, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Неизвестный статус")
        with closing(self.connect()) as db, db:
            row = db.execute("UPDATE teams SET status = ? WHERE id = ? AND status = 'pending' RETURNING *",
                             (status, team_id)).fetchone()
            return self.decode(row)

    def get_team(self, team_id):
        with closing(self.connect()) as db:
            return self.decode(db.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone())

    def update_team(self, team_id, field, value):
        if field not in ("name", "players", "logo", "status", "points"):
            raise ValueError("Неизвестное поле")
        with closing(self.connect()) as db, db:
            if field == "name":
                row = db.execute("UPDATE teams SET name = ?, name_key = ? WHERE id = ? RETURNING id",
                                 (value, value.casefold(), team_id)).fetchone()
            else:
                if field == "players":
                    value = json.dumps(value, ensure_ascii=False)
                row = db.execute(f"UPDATE teams SET {field} = ? WHERE id = ? RETURNING id",
                                 (value, team_id)).fetchone()
            return row is not None

    def create_tournament(self, name):
        with closing(self.connect()) as db, db:
            return db.execute("INSERT INTO tournaments (name) VALUES (?) RETURNING id", (name,)).fetchone()["id"]

    def seed_first_tournament(self):
        with closing(self.connect()) as db, db:
            db.execute("""INSERT INTO tournaments (name, active)
                SELECT ?, 0 WHERE NOT EXISTS (SELECT 1 FROM tournaments)""", ("KAN турнир номер один",))

    def tournaments(self, active_only=True):
        with closing(self.connect()) as db:
            where = " WHERE active = 1" if active_only else ""
            return [dict(row) for row in db.execute("SELECT * FROM tournaments" + where + " ORDER BY id DESC")]

    def tournament(self, tournament_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
            return dict(row) if row else None

    def set_tournament_active(self, tournament_id, active):
        with closing(self.connect()) as db, db:
            return db.execute("UPDATE tournaments SET active = ? WHERE id = ? RETURNING id",
                              (int(active), tournament_id)).fetchone() is not None

    def add_entry(self, tournament_id, team_id):
        with closing(self.connect()) as db, db:
            row = db.execute("""INSERT INTO entries (tournament_id, team_id)
                SELECT tournaments.id, teams.id FROM tournaments CROSS JOIN teams
                WHERE tournaments.id = ? AND teams.id = ? AND tournaments.active = 1
                AND teams.status = 'approved'
                AND NOT EXISTS (SELECT 1 FROM entries WHERE tournament_id = ? AND team_id = ?)
                ON CONFLICT DO NOTHING RETURNING team_id""",
                (tournament_id, team_id, tournament_id, team_id)).fetchone()
            return row is not None

    def remove_entry(self, tournament_id, team_id):
        with closing(self.connect()) as db, db:
            return db.execute("DELETE FROM entries WHERE tournament_id = ? AND team_id = ? RETURNING team_id",
                              (tournament_id, team_id)).fetchone() is not None

    def participants(self, tournament_id):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute("""SELECT teams.* FROM teams
                JOIN entries ON entries.team_id = teams.id WHERE entries.tournament_id = ?
                AND teams.status = 'approved' ORDER BY teams.name""", (tournament_id,))]

    def ranking(self):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM teams WHERE status = 'approved' ORDER BY points DESC, name LIMIT 20")]

    def approved_teams(self, page=1):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM teams WHERE status = 'approved' ORDER BY id DESC LIMIT 10 OFFSET ?",
                ((max(1, page) - 1) * 10,))]


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=()):
        return self.connection.execute(query.replace("?", "%s"), params or None)

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)

    def close(self):
        self.connection.close()


class PostgresTeamStore(TeamStore):
    def __init__(self, url):
        import psycopg

        self.url = url
        self.integrity_errors = (psycopg.IntegrityError,)
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS teams (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                owner_id BIGINT NOT NULL UNIQUE,
                username TEXT,
                players TEXT NOT NULL,
                notified INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending'
            )""")
            db.execute("ALTER TABLE teams ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'pending'")
            db.execute("ALTER TABLE teams ADD COLUMN IF NOT EXISTS logo TEXT")
            db.execute("ALTER TABLE teams ADD COLUMN IF NOT EXISTS points INTEGER NOT NULL DEFAULT 0")
            self.create_tournaments(db, "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")

    def connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return PostgresConnection(psycopg.connect(self.url, row_factory=dict_row, connect_timeout=10))
