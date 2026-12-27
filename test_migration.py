import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from teams import TeamStore


class MigrationTests(unittest.TestCase):
    def test_existing_team_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("""CREATE TABLE teams (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
                    owner_id INTEGER NOT NULL UNIQUE, username TEXT, players TEXT NOT NULL,
                    notified INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending')""")
                db.execute("INSERT INTO teams (id,name,name_key,owner_id,players,status) VALUES (7,?,?,?,?,?)",
                           ("Old", "old", 123, '[{"nick":"A","id":"1"},{"nick":"B","id":"2"}]', "approved"))
            store = TeamStore(path)
            self.assertEqual(store.by_owner(123, 2)["id"], 7)
            self.assertEqual(store.by_owner(123, 2)["status"], "approved")
            self.assertIsNone(store.by_owner(123, 5))
            self.assertEqual(TeamStore(path).by_owner(123, 2)["id"], 7)
