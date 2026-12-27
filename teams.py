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
            if "archived_owner_id" not in columns:
                db.execute("ALTER TABLE teams ADD COLUMN archived_owner_id BIGINT")
            self.migrate_archives(db)
            if "team_size" not in columns:
                self.migrate_team_sizes_sqlite(db)
            self.create_tournaments(db, "INTEGER PRIMARY KEY AUTOINCREMENT")
            if "team_size" not in {r["name"] for r in db.execute("PRAGMA table_info(tournaments)")}:
                db.execute("ALTER TABLE tournaments ADD COLUMN team_size INTEGER NOT NULL DEFAULT 5")
            cup_columns = {r["name"] for r in db.execute("PRAGMA table_info(tournaments)")}
            for col, definition in self.event_columns():
                if col not in cup_columns:
                    db.execute(f"ALTER TABLE tournaments ADD COLUMN {col} {definition}")

    @staticmethod
    def event_columns():
        return (("description", "TEXT"), ("registration_until", "TEXT"), ("starts_at", "TEXT"),
                ("auto_start", "INTEGER NOT NULL DEFAULT 0"), ("auto_processed", "INTEGER NOT NULL DEFAULT 0"))

    @staticmethod
    def migrate_team_sizes_sqlite(db):
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT * FROM teams").fetchall()
        db.execute("""CREATE TABLE teams_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, name_key TEXT NOT NULL,
            owner_id INTEGER NOT NULL, username TEXT, players TEXT NOT NULL,
            notified INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
            logo TEXT, points INTEGER NOT NULL DEFAULT 0, archived_owner_id BIGINT,
            team_size INTEGER NOT NULL DEFAULT 5, UNIQUE(owner_id, team_size), UNIQUE(name_key, team_size))""")
        for r in rows:
            size = len(json.loads(r["players"]))
            db.execute("""INSERT INTO teams_new
                (id,name,name_key,owner_id,username,players,notified,status,logo,points,archived_owner_id,team_size)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r["id"],r["name"],r["name_key"],r["owner_id"],r["username"],r["players"],r["notified"],
                 r["status"],r["logo"],r["points"],r["archived_owner_id"],size))
        db.execute("DROP TABLE teams")
        db.execute("ALTER TABLE teams_new RENAME TO teams")

    @staticmethod
    def migrate_archives(db):
        # Older versions kept archived teams in the unique owner/name slots.
        rows = db.execute("SELECT id, owner_id FROM teams WHERE status = 'archived' AND archived_owner_id IS NULL").fetchall()
        for row in rows:
            db.execute("UPDATE teams SET archived_owner_id = ?, owner_id = ?, name_key = ?, notified = 1 WHERE id = ?",
                       (row["owner_id"], -row["id"], f"\x01archived:{row['id']}", row["id"]))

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

    def by_owner(self, owner_id, size=None):
        with closing(self.connect()) as db:
            sql = "SELECT * FROM teams WHERE owner_id = ?"
            params = (owner_id,)
            if size is not None:
                sql += " AND team_size = ?"
                params += (size,)
            return self.decode(db.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone())

    def by_owner_all(self, owner_id):
        with closing(self.connect()) as db:
            return [self.decode(r) for r in db.execute("SELECT * FROM teams WHERE owner_id = ? ORDER BY team_size DESC", (owner_id,))]

    def name_exists(self, name, size=5):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM teams WHERE name_key = ? AND team_size = ?", (name.casefold(), size)).fetchone() is not None

    @staticmethod
    def check_players(db, players, exclude_id=0):
        ids = [p["id"].lstrip("0") or "0" for p in players]
        if len(ids) not in (1, 2, 5) or len(set(ids)) != len(ids):
            raise ValueError("В составе нужны 1, 2 или 5 разных игроков")
        for row in db.execute("SELECT players FROM teams WHERE status <> 'archived' AND id <> ? AND team_size = ?", (exclude_id, len(players))):
            if set(ids) & {p["id"].lstrip("0") or "0" for p in json.loads(row["players"])}:
                raise ValueError("Игрок уже состоит в другой команде")

    def save(self, name, players, owner_id, username, logo=None):
        if len(players) not in (1, 2, 5) or len({p["id"] for p in players}) != len(players):
            raise ValueError("Нужны 1, 2 или 5 разных игроков")
        try:
            with closing(self.connect()) as db, db:
                self.check_players(db, players)
                cursor = db.execute(
                    "INSERT INTO teams (name, name_key, owner_id, username, players, logo, team_size) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                    (name, name.casefold(), owner_id, username, json.dumps(players, ensure_ascii=False), logo, len(players)),
                )
                return cursor.fetchone()["id"]
        except self.integrity_errors as exc:
            raise ValueError("Команда уже существует") from exc

    def pending(self):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute("SELECT * FROM teams WHERE notified = 0 AND status <> 'archived' ORDER BY id")]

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

    def archive_team(self, team_id):
        with closing(self.connect()) as db, db:
            row = db.execute("""UPDATE teams SET archived_owner_id = owner_id, owner_id = ?,
                name_key = ?, status = 'archived', notified = 1
                WHERE id = ? AND status <> 'archived' RETURNING id""",
                (-team_id, f"\x01archived:{team_id}", team_id)).fetchone()
            if row:
                db.execute("DELETE FROM entries WHERE team_id = ?", (team_id,))
            return row is not None

    def restore_team(self, team_id):
        try:
            with closing(self.connect()) as db, db:
                row = db.execute("SELECT name, archived_owner_id FROM teams WHERE id = ? AND status = 'archived'",
                                 (team_id,)).fetchone()
                if not row or row["archived_owner_id"] is None:
                    return False
                players = self.decode(db.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone())["players"]
                self.check_players(db, players, team_id)
                db.execute("""UPDATE teams SET owner_id = ?, name_key = ?, archived_owner_id = NULL,
                    status = 'pending', notified = 0 WHERE id = ?""",
                    (row["archived_owner_id"], row["name"].casefold(), team_id))
                return True
        except self.integrity_errors as exc:
            raise ValueError("У капитана уже есть команда или название занято") from exc

    def delete_team(self, team_id):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM entries WHERE team_id = ?", (team_id,))
            return db.execute("DELETE FROM teams WHERE id = ? RETURNING id", (team_id,)).fetchone() is not None

    def archived_teams(self, page=1):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM teams WHERE status = 'archived' ORDER BY id DESC LIMIT 10 OFFSET ?",
                ((max(1, page) - 1) * 10,))]

    def update_team(self, team_id, field, value):
        if field not in ("name", "players", "logo", "status", "points"):
            raise ValueError("Неизвестное поле")
        with closing(self.connect()) as db, db:
            if field == "name":
                row = db.execute("UPDATE teams SET name = ?, name_key = CASE WHEN status = 'archived' THEN name_key ELSE ? END WHERE id = ? RETURNING id",
                                 (value, value.casefold(), team_id)).fetchone()
            else:
                if field == "players":
                    self.check_players(db, value, team_id)
                    value = json.dumps(value, ensure_ascii=False)
                row = db.execute(f"UPDATE teams SET {field} = ? WHERE id = ? RETURNING id",
                                 (value, team_id)).fetchone()
            return row is not None

    def create_tournament(self, name, team_size=5):
        if team_size not in (1, 2, 5):
            raise ValueError("Неизвестный формат")
        with closing(self.connect()) as db, db:
            return db.execute("INSERT INTO tournaments (name, team_size) VALUES (?, ?) RETURNING id",
                              (name, team_size)).fetchone()["id"]

    def create_event(self, name, team_size, description, registration_until, starts_at):
        if team_size not in (1, 2, 5):
            raise ValueError("Неизвестный формат")
        with closing(self.connect()) as db, db:
            return db.execute("""INSERT INTO tournaments
                (name, team_size, description, registration_until, starts_at, auto_start)
                VALUES (?, ?, ?, ?, ?, 1) RETURNING id""",
                (name, team_size, description, registration_until, starts_at)).fetchone()["id"]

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
            cup = db.execute("SELECT team_size FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
            team = self.decode(db.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchone())
            if not cup or not team or len(team["players"]) != cup["team_size"]:
                return False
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

    def approved_for_size(self, size, page=1):
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM teams WHERE status = 'approved' AND team_size = ? ORDER BY id DESC LIMIT 10 OFFSET ?",
                (size, (max(1, page) - 1) * 10))]

    def teams_by_status(self, status, page=1):
        if status not in ("approved", "pending", "rejected", "archived"):
            raise ValueError("Неизвестный статус")
        with closing(self.connect()) as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM teams WHERE status = ? ORDER BY id DESC LIMIT 8 OFFSET ?",
                (status, (max(1, page) - 1) * 8))]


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
            db.execute("ALTER TABLE teams ADD COLUMN IF NOT EXISTS archived_owner_id BIGINT")
            self.migrate_archives(db)
            db.execute("ALTER TABLE teams ADD COLUMN IF NOT EXISTS team_size INTEGER NOT NULL DEFAULT 5")
            db.execute("ALTER TABLE teams DROP CONSTRAINT IF EXISTS teams_owner_id_key")
            db.execute("ALTER TABLE teams DROP CONSTRAINT IF EXISTS teams_name_key_key")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS teams_owner_size ON teams(owner_id, team_size)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS teams_name_size ON teams(name_key, team_size)")
            self.create_tournaments(db, "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
            db.execute("ALTER TABLE tournaments ADD COLUMN IF NOT EXISTS team_size INTEGER NOT NULL DEFAULT 5")
            for col, definition in self.event_columns():
                db.execute(f"ALTER TABLE tournaments ADD COLUMN IF NOT EXISTS {col} {definition}")

    def connect(self):
        import psycopg
        from psycopg.rows import dict_row

        return PostgresConnection(psycopg.connect(self.url, row_factory=dict_row, connect_timeout=10))
